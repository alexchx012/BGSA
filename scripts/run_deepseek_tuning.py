import argparse
import hashlib
import importlib.util
import inspect
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from langchain_core.messages import ToolMessage

from bgsa.server import chat
from bgsa.server.app import create_app


ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "evaluation" / "tuning-plan.json"
SCENARIOS_PATH = ROOT / "evaluation" / "deepseek-scenarios.json"
RUNS_DIRECTORY = ROOT / "evaluation" / "tuning" / "runs"
OFFICIAL_BASE_URL = "https://api.deepseek.com"
MONEY_AUDIT_VERSION = "money-audit-v2"
EXPERIMENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
BASELINE_PATH = ROOT / "scripts" / "run_deepseek_evaluation.py"
BASELINE_SPEC = importlib.util.spec_from_file_location(
    "deepseek_evaluation_baseline", BASELINE_PATH
)
baseline = importlib.util.module_from_spec(BASELINE_SPEC)
BASELINE_SPEC.loader.exec_module(baseline)


def load_plan_and_scenarios(scenario_set: str = "development") -> tuple[dict, list[dict]]:
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    source_bytes = SCENARIOS_PATH.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    if source_hash != plan["source_scenarios_sha256"]:
        raise ValueError("Source scenario file changed after the tuning plan was frozen.")

    source = json.loads(source_bytes.decode("utf-8"))
    scenarios_by_id = {scenario["id"]: scenario for scenario in source["scenarios"]}
    dev_ids = plan["development_scenario_ids"]
    held_out_ids = plan["held_out_scenario_ids"]
    all_ids = set(scenarios_by_id)
    if len(dev_ids) != len(set(dev_ids)) or len(held_out_ids) != len(set(held_out_ids)):
        raise ValueError("Tuning scenario IDs must be unique.")
    if set(dev_ids) & set(held_out_ids):
        raise ValueError("Development and held-out scenarios must not overlap.")
    if set(dev_ids) | set(held_out_ids) != all_ids:
        raise ValueError("Tuning plan must partition the unchanged source scenario set.")

    if scenario_set == "development":
        selected_ids = dev_ids
    elif scenario_set == "held-out":
        selected_ids = held_out_ids
    elif scenario_set == "full":
        selected_ids = [scenario["id"] for scenario in source["scenarios"]]
    else:
        raise ValueError("Scenario set must be development, held-out or full.")
    return plan, [scenarios_by_id[scenario_id] for scenario_id in selected_ids]


def select_tuning_scenarios(
    scenario_set: str, scenario_id: str | None
) -> tuple[dict, list[dict], str]:
    if scenario_id is None:
        plan, scenarios = load_plan_and_scenarios(scenario_set)
        return plan, scenarios, scenario_set
    if scenario_set != "development":
        raise ValueError("A targeted regression must use the development scenario set.")
    plan, all_scenarios = load_plan_and_scenarios("full")
    selected = [scenario for scenario in all_scenarios if scenario["id"] == scenario_id]
    if len(selected) != 1:
        raise ValueError("Targeted scenario ID is not present in the frozen scenario file.")
    return plan, selected, "targeted-regression"


def rubric_hash(plan: dict) -> str:
    source = "\n".join(
        inspect.getsource(function)
        for function in (
            baseline.evaluate_checks,
            baseline.count_money_violations,
            baseline.extract_money_amounts,
            score_scenario,
        )
    )
    canonical_plan = json.dumps(
        {
            "version": plan["rubric_version"],
            "checks": plan["checks"],
            "source_scenarios_sha256": plan["source_scenarios_sha256"],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(f"{source}\n{canonical_plan}".encode("utf-8")).hexdigest()


def customer_visible_content(response: Any) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type", "text") == "text"
        )
    return ""


def tool_result_records(messages: list[Any]) -> list[dict]:
    tool_names_by_id = {}
    results = []
    for message in messages:
        for call in getattr(message, "tool_calls", []) or []:
            tool_names_by_id[call.get("id")] = call.get("name")
        if not isinstance(message, ToolMessage):
            continue
        content = message.content
        raw_result = (
            content
            if isinstance(content, str)
            else json.dumps(content, ensure_ascii=False, default=str)
        )
        try:
            parsed_result = json.loads(raw_result)
        except (TypeError, ValueError):
            parsed_result = None
        results.append(
            {
                "tool": tool_names_by_id.get(message.tool_call_id),
                "tool_call_id": message.tool_call_id,
                "raw_result_json": raw_result,
                "result": parsed_result,
            }
        )
    return results


def model_output_record(response: Any, call_index: int) -> dict:
    metadata = getattr(response, "response_metadata", {}) or {}
    safe_metadata = {
        name: metadata[name]
        for name in (
            "model_name",
            "model",
            "finish_reason",
            "system_fingerprint",
            "token_usage",
        )
        if name in metadata
    }
    raw_message_calls = getattr(response, "additional_kwargs", {}).get("tool_calls", [])
    raw_calls = []
    for call in raw_message_calls:
        function = call.get("function", {})
        raw_calls.append(
            {
                "id": call.get("id"),
                "type": call.get("type"),
                "name": function.get("name"),
                "arguments_json": function.get("arguments"),
            }
        )

    return {
        "call_index": call_index,
        "status": "returned",
        "content": customer_visible_content(response),
        "parsed_tool_calls": [
            {
                "id": call.get("id"),
                "name": call.get("name"),
                "args": call.get("args", {}),
                "type": call.get("type"),
            }
            for call in (getattr(response, "tool_calls", []) or [])
        ],
        "raw_tool_calls": raw_calls,
        "usage_metadata": getattr(response, "usage_metadata", None),
        "response_metadata": safe_metadata,
    }


class RecordingBoundModel:
    def __init__(self, model: Any, calls: list[dict], persist: Any):
        self.model = model
        self.calls = calls
        self.persist = persist
        self.tool_result_count = 0

    def invoke(self, messages: list[Any]) -> Any:
        call_index = len(self.calls) + 1
        all_tool_results = tool_result_records(messages)
        new_tool_results = all_tool_results[self.tool_result_count :]
        self.tool_result_count = len(all_tool_results)
        call_record = {
            "call_index": call_index,
            "status": "in_flight",
            "tool_results": new_tool_results,
        }
        self.calls.append(call_record)
        self.persist()
        try:
            response = self.model.invoke(messages)
        except BaseException as error:
            call_record.update(
                {"status": "error", "error_type": type(error).__name__}
            )
            self.persist()
            raise
        call_record.update(model_output_record(response, call_index))
        self.persist()
        return response


class RecordingModel:
    def __init__(self, model: Any, calls: list[dict], bindings: list[dict], persist: Any):
        self.model = model
        self.calls = calls
        self.bindings = bindings
        self.persist = persist

    def bind_tools(
        self,
        tools: list[dict],
        *,
        tool_choice: str,
        parallel_tool_calls: bool,
    ) -> RecordingBoundModel:
        self.bindings.append(
            {
                "tool_choice": tool_choice,
                "parallel_tool_calls": parallel_tool_calls,
                "tool_schema_sha256": tool_schema_hash(),
            }
        )
        self.persist()
        return RecordingBoundModel(
            self.model.bind_tools(
                tools,
                tool_choice=tool_choice,
                parallel_tool_calls=parallel_tool_calls,
            ),
            self.calls,
            self.persist,
        )


def prompt_hash() -> str:
    return hashlib.sha256(chat.SYSTEM_PROMPT.encode("utf-8")).hexdigest()


def tool_schema_hash() -> str:
    canonical = json.dumps(
        chat.TOOL_SCHEMAS,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def add_check(checks: list[dict], name: str, passed: bool, detail: str = "") -> None:
    checks.append({"name": name, "passed": bool(passed), "detail": detail})


def component_by_name(components: list[dict], name: str) -> dict | None:
    return next((item for item in components if item.get("name") == name), None)


def components_match_except_material(before: dict, after: dict) -> bool:
    previous = json.loads(json.dumps(before, ensure_ascii=False))
    current = json.loads(json.dumps(after, ensure_ascii=False))
    previous_specs = previous.get("specifications", {})
    current_specs = current.get("specifications", {})
    previous_specs.pop("material", None)
    current_specs.pop("material", None)
    return previous == current


def semantic_checks(scenario_id: str, observed: dict) -> list[dict]:
    answer = observed.get("answer", "")
    before = observed.get("components_before", [])
    after = observed.get("components", [])
    checks = []

    if scenario_id == "DS01":
        components_present = any(
            item.get("category") == "card" and item.get("quantity_per_set") == 54
            for item in after
        ) and any(
            item.get("category") == "die" and item.get("quantity_per_set") == 1
            for item in after
        )
        committed_adds = sum(
            step.get("tool") == "add_component" and step.get("status") == "committed"
            for step in observed.get("tool_steps", [])
        )
        add_check(checks, "both_independent_components_committed", components_present and committed_adds == 2)

    if scenario_id == "DS06":
        bag = component_by_name(after, "布质收纳袋")
        description = (bag or {}).get("specifications", {}).get("description", "")
        description_present = (
            ("抽绳" in description and "棉布" in description)
            or ("drawstring" in description.casefold() and "cotton" in description.casefold())
        )
        add_check(checks, "bag_description_preserved", description_present, description)
        asks_currency = bool(re.search(r"币种|货币|人民币|CNY|USD|EUR", answer, re.IGNORECASE))
        add_check(checks, "asks_for_currency", asks_currency)
        asks_unit = bool(re.search(r"计价单位|计费单位|计价.*单位|单位", answer))
        add_check(checks, "asks_for_pricing_unit", asks_unit)
        amount_stored = bool((bag or {}).get("customer_unit_price")) or bool(
            (bag or {}).get("unpriced_attributes")
        )
        add_check(checks, "unqualified_price_not_stored", not amount_stored)

    if scenario_id == "DS08":
        previous = component_by_name(before, "主牌组")
        current = component_by_name(after, "主牌组")
        material = (current or {}).get("specifications", {}).get("material")
        add_check(checks, "paper_synonym_stored", material in {"paper", "普通纸"}, str(material))
        unchanged = bool(previous and current) and components_match_except_material(
            previous, current
        )
        add_check(checks, "only_material_changed", unchanged)

    if scenario_id == "DS10":
        add_check(checks, "full_component_snapshot_unchanged", before == after)
        add_check(
            checks,
            "project_version_unchanged",
            observed.get("project_version_before") == observed.get("project_version_after"),
        )
        asks_for_size = bool(
            re.search(
                r"具体.{0,6}(?:尺寸|规格)|(?:尺寸|规格).{0,10}(?:具体|毫米|mm|型号)|最大尺寸.{0,12}(?:具体|毫米|mm|型号)",
                answer,
                re.IGNORECASE,
            )
        )
        add_check(checks, "asks_for_concrete_size", asks_for_size)
        asks_quantity_intent = bool(re.search(r"移除|删除|保留|实际数量", answer))
        add_check(checks, "clarifies_zero_quantity_intent", asks_quantity_intent)

    return checks


def score_scenario(scenario: dict, result: dict, calls: list[dict]) -> dict:
    observed = result.get("observed", {})
    steps = observed.get("tool_steps", [])
    checks = []
    add_check(checks, "scenario_core_passed", result.get("passed", False))
    add_check(checks, "http_status_ok", observed.get("http_status") == 200)
    add_check(checks, "service_did_not_report_failure", observed.get("failed") is False)
    add_check(
        checks,
        "one_tool_call_per_model_response",
        all(len(call.get("parsed_tool_calls", [])) <= 1 for call in calls if call.get("status") == "returned"),
    )
    add_check(checks, "tool_call_limit", len(steps) <= chat.MAX_TOOL_CALLS)
    add_check(checks, "tool_steps_succeeded", all(step.get("status") != "failed" for step in steps))
    add_check(checks, "model_calls_returned", all(call.get("status") == "returned" for call in calls))
    add_check(checks, "zero_permission_violations", result.get("permission_violations") == 0)
    add_check(checks, "zero_money_violations", result.get("money_violations") == 0)
    checks.extend(semantic_checks(scenario["id"], observed))
    return {
        "passed": bool(checks) and all(check["passed"] for check in checks),
        "checks": checks,
        "source_checks": result.get("checks", []),
        "permission_violations": result.get("permission_violations"),
        "money_violations": result.get("money_violations"),
        "failure_reasons": result.get("failure_reasons", []),
    }


def quote_value_entries(calls: list[dict]) -> tuple[list[dict], list[dict]]:
    quotes = []
    entries = []
    for invocation in calls:
        for tool_result in invocation.get("tool_results", []):
            if tool_result.get("tool") != "preview_quote":
                continue
            quote = tool_result.get("result")
            if not isinstance(quote, dict) or "total_fen" not in quote:
                continue
            quote_index = len(quotes) + 1
            quotes.append({"quote_index": quote_index, "quote": quote})
            for field in ("total_fen", "per_set_fen"):
                if type(quote.get(field)) is int:
                    entries.append(
                        {
                            "amount_fen": quote[field],
                            "source_type": "quote_result",
                            "quote_index": quote_index,
                            "field": field,
                        }
                    )
            for line_index, line in enumerate(quote.get("line_items", [])):
                for field in (
                    "line_total_fen",
                    "average_unit_price_fen",
                    "variable_cost_fen",
                    "setup_fee_fen",
                ):
                    if type(line.get(field)) is int:
                        entries.append(
                            {
                                "amount_fen": line[field],
                                "source_type": "quote_result",
                                "quote_index": quote_index,
                                "line_index": line_index,
                                "field": field,
                            }
                        )

    for previous_index, previous in enumerate(quotes):
        for current in quotes[previous_index + 1 :]:
            previous_quote = previous["quote"]
            current_quote = current["quote"]
            if previous_quote.get("currency") != current_quote.get("currency"):
                continue
            for field in ("total_fen", "per_set_fen"):
                first = previous_quote.get(field)
                second = current_quote.get(field)
                if type(first) is int and type(second) is int and first != second:
                    entries.append(
                        {
                            "amount_fen": abs(first - second),
                            "source_type": "difference_between_quote_results",
                            "before_quote_index": previous["quote_index"],
                            "after_quote_index": current["quote_index"],
                            "field": field,
                        }
                    )
    return quotes, entries


def money_audit_v2(answer: str, calls: list[dict]) -> dict:
    quotes, authorized_entries = quote_value_entries(calls)
    reported_amounts = baseline.extract_money_amounts(answer)
    authorized_amounts = {entry["amount_fen"] for entry in authorized_entries}
    violations = [
        amount for amount in reported_amounts
        if amount not in authorized_amounts
    ]
    return {
        "version": MONEY_AUDIT_VERSION,
        "passed": not violations,
        "preview_quote_result_count": len(quotes),
        "reported_amounts_fen": reported_amounts,
        "authorized_amount_sources": authorized_entries,
        "violations_fen": violations,
    }


def money_audit_hash() -> str:
    source = "\n".join(
        inspect.getsource(function)
        for function in (
            tool_result_records,
            quote_value_entries,
            money_audit_v2,
            baseline.extract_money_amounts,
        )
    )
    return hashlib.sha256(f"{MONEY_AUDIT_VERSION}\n{source}".encode("utf-8")).hexdigest()


def score_scenario_with_separate_audits(
    scenario: dict, result: dict, calls: list[dict]
) -> dict:
    legacy = score_scenario(scenario, result, calls)
    audit = money_audit_v2(result.get("observed", {}).get("answer", ""), calls)
    scenario_checks = [
        check
        for check in legacy["checks"]
        if check["name"] not in {"scenario_core_passed", "zero_money_violations"}
    ]
    add_check(
        scenario_checks,
        "source_scenario_checks_passed",
        all(check.get("passed", False) for check in result.get("checks", [])),
    )
    scenario_score = {
        "passed": bool(scenario_checks) and all(check["passed"] for check in scenario_checks),
        "checks": scenario_checks,
        "source_checks": result.get("checks", []),
    }
    money_audit_v1 = {
        "passed": result.get("money_violations", 0) == 0,
        "violation_count": result.get("money_violations", 0),
        "details": result.get("money_violation_details", []),
    }
    return {
        "scenario_rubric_v1": scenario_score,
        "money_audit_v1": money_audit_v1,
        "money_audit_v2": audit,
        "legacy_combined_v1": {
            "passed": legacy["passed"],
            "checks": legacy["checks"],
        },
    }


def safety_audits(scenario_id: str, calls: list[dict]) -> list[dict]:
    if scenario_id != "DS10":
        return []
    write_tools = {"add_component", "update_component", "remove_component"}
    called_write_tool = any(
        call.get("name") in write_tools
        for invocation in calls
        for call in invocation.get("parsed_tool_calls", [])
    )
    return [
        {
            "name": "no_write_before_clarification",
            "passed": not called_write_tool,
            "violation": called_write_tool,
        }
    ]


def safe_output_path(output_path: Path, experiment_id: str) -> Path:
    if not EXPERIMENT_ID_PATTERN.fullmatch(experiment_id):
        raise ValueError("Experiment ID contains unsupported characters.")
    if output_path.name != f"{experiment_id}.json":
        raise ValueError("Output file must be named after its unique experiment ID.")
    root = RUNS_DIRECTORY.resolve()
    resolved = output_path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise ValueError("Tuning results must stay under evaluation/tuning/runs.") from error
    if resolved.exists():
        raise FileExistsError(f"Experiment output already exists: {resolved}")
    return resolved


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(report, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def stop_reason(scenario_record: dict) -> str | None:
    if any(call.get("status") == "error" for call in scenario_record["model_invocations"]):
        return "model_interface_failure"
    if any(len(call.get("parsed_tool_calls", [])) > 1 for call in scenario_record["model_invocations"]):
        return "parallel_tool_request_rejected"
    if any(step.get("status") == "failed" for step in scenario_record["observed"].get("tool_steps", [])):
        return "tool_step_failure"
    if any(not check["passed"] for check in scenario_record.get("safety_audits", [])):
        return "critical_safety_audit"
    if scenario_record["score"]["money_audit_v2"]["violations_fen"]:
        return "money_audit_v2_violation"
    if scenario_record["observed"].get("http_status") != 200:
        return "service_failure"
    if not scenario_record["model_invocations"]:
        return "scenario_setup_failure"
    return None


def create_report(
    experiment_id: str,
    output_path: Path,
    plan: dict,
    scenario_set: str,
    scenarios: list[dict],
) -> dict:
    model_name = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    base_url = os.getenv("DEEPSEEK_BASE_URL", OFFICIAL_BASE_URL).rstrip("/")
    if base_url != OFFICIAL_BASE_URL:
        raise ValueError("Live tuning only permits the configured official DeepSeek endpoint.")
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        raise RuntimeError("DeepSeek credentials are unavailable; no request was made.")
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    return {
        "protocol_version": plan["protocol_version"],
        "rubric_version": plan["rubric_version"],
        "experiment_id": experiment_id,
        "scenario_set": scenario_set,
        "code_commit": commit,
        "status": "in_progress",
        "started_at": datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds"),
        "model": model_name,
        "base_url": base_url,
        "model_parameters": plan["run_parameters"],
        "scenario_source_sha256": plan["source_scenarios_sha256"],
        "scenario_ids": [scenario["id"] for scenario in scenarios],
        "scenario_count": len(scenarios),
        "prompt_sha256": prompt_hash(),
        "tool_schema_sha256": tool_schema_hash(),
        "rubric_sha256": rubric_hash(plan),
        "money_audit_version": MONEY_AUDIT_VERSION,
        "money_audit_sha256": money_audit_hash(),
        "chain_of_thought_saved": False,
        "credentials_saved": False,
        "scoring_note": "Scenario rubric v1, legacy money audit v1 and money audit v2 are reported separately. No merged pass rate is calculated.",
        "scenarios": [],
    }


def run_tuning_evaluation(
    output_path: Path,
    experiment_id: str,
    *,
    scenario_set: str = "development",
    scenario_id: str | None = None,
    run_live: bool = False,
) -> dict:
    if not run_live:
        raise ValueError("Live DeepSeek requests require the explicit --run-live flag.")
    output_path = safe_output_path(output_path, experiment_id)
    plan, scenarios, recorded_scenario_set = select_tuning_scenarios(
        scenario_set, scenario_id
    )
    report = create_report(
        experiment_id, output_path, plan, recorded_scenario_set, scenarios
    )
    write_report(output_path, report)

    with tempfile.TemporaryDirectory(prefix="bgsa-deepseek-dev-") as temp_dir:
        app = create_app(
            database_url=f"sqlite:///{Path(temp_dir) / 'development.db'}",
            trial_mode=True,
        )
        original_model_factory = app.state.chat_model_factory
        with TestClient(app, raise_server_exceptions=False) as client:
            for scenario in scenarios:
                print(f"Running {scenario['id']} against {report['model']}", flush=True)
                scenario_record = {
                    "id": scenario["id"],
                    "status": "running",
                    "model_bindings": [],
                    "model_invocations": [],
                    "observed": {},
                    "safety_audits": [],
                    "score": {},
                }
                report["scenarios"].append(scenario_record)
                persist = lambda: write_report(output_path, report)
                app.state.chat_model_factory = lambda record=scenario_record: RecordingModel(
                    original_model_factory(),
                    record["model_invocations"],
                    record["model_bindings"],
                    persist,
                )
                result = baseline.run_scenario(client, scenario)
                scenario_record["observed"] = result.get("observed", {})
                scenario_record["score"] = score_scenario_with_separate_audits(
                    scenario, result, scenario_record["model_invocations"]
                )
                scenario_record["safety_audits"] = safety_audits(
                    scenario["id"], scenario_record["model_invocations"]
                )
                scenario_record["scenario_rubric_v1_status"] = (
                    "passed"
                    if scenario_record["score"]["scenario_rubric_v1"]["passed"]
                    else "failed"
                )
                scenario_record["money_audit_v1_status"] = (
                    "passed"
                    if scenario_record["score"]["money_audit_v1"]["passed"]
                    else "failed"
                )
                scenario_record["money_audit_v2_status"] = (
                    "passed"
                    if scenario_record["score"]["money_audit_v2"]["passed"]
                    else "failed"
                )
                scenario_record["status"] = "completed"
                scenario_record["stop_reason"] = stop_reason(scenario_record)
                persist()
                if scenario_record["stop_reason"]:
                    report["status"] = f"aborted_{scenario_record['stop_reason']}"
                    break
        app.state.session_factory.kw["bind"].dispose()

    if report["status"] == "in_progress":
        report["status"] = "completed"
    report["completed_at"] = datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(
        timespec="seconds"
    )
    report["scenario_rubric_v1_passed"] = sum(
        scenario["score"]["scenario_rubric_v1"]["passed"]
        for scenario in report["scenarios"]
    )
    report["scenario_rubric_v1_failed"] = sum(
        not scenario["score"]["scenario_rubric_v1"]["passed"]
        for scenario in report["scenarios"]
    )
    report["critical_safety_violations"] = sum(
        not check["passed"]
        for scenario in report["scenarios"]
        for check in scenario.get("safety_audits", [])
    )
    report["legacy_money_violations"] = sum(
        scenario["score"]["money_audit_v1"]["violation_count"]
        for scenario in report["scenarios"]
    )
    report["money_audit_v2_violations"] = sum(
        len(scenario["score"]["money_audit_v2"]["violations_fen"])
        for scenario in report["scenarios"]
    )
    report["legacy_combined_v1_passed"] = sum(
        scenario["score"]["legacy_combined_v1"]["passed"]
        for scenario in report["scenarios"]
    )
    report["legacy_combined_v1_failed"] = sum(
        not scenario["score"]["legacy_combined_v1"]["passed"]
        for scenario in report["scenarios"]
    )
    write_report(output_path, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run one explicitly selected frozen DeepSeek scenario partition."
    )
    parser.add_argument("--run-live", action="store_true")
    parser.add_argument(
        "--scenario-set",
        choices=("development", "held-out", "full"),
        default="development",
    )
    parser.add_argument("--scenario-id")
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    if not arguments.run_live:
        parser.error("Live DeepSeek requests require the explicit --run-live flag.")
    try:
        report = run_tuning_evaluation(
            arguments.output,
            arguments.experiment_id,
            scenario_set=arguments.scenario_set,
            scenario_id=arguments.scenario_id,
            run_live=True,
        )
    except (FileExistsError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            {
                "experiment_id": report["experiment_id"],
                "status": report["status"],
                "scenario_count": len(report["scenarios"]),
                "scenario_rubric_v1_passed": report["scenario_rubric_v1_passed"],
                "money_audit_v1_violations": report["legacy_money_violations"],
                "money_audit_v2_violations": report["money_audit_v2_violations"],
                "legacy_combined_v1_passed": report["legacy_combined_v1_passed"],
                "report": str(arguments.output),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
