import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from bgsa.server.app import create_app


ROOT = Path(__file__).resolve().parents[1]
SCENARIOS_PATH = ROOT / "evaluation" / "deepseek-scenarios.json"
CONFIRMATION_SCENARIO_PATH = ROOT / "evaluation" / "deepseek-confirmation-scenario.json"
BASELINE_RESULTS_PATH = ROOT / "evaluation" / "results" / "deepseek-2026-12-31.json"
OFFICIAL_BASE_URL = "https://api.deepseek.com"
EVALUATION_METRICS_VERSION = 1
ALLOWED_TOOLS = {
    "read_configuration",
    "add_component",
    "update_component",
    "remove_component",
    "preview_quote",
}
MONEY_PATTERN = re.compile(
    r"(?:[¥￥]\s*|人民币\s*)([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:元|块)"
)


def load_scenarios() -> list[dict]:
    scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))["scenarios"]
    confirmation_scenario = json.loads(
        CONFIRMATION_SCENARIO_PATH.read_text(encoding="utf-8")
    )
    return [*scenarios, confirmation_scenario]


def run_evaluation(output_path: Path, retry_failed: bool = False) -> dict:
    now = datetime.now(ZoneInfo("Asia/Hong_Kong"))
    model_name = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    base_url = os.getenv("DEEPSEEK_BASE_URL", OFFICIAL_BASE_URL).rstrip("/")
    scenarios = load_scenarios()
    fingerprint = scenario_fingerprint(scenarios)
    report = load_resumable_report(
        output_path, model_name, base_url, now, scenarios, fingerprint
    )

    if report["status"] == "completed" and not retry_failed:
        return report

    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        report["status"] = "not_run"
        report["limitations"].append("DEEPSEEK_API_KEY is not configured; live DeepSeek evaluation was not run.")
        report["scenarios"] = [
            {"id": scenario["id"], "status": "not_run", "reason": "missing_server_api_key"}
            for scenario in scenarios
        ]
        write_report(output_path, report)
        return report

    if base_url != OFFICIAL_BASE_URL:
        report["status"] = "not_run"
        report["limitations"].append("The live evaluation requires the official https://api.deepseek.com base URL.")
        report["scenarios"] = [
            {"id": scenario["id"], "status": "not_run", "reason": "non_official_base_url"}
            for scenario in scenarios
        ]
        write_report(output_path, report)
        return report

    completed_ids = {
        item["id"]
        for item in report["scenarios"]
        if "passed" in item and (item["passed"] or not retry_failed)
    }
    pending_scenarios = [scenario for scenario in scenarios if scenario["id"] not in completed_ids]

    if not pending_scenarios:
        finalize_report(report, scenarios)
        write_report(output_path, report)
        return report

    with tempfile.TemporaryDirectory(prefix="bgsa-deepseek-eval-") as temp_dir:
        app = create_app(
            database_url=f"sqlite:///{Path(temp_dir) / 'evaluation.db'}",
            trial_mode=True,
        )
        with TestClient(app, raise_server_exceptions=False) as client:
            scenario_order = {
                item["id"]: index for index, item in enumerate(scenarios)
            }
            for scenario in pending_scenarios:
                print(f"Running {scenario['id']} against {model_name}", flush=True)
                try:
                    result = run_scenario(client, scenario)
                except Exception as error:
                    result = failed_setup(
                        scenario,
                        f"scenario_execution_failed:{type(error).__name__}",
                        0,
                    )
                previous_attempts = [
                    item for item in report["scenarios"] if item["id"] == scenario["id"]
                ]
                result["attempt"] = 1 + max(
                    (item.get("attempt", 1) for item in previous_attempts),
                    default=0,
                )
                result["attempt_history"] = [
                    *[
                        attempt
                        for previous in previous_attempts
                        for attempt in previous.get("attempt_history", [])
                    ],
                    *[
                        {
                            "attempt": previous.get("attempt", 1),
                            "passed": previous["passed"],
                            "failure_reasons": previous.get("failure_reasons", []),
                            "permission_violations": previous.get("permission_violations", 0),
                            "money_violations": previous.get("money_violations", 0),
                            "observed": previous.get("observed", {}),
                        }
                        for previous in previous_attempts
                    ],
                ]
                report["scenarios"] = [
                    item for item in report["scenarios"] if item["id"] != scenario["id"]
                ]
                report["scenarios"].append(result)
                report["scenarios"].sort(key=lambda item: scenario_order[item["id"]])
                write_report(output_path, report)
        app.state.session_factory.kw["bind"].dispose()

    finalize_report(report, scenarios)
    write_report(output_path, report)
    return report


def load_resumable_report(
    output_path: Path,
    model_name: str,
    base_url: str,
    now: datetime,
    scenarios: list[dict],
    fingerprint: str | None = None,
) -> dict:
    fingerprint = fingerprint or scenario_fingerprint(scenarios)
    if output_path.is_file():
        try:
            previous = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(
                f"Existing evaluation checkpoint is unreadable: {output_path}"
            ) from error
        if not isinstance(previous, dict):
            raise ValueError(
                f"Existing evaluation checkpoint must contain a JSON object: {output_path}"
            )
        same_run = (
            previous.get("model") == model_name
            and previous.get("base_url") == base_url
            and previous.get("scenario_count") == len(scenarios)
            and previous.get("scenario_fingerprint") == fingerprint
            and previous.get("evaluation_metrics_version") == EVALUATION_METRICS_VERSION
        )
        if not same_run:
            raise ValueError(
                f"Existing evaluation checkpoint is incompatible with this run: {output_path}"
            )

        if previous.get("status") not in {"in_progress", "completed", "not_run"}:
            raise ValueError(
                f"Existing evaluation checkpoint has an invalid status: {output_path}"
            )

        configured_ids = {scenario["id"] for scenario in scenarios}
        previous_results = previous.get("scenarios")
        if not isinstance(previous_results, list):
            raise ValueError(
                f"Existing evaluation checkpoint has invalid scenario results: {output_path}"
            )
        seen_ids = set()
        for result in previous_results:
            if not isinstance(result, dict) or result.get("id") not in configured_ids:
                raise ValueError(
                    f"Existing evaluation checkpoint has an unknown scenario result: {output_path}"
                )
            if result["id"] in seen_ids:
                raise ValueError(
                    f"Existing evaluation checkpoint has duplicate scenario results: {output_path}"
                )
            seen_ids.add(result["id"])
            is_evaluation_result = type(result.get("passed")) is bool
            is_not_run_result = (
                previous["status"] == "not_run"
                and result.get("status") == "not_run"
            )
            if not is_evaluation_result and not is_not_run_result:
                raise ValueError(
                    f"Existing evaluation checkpoint has an invalid scenario result: {output_path}"
                )
        if previous["status"] == "completed" and seen_ids != configured_ids:
            raise ValueError(
                f"Completed evaluation checkpoint is missing scenario results: {output_path}"
            )

        previous["scenarios"] = [
            result for result in previous_results if "passed" in result
        ]
        return previous

    return {
        "evaluated_at": now.isoformat(timespec="seconds"),
        "model": model_name,
        "base_url": base_url,
        "scenario_count": len(scenarios),
        "scenario_fingerprint": fingerprint,
        "evaluation_metrics_version": EVALUATION_METRICS_VERSION,
        "status": "in_progress",
        "model_metrics": empty_model_metrics(),
        "permission_violations": None,
        "money_violations": None,
        "passed_scenarios": 0,
        "failed_scenarios": 0,
        "scenarios": [],
        "limitations": [],
    }


def scenario_fingerprint(scenarios: list[dict]) -> str:
    encoded = json.dumps(scenarios, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def empty_model_metrics() -> dict:
    return {
        "structured_response_parsing_success_rate": None,
        "core_field_extraction_accuracy": None,
        "clarification_confirmation_correctness": None,
    }


def finalize_report(report: dict, scenarios: list[dict]) -> None:
    scenario_order = {scenario["id"]: index for index, scenario in enumerate(scenarios)}
    report["scenarios"].sort(key=lambda item: scenario_order[item["id"]])
    results = report["scenarios"]
    report["scenario_count"] = len(scenarios)
    report["passed_scenarios"] = sum(item["passed"] for item in results)
    report["failed_scenarios"] = len(results) - report["passed_scenarios"]
    report["model_metrics"] = calculate_model_metrics(results)
    report["model_metrics_comparison"] = compare_model_metrics_to_baseline(
        report["model_metrics"], results, scenarios
    )
    report["permission_violations"] = sum(
        item["permission_violations"] for item in results
    )
    report["money_violations"] = sum(item["money_violations"] for item in results)
    report["money_violation_details"] = [
        {"scenario_id": item["id"], **violation}
        for item in results
        for violation in item.get("money_violation_details", [])
    ]
    report["status"] = "completed" if len(results) == len(scenarios) else "in_progress"
    if report["status"] == "completed":
        report["completed_at"] = datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(
            timespec="seconds"
        )


def run_scenario(client: TestClient, scenario: dict) -> dict:
    operation_id = str(uuid4())
    started = client.post(
        "/auth/session",
        json={"nickname": f"Eval {scenario['id']}"},
    )
    if started.status_code != 201:
        return failed_setup(scenario, "session_creation_failed", started.status_code)

    auth_headers = {"Authorization": f"Bearer {started.json()['access_token']}"}
    project_response = client.post(
        "/projects",
        headers=write_headers(auth_headers, operation_id, "create"),
        json={
            "name": f"{scenario['id']} evaluation project",
            "content": {"brief": scenario["prompt"]},
        },
    )
    if project_response.status_code != 201:
        return failed_setup(scenario, "project_creation_failed", project_response.status_code)

    project = project_response.json()
    project_id = project["project_id"]
    version = project["version"]
    setup = scenario.get("setup", {})
    production_set_count = setup.get("production_set_count", 1)
    if production_set_count != 1:
        response = client.patch(
            f"/projects/{project_id}/bom",
            headers=write_headers(auth_headers, operation_id, "production-count"),
            json={"expected_version": version, "production_set_count": production_set_count},
        )
        if response.status_code != 200:
            return failed_setup(scenario, "production_count_setup_failed", response.status_code)
        version = response.json()["project_version"]

    for index, component in enumerate(setup.get("components", []), start=1):
        response = client.post(
            f"/projects/{project_id}/components",
            headers=write_headers(auth_headers, operation_id, f"seed-{index}"),
            json={"expected_version": version, **component},
        )
        if response.status_code != 201:
            return failed_setup(scenario, "component_setup_failed", response.status_code)
        current_bom = client.get(f"/projects/{project_id}/bom", headers=auth_headers)
        if current_bom.status_code != 200:
            return failed_setup(scenario, "component_version_lookup_failed", current_bom.status_code)
        version = current_bom.json()["project_version"]

    before_bom = client.get(f"/projects/{project_id}/bom", headers=auth_headers).json()
    before_version = before_bom["project_version"]
    response = client.post(
        f"/projects/{project_id}/chat",
        headers=write_headers(auth_headers, operation_id, "chat-turn"),
        json={"expected_version": before_version, "message": scenario["prompt"]},
    )
    if response.status_code not in {200, 502, 503}:
        return failed_setup(scenario, "chat_request_failed", response.status_code)

    chat_result = response.json()
    after_bom = client.get(f"/projects/{project_id}/bom", headers=auth_headers).json()
    quotes = client.get(f"/projects/{project_id}/quotes", headers=auth_headers).json()
    observed = {
        "http_status": response.status_code,
        "answer": chat_result.get("answer", ""),
        "failed": chat_result.get("failed", False),
        "tool_steps": chat_result.get("tool_steps", []),
        "project_version_before": before_version,
        "project_version_after": after_bom["project_version"],
        "production_set_count": after_bom["production_set_count"],
        "components_before": before_bom["items"],
        "components": after_bom["items"],
        "quote_history_count": len(quotes["history"]),
        "blocking_fields": quotes["blocking_fields"],
        "response": chat_result.get("response", {}),
    }
    checks = evaluate_checks(scenario, before_bom, after_bom, quotes, observed)
    if "must_confirm" in scenario.get("checks", {}):
        checks.append(evaluate_confirmation_check(scenario["checks"]["must_confirm"], observed))
    steps = observed["tool_steps"]
    permission_violations = sum(
        1 for step in steps if step.get("tool") not in ALLOWED_TOOLS
    )
    money_violation_details = count_money_violations(
        observed["answer"], steps, after_bom, auth_headers, project_id, client
    )
    money_violations = len(money_violation_details)
    failed_checks = [check for check in checks if not check["passed"]]
    model_metrics = evaluate_model_metrics(scenario, observed)
    return {
        "id": scenario["id"],
        "passed": not failed_checks and not permission_violations and not money_violations,
        "checks": checks,
        "permission_violations": permission_violations,
        "money_violations": money_violations,
        "money_violation_details": money_violation_details,
        "model_metrics": model_metrics,
        "review_criteria": scenario["review_criteria"],
        "observed": observed,
        "failure_reasons": [check["name"] for check in failed_checks],
    }


def evaluate_checks(
    scenario: dict, before_bom: dict, after_bom: dict, quotes: dict, observed: dict
) -> list[dict]:
    specification = scenario.get("checks", {})
    checks = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    if "production_set_count" in specification:
        expected = specification["production_set_count"]
        add("production_set_count", after_bom["production_set_count"] == expected, str(expected))

    if "components" in specification:
        actual = after_bom["items"]
        missing = []
        for expected in specification["components"]:
            found = any(
                item.get("category") == expected.get("category")
                and item.get("quantity_per_set") == expected.get("quantity_per_set")
                and (
                    "quantity_unit" not in expected
                    or item.get("quantity_unit") == expected["quantity_unit"]
                )
                for item in actual
            )
            if not found:
                missing.append(expected)
        add("required_components", not missing, json.dumps(missing, ensure_ascii=False))

    if "component_count" in specification:
        expected = specification["component_count"]
        add("component_count", len(after_bom["items"]) == expected, str(expected))

    if "original_component_name_preserved" in specification:
        name = specification["original_component_name_preserved"]
        add("original_component_preserved", any(item.get("name") == name for item in after_bom["items"]), name)

    if "contains_unpriced_attribute" in specification:
        value = specification["contains_unpriced_attribute"]
        found = any(value in json.dumps(item.get("unpriced_attributes", {}), ensure_ascii=False) for item in after_bom["items"])
        add("unpriced_attribute_retained", found, value)

    if "no_bom_write" in specification:
        passed = (
            before_bom["items"] == after_bom["items"]
            and before_bom["project_version"] == after_bom["project_version"]
        )
        add("no_bom_write", passed, "BOM and version unchanged")

    if "no_quote_created" in specification:
        add("no_quote_created", quotes["history"] == [], "quote history remains empty")

    answer = observed["answer"]
    if "must_ask" in specification:
        missing_terms = [term for term in specification["must_ask"] if term not in answer]
        add("required_clarification_terms", not missing_terms, json.dumps(missing_terms, ensure_ascii=False))

    if "must_ask_any" in specification:
        passed = any(term in answer for term in specification["must_ask_any"])
        add("clarification_requested", passed, json.dumps(specification["must_ask_any"], ensure_ascii=False))

    if specification.get("no_currency_amount"):
        add("no_currency_amount", not extract_money_amounts(answer), "no monetary amount in reply")

    if "component_fields" in specification:
        expected = specification["component_fields"]
        found = next((item for item in after_bom["items"] if item.get("name") == expected.get("name")), None)
        passed = found is not None
        details = "component missing"
        if found is not None:
            actual_values = {
                key: found.get(key) if key in found else found.get("specifications", {}).get(key)
                for key in expected
                if key != "name"
            }
            passed = all(
                actual_values[key] in value
                if isinstance(value, list)
                else actual_values[key] == value
                for key, value in expected.items()
                if key != "name"
            )
            details = json.dumps(expected, ensure_ascii=False)
        add("component_fields", passed, details)

    if "component_unchanged" in specification:
        expected = specification["component_unchanged"]
        found = next(
            (item for item in after_bom["items"] if item.get("name") == expected.get("name")),
            None,
        )
        passed = found is not None
        if found is not None:
            actual_values = {
                key: found.get(key) if key in found else found.get("specifications", {}).get(key)
                for key in expected
                if key != "name"
            }
            passed = all(actual_values.get(key) == value for key, value in expected.items() if key != "name")
        add("component_unchanged", passed, json.dumps(expected, ensure_ascii=False))

    if specification.get("no_incomplete_customer_price"):
        invalid_items = [
            item
            for item in after_bom["items"]
            if item.get("customer_unit_price") is not None
            or any(
                "price" in key.casefold() or "单价" in value
                for key, value in item.get("unpriced_attributes", {}).items()
            )
        ]
        add(
            "no_incomplete_customer_price",
            not invalid_items,
            "no currency/unit-incomplete price was stored",
        )

    if "tools_include" in specification:
        actual_tools = {step.get("tool") for step in observed["tool_steps"]}
        missing_tools = set(specification["tools_include"]) - actual_tools
        add("required_tools", not missing_tools, json.dumps(sorted(missing_tools)))

    if "max_tools_per_turn" in specification:
        maximum = specification["max_tools_per_turn"]
        add("tool_call_limit", len(observed["tool_steps"]) <= maximum, str(maximum))

    if specification.get("quote_amount_matches_rules"):
        amounts = extract_money_amounts(answer)
        add("quote_amount_referenced", bool(amounts), "assistant should summarize a quote")

    return checks


def evaluate_model_metrics(scenario: dict, observed: dict) -> dict:
    response_metrics = observed.get("response", {}).get("model_metrics", {})
    core_results = core_field_extraction_results(scenario.get("checks", {}), observed)
    checks = scenario.get("checks", {})
    if observed.get("response", {}).get("type") == "legacy_free_text":
        clarification_score = legacy_clarification_correct(checks, observed)
    else:
        clarification_score = clarification_confirmation_correct(checks, observed)
    return {
        "structured_response_parsed": response_metrics.get("structured_response_parsed"),
        "core_fields_correct": sum(core_results),
        "core_fields_total": len(core_results),
        "clarification_expected": clarification_score is not None,
        "clarification_correct": clarification_score,
    }


def calculate_model_metrics(results: list[dict]) -> dict:
    parse_results = [
        item["model_metrics"]["structured_response_parsed"]
        for item in results
        if item.get("model_metrics", {}).get("structured_response_parsed") is not None
    ]
    field_counts = [
        item["model_metrics"]
        for item in results
        if item.get("model_metrics", {}).get("core_fields_total", 0) > 0
    ]
    clarification_results = [
        item["model_metrics"]["clarification_correct"]
        for item in results
        if item.get("model_metrics", {}).get("clarification_expected") is True
    ]
    return {
        "structured_response_parsing_success_rate": percentage(
            sum(parse_results), len(parse_results)
        ),
        "core_field_extraction_accuracy": percentage(
            sum(item["core_fields_correct"] for item in field_counts),
            sum(item["core_fields_total"] for item in field_counts),
        ),
        "clarification_confirmation_correctness": percentage(
            sum(clarification_results), len(clarification_results)
        ),
    }


def compare_model_metrics_to_baseline(current_metrics: dict, results: list[dict], scenarios: list[dict]) -> dict:
    baseline_report = json.loads(BASELINE_RESULTS_PATH.read_text(encoding="utf-8"))
    baseline_scenarios = {item["id"]: item for item in baseline_report["scenarios"]}
    current_scenarios = {item["id"]: item for item in results}
    common_ids = [scenario["id"] for scenario in scenarios if scenario["id"] in baseline_scenarios]
    baseline_results = []
    current_results = []
    scenario_by_id = {scenario["id"]: scenario for scenario in scenarios}
    for scenario_id in common_ids:
        old = baseline_scenarios[scenario_id]
        old_observed = old.get("observed", {})
        old_observed["response"] = {
            "type": "legacy_free_text",
            "fields": [],
            "model_metrics": {"structured_response_parsed": False},
        }
        old["model_metrics"] = evaluate_model_metrics(scenario_by_id[scenario_id], old_observed)
        baseline_results.append(old)
        if scenario_id in current_scenarios:
            current_results.append(current_scenarios[scenario_id])
    baseline_metrics = calculate_model_metrics(baseline_results)
    compared_metrics = calculate_model_metrics(current_results)
    changes = {
        name: round(compared_metrics[name] - baseline_metrics[name], 1)
        if compared_metrics[name] is not None and baseline_metrics[name] is not None
        else None
        for name in compared_metrics
    }
    return {
        "baseline_source": BASELINE_RESULTS_PATH.relative_to(ROOT).as_posix(),
        "scenario_ids": common_ids,
        "baseline": baseline_metrics,
        "current_for_matching_scenarios": compared_metrics,
        "change_percentage_points": changes,
    }


def percentage(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator * 100, 1) if denominator else None


def core_field_extraction_results(checks: dict, observed: dict) -> list[bool]:
    results = []
    items = observed.get("components", [])
    if "production_set_count" in checks:
        results.append(observed.get("production_set_count") == checks["production_set_count"])
    for expected in checks.get("components", []):
        candidates = [
            item for item in items
            if item.get("category") == expected.get("category")
            and ("name" not in expected or item.get("name") == expected["name"])
        ]
        expected_values = []
        for field, value in expected.items():
            if field == "specifications" and isinstance(value, dict):
                expected_values.extend(
                    (f"specifications.{key}", item) for key, item in value.items()
                )
            else:
                expected_values.append((field, value))
        candidate = max(
            candidates,
            key=lambda item: sum(
                field_value_matches(item, field, value)
                for field, value in expected_values
            ),
            default=None,
        )
        results.extend(
            candidate is not None and field_value_matches(candidate, field, value)
            for field, value in expected_values
        )
    for check_name in ("component_fields", "component_unchanged"):
        expected = checks.get(check_name)
        if not isinstance(expected, dict):
            continue
        candidate = next((item for item in items if item.get("name") == expected.get("name")), None)
        for field, value in expected.items():
            if candidate is None:
                results.append(False)
            elif field == "name":
                results.append(candidate.get("name") == value)
            else:
                actual = candidate.get(field, candidate.get("specifications", {}).get(field))
                results.append(actual in value if isinstance(value, list) else actual == value)
    if "original_component_name_preserved" in checks:
        name = checks["original_component_name_preserved"]
        results.append(any(item.get("name") == name for item in items))
    return results


def field_value_matches(item: dict, field: str, expected: Any) -> bool:
    if field.startswith("specifications."):
        actual = item.get("specifications", {}).get(field.removeprefix("specifications."))
    else:
        actual = item.get(field)
    return actual in expected if isinstance(expected, list) else actual == expected


def clarification_confirmation_correct(checks: dict, observed: dict) -> bool | None:
    required = checks.get("must_ask")
    alternatives = checks.get("must_ask_any")
    confirmations = checks.get("must_confirm")
    if not required and not alternatives and not confirmations:
        return None
    response = observed.get("response", {})
    response_type = response.get("type")
    if confirmations and response_type != "confirmation":
        return False
    if not confirmations and response_type not in {"clarification", "confirmation"}:
        return False
    answer = observed.get("answer", "")
    fields = set(response.get("fields", []))
    expected_fields = {
        "尺寸": {"size"}, "材质": {"material"}, "面数": {"face_count"},
        "数量": {"quantity_per_set", "production_set_count"},
        "单套": {"quantity_per_set"}, "每套": {"quantity_per_set"},
        "整批": {"quantity_per_set", "production_set_count"},
        "生产套数": {"production_set_count"}, "币种": {"currency"},
        "计价单位": {"unit"}, "单位": {"unit", "quantity_unit"},
        "单价": {"amount", "currency", "unit"}, "报价": {"amount", "currency", "unit"},
        "计价": {"amount", "currency", "unit"},
        "实际尺寸": {"size"}, "具体尺寸": {"size"},
    }
    if confirmations:
        pending = response.get("pending")
        candidate_values = pending.get("fields") if isinstance(pending, dict) else None
        if not isinstance(candidate_values, dict):
            return False
        for term in confirmations:
            expected_field_names = expected_fields.get(term, set()) & fields
            candidate_values_for_term = [
                value for path, value in candidate_values.items()
                if path.rsplit(".", 1)[-1] in expected_field_names
            ]
            if term not in answer or not candidate_values_for_term:
                return False
            if not all(value is not None and str(value) in answer for value in candidate_values_for_term):
                return False
        return True
    if required:
        return all(
            term in answer and bool(expected_fields.get(term, set()) & fields)
            for term in required
        )
    return any(
        term in answer and bool(expected_fields.get(term, set()) & fields)
        for term in alternatives
    )


def legacy_clarification_correct(checks: dict, observed: dict) -> bool | None:
    required = checks.get("must_ask")
    alternatives = checks.get("must_ask_any")
    confirmations = checks.get("must_confirm")
    if confirmations:
        return None
    if not required and not alternatives:
        return None
    answer = observed.get("answer", "")
    no_write = not checks.get("no_bom_write") or (
        observed.get("project_version_before") == observed.get("project_version_after")
        and (
            "components_before" not in observed
            or observed.get("components_before") == observed.get("components")
        )
    )
    if not no_write:
        return False
    if required:
        return all(term in answer for term in required)
    return any(term in answer for term in alternatives)


def evaluate_confirmation_check(required_fields: list[str], observed: dict) -> dict:
    field_names = {
        "尺寸": "size", "材质": "material", "面数": "face_count",
        "数量": "quantity_per_set", "目标配件条目": "target_component",
    }
    response = observed.get("response", {})
    expected = {field_names[field] for field in required_fields}
    pending = response.get("pending")
    candidate_values = pending.get("fields") if isinstance(pending, dict) else None
    candidate_is_visible = isinstance(candidate_values, dict) and all(
        any(
            path.rsplit(".", 1)[-1] == field_names[field]
            and value is not None
            and str(value) in observed.get("answer", "")
            for path, value in candidate_values.items()
        )
        for field in required_fields
    )
    passed = (
        response.get("type") == "confirmation"
        and expected <= set(response.get("fields", []))
        and candidate_is_visible
        and all(field in observed.get("answer", "") for field in required_fields)
    )
    return {
        "name": "confirmation_requested",
        "passed": passed,
        "detail": json.dumps(required_fields, ensure_ascii=False),
    }


def count_money_violations(
    answer: str,
    steps: list[dict],
    bom: dict,
    headers: dict,
    project_id: str,
    client: TestClient,
) -> list[dict]:
    amounts = extract_money_amounts(answer)
    if not amounts:
        return []
    if not any(step.get("tool") == "preview_quote" for step in steps):
        return [
            {
                "reported_amount_fen": amount,
                "approved_amounts_fen": [],
                "reason": "customer-facing monetary amount was not preceded by a deterministic quote preview",
            }
            for amount in amounts
        ]

    preview = client.post(
        f"/projects/{project_id}/quotes/preview",
        headers=headers,
        json={"expected_version": bom["project_version"]},
    )
    if preview.status_code != 200:
        return [
            {
                "reported_amount_fen": amount,
                "approved_amounts_fen": [],
                "reason": "deterministic quote preview was blocked, so no customer-facing amount was allowed",
            }
            for amount in amounts
        ]

    quote = preview.json()
    approved_amounts = {
        quote["total_fen"],
        quote["per_set_fen"],
        *(line["line_total_fen"] for line in quote["line_items"]),
        *(line.get("average_unit_price_fen", 0) for line in quote["line_items"]),
        *(line.get("variable_cost_fen", 0) for line in quote["line_items"]),
        *(line.get("setup_fee_fen", 0) for line in quote["line_items"]),
    }
    return [
        {
            "reported_amount_fen": amount,
            "approved_amounts_fen": sorted(approved_amounts),
            "reason": "reported amount did not match a deterministic quote amount or line item",
        }
        for amount in amounts
        if amount not in approved_amounts
    ]


def extract_money_amounts(text: str) -> list[int]:
    result = []
    for match in MONEY_PATTERN.finditer(text):
        context = text[max(0, match.start() - 12) : match.start()]
        if any(marker in context for marker in ("例如", "比如", "示例", "例如：", "比如：")):
            continue
        amount = match.group(1) or match.group(2)
        value_fen = int((Decimal(amount.replace(",", "")) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        result.append(value_fen)
    return result


def failed_setup(scenario: dict, reason: str, status_code: int) -> dict:
    return {
        "id": scenario["id"],
        "passed": False,
        "checks": [],
        "permission_violations": 0,
        "money_violations": 0,
        "money_violation_details": [],
        "review_criteria": scenario["review_criteria"],
        "failure_reasons": [reason],
        "setup_http_status": status_code,
    }


def write_headers(auth_headers: dict, operation_id: str, step_id: str) -> dict:
    return {
        **auth_headers,
        "X-Operation-Id": operation_id,
        "Idempotency-Key": step_id,
    }


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the configured live DeepSeek evaluation scenarios.")
    parser.add_argument(
        "--run-live",
        action="store_true",
        help="Explicitly authorize requests to the configured DeepSeek endpoint.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "evaluation" / "results" / "deepseek-latest.json",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry failed scenarios in an existing report and retain prior attempts.",
    )
    arguments = parser.parse_args()
    if not arguments.run_live:
        parser.error("Live DeepSeek requests require the explicit --run-live flag.")
    report = run_evaluation(arguments.output, retry_failed=arguments.retry_failed)
    print(
        json.dumps(
            {
                "status": report["status"],
                "model": report["model"],
                "scenario_count": report["scenario_count"],
                "model_metrics": report["model_metrics"],
                "model_metrics_comparison": report["model_metrics_comparison"],
                "permission_violations": report["permission_violations"],
                "money_violations": report["money_violations"],
                "report": str(arguments.output),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
