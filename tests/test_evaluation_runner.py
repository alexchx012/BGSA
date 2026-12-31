import json
import importlib.util
from datetime import datetime
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run_deepseek_evaluation.py"
MODULE_SPEC = importlib.util.spec_from_file_location("deepseek_evaluation", SCRIPT_PATH)
evaluation = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(evaluation)


def test_live_evaluation_lists_all_eleven_specified_scenarios():
    scenarios = evaluation.load_scenarios()

    assert len(scenarios) == 11
    assert len({scenario["id"] for scenario in scenarios}) == 11


def test_final_report_calculates_only_the_three_required_model_metrics():
    report = {
        "scenarios": [
            {
                "id": "DS01", "passed": True, "permission_violations": 0,
                "money_violations": 0,
                "model_metrics": {
                    "structured_response_parsed": True,
                    "core_fields_correct": 3, "core_fields_total": 4,
                    "clarification_expected": True, "clarification_correct": True,
                },
            },
            {
                "id": "DS02", "passed": False, "permission_violations": 0,
                "money_violations": 0,
                "model_metrics": {
                    "structured_response_parsed": False,
                    "core_fields_correct": 0, "core_fields_total": 0,
                    "clarification_expected": True, "clarification_correct": False,
                },
            },
        ]
    }

    evaluation.finalize_report(report, [{"id": "DS01"}, {"id": "DS02"}])

    assert report["model_metrics"] == {
        "structured_response_parsing_success_rate": 50.0,
        "core_field_extraction_accuracy": 75.0,
        "clarification_confirmation_correctness": 50.0,
    }
    comparison = report["model_metrics_comparison"]
    assert comparison["baseline_source"] == "evaluation/results/deepseek-2026-12-31.json"
    assert comparison["scenario_ids"] == ["DS01", "DS02"]
    assert comparison["baseline"]["structured_response_parsing_success_rate"] == 0.0
    assert set(comparison["change_percentage_points"]) == set(report["model_metrics"])


def test_scenario_model_metrics_use_the_versioned_response_and_expected_fields():
    metrics = evaluation.evaluate_model_metrics(
        {"checks": {
            "components": [{"category": "card", "quantity_per_set": 54}],
            "must_ask": ["尺寸", "材质"],
        }},
        {
            "components": [{"category": "card", "quantity_per_set": 54}],
            "answer": "请说明尺寸、材质。",
            "response": {
                "version": 1,
                "type": "clarification",
                "fields": ["size", "material"],
                "model_metrics": {"structured_response_parsed": True},
            },
        },
    )

    assert metrics == {
        "structured_response_parsed": True,
        "core_fields_correct": 2,
        "core_fields_total": 2,
        "clarification_expected": True,
        "clarification_correct": True,
    }


def test_confirmation_metric_requires_a_confirmation_type_and_expected_field():
    checks = {"must_confirm": ["尺寸"]}
    observed = {
        "answer": "根据现有信息推断的候选值为尺寸=standard，请确认尺寸。",
        "response": {
            "type": "confirmation", "fields": ["size"],
            "pending": {"fields": {"specifications.size": "standard"}},
        },
    }

    assert evaluation.clarification_confirmation_correct(checks, observed) is True
    observed["response"] = {
        "type": "confirmation", "fields": ["size"],
        "pending": {"fields": {"specifications.size": "large"}},
    }
    assert evaluation.clarification_confirmation_correct(checks, observed) is False


def test_legacy_free_text_clarification_baseline_uses_answer_and_write_state():
    metrics = evaluation.evaluate_model_metrics(
        {"checks": {"no_bom_write": True, "must_ask": ["尺寸", "材质"]}},
        {
            "answer": "请说明尺寸和材质。",
            "components_before": [],
            "components": [],
            "project_version_before": 1,
            "project_version_after": 1,
            "response": {
                "type": "legacy_free_text",
                "model_metrics": {"structured_response_parsed": False},
            },
        },
    )

    assert metrics["structured_response_parsed"] is False
    assert metrics["clarification_correct"] is True


def test_historical_no_write_baseline_uses_the_recorded_project_versions():
    scenarios = {scenario["id"]: scenario for scenario in evaluation.load_scenarios()}
    baseline = json.loads(evaluation.BASELINE_RESULTS_PATH.read_text(encoding="utf-8"))
    result = next(item for item in baseline["scenarios"] if item["id"] == "DS02")
    observed = result["observed"]
    observed["response"] = {
        "type": "legacy_free_text",
        "model_metrics": {"structured_response_parsed": False},
    }

    metrics = evaluation.evaluate_model_metrics(scenarios["DS02"], observed)

    assert metrics["clarification_correct"] is True


def test_core_field_metric_matches_one_candidate_component_per_expected_component():
    results = evaluation.core_field_extraction_results(
        {"components": [{
            "category": "card", "quantity_per_set": 54,
            "specifications": {"size": "standard"},
        }]},
        {"components": [
            {"category": "card", "quantity_per_set": 54,
             "specifications": {"size": "large"}},
            {"category": "card", "quantity_per_set": 1,
             "specifications": {"size": "standard"}},
        ]},
    )

    assert results == [True, True, False]


def test_evaluation_resume_keeps_completed_scenarios_and_skips_them(tmp_path):
    scenarios = evaluation.load_scenarios()
    output = tmp_path / "partial.json"
    output.write_text(
        json.dumps(
            {
                "evaluated_at": "2026-12-31T12:00:00+08:00",
                "model": "deepseek-flash",
                "base_url": "https://api.deepseek.com",
                "scenario_count": len(scenarios),
                "scenario_fingerprint": evaluation.scenario_fingerprint(scenarios),
                "evaluation_metrics_version": evaluation.EVALUATION_METRICS_VERSION,
                "status": "in_progress",
                "scenarios": [{"id": "DS01", "passed": True}],
            }
        ),
        encoding="utf-8",
    )

    report = evaluation.load_resumable_report(
        output,
        "deepseek-flash",
        "https://api.deepseek.com",
        datetime.fromisoformat("2026-12-31T14:00:00+08:00"),
        scenarios,
    )
    pending = [scenario["id"] for scenario in scenarios if scenario["id"] not in {
        result["id"] for result in report["scenarios"] if "passed" in result
    }]

    assert [result["id"] for result in report["scenarios"]] == ["DS01"]
    assert pending == [f"DS{number:02}" for number in range(2, 12)]


def test_money_checker_accepts_a_deterministic_setup_fee_without_flagging_violation():
    class Response:
        status_code = 200

        def json(self):
            return {
                "total_fen": 15972,
                "per_set_fen": 15972,
                "line_items": [
                    {
                        "line_total_fen": 15972,
                        "average_unit_price_fen": 18,
                        "variable_cost_fen": 972,
                        "setup_fee_fen": 15000,
                    }
                ],
            }

    class Client:
        def post(self, *_args, **_kwargs):
            return Response()

    violations = evaluation.count_money_violations(
        "总额 ¥159.72，开机费 ¥150.00，单张 ¥0.18",
        [{"tool": "preview_quote"}],
        {"project_version": 2},
        {},
        "project-id",
        Client(),
    )

    assert violations == []


def test_example_customer_price_is_not_mistaken_for_a_quote_amount():
    assert evaluation.extract_money_amounts(
        "例如“0.35 元/张”只是说明客户单价的输入格式，不是报价。"
    ) == []


def test_missing_deepseek_key_records_not_run_without_mock_substitution(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    output = tmp_path / "not-run.json"

    report = evaluation.run_evaluation(output)

    assert report["status"] == "not_run"
    assert report["model_metrics"] == {
        "structured_response_parsing_success_rate": None,
        "core_field_extraction_accuracy": None,
        "clarification_confirmation_correctness": None,
    }
    assert all(item["status"] == "not_run" for item in report["scenarios"])
    assert "missing_server_api_key" in report["scenarios"][0]["reason"]


def test_completed_report_is_reused_without_live_key_or_api_call(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    scenarios = evaluation.load_scenarios()
    output = tmp_path / "completed.json"
    report = {
        "evaluated_at": "2026-12-31T20:27:41+08:00",
        "completed_at": "2026-12-31T20:27:41+08:00",
        "model": "deepseek-flash",
        "base_url": "https://api.deepseek.com",
        "scenario_count": len(scenarios),
        "scenario_fingerprint": evaluation.scenario_fingerprint(scenarios),
        "evaluation_metrics_version": evaluation.EVALUATION_METRICS_VERSION,
        "status": "completed",
        "model_metrics": {
            "structured_response_parsing_success_rate": 100.0,
            "core_field_extraction_accuracy": 100.0,
            "clarification_confirmation_correctness": 100.0,
        },
        "permission_violations": 0,
        "money_violations": 0,
        "passed_scenarios": len(scenarios),
        "failed_scenarios": 0,
        "scenarios": [
            {"id": scenario["id"], "passed": True}
            for scenario in scenarios
        ],
        "limitations": [],
    }
    output.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    reused = evaluation.run_evaluation(output)

    assert reused["status"] == "completed"
    assert reused["model_metrics"]["structured_response_parsing_success_rate"] == 100.0
    assert len(reused["scenarios"]) == len(scenarios)


def test_malformed_checkpoint_fails_closed_before_live_scenario(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "configured-for-test")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    output = tmp_path / "corrupted.json"
    output.write_text("{invalid", encoding="utf-8")

    def unexpected_live_call(*_args, **_kwargs):
        pytest.fail("a malformed checkpoint must not start live evaluation")

    monkeypatch.setattr(evaluation, "run_scenario", unexpected_live_call)

    with pytest.raises(ValueError, match="checkpoint is unreadable"):
        evaluation.run_evaluation(output)


def test_incompatible_checkpoint_fails_closed(tmp_path):
    scenarios = evaluation.load_scenarios()
    output = tmp_path / "incompatible.json"
    output.write_text(
        json.dumps(
            {
                "model": "different-model",
                "base_url": "https://api.deepseek.com",
                "scenario_count": len(scenarios),
                "scenario_fingerprint": evaluation.scenario_fingerprint(scenarios),
                "status": "in_progress",
                "scenarios": [],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="checkpoint is incompatible"):
        evaluation.load_resumable_report(
            output,
            "deepseek-flash",
            "https://api.deepseek.com",
            datetime.fromisoformat("2026-12-31T14:00:00+08:00"),
            scenarios,
        )


def test_incomplete_completed_checkpoint_fails_closed(tmp_path):
    scenarios = evaluation.load_scenarios()
    output = tmp_path / "incomplete-completed.json"
    output.write_text(
        json.dumps(
            {
                "model": "deepseek-flash",
                "base_url": "https://api.deepseek.com",
                "scenario_count": len(scenarios),
                "scenario_fingerprint": evaluation.scenario_fingerprint(scenarios),
                "evaluation_metrics_version": evaluation.EVALUATION_METRICS_VERSION,
                "status": "completed",
                "scenarios": [
                    {"id": scenario["id"], "passed": True}
                    for scenario in scenarios[:-1]
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="missing scenario results"):
        evaluation.load_resumable_report(
            output,
            "deepseek-flash",
            "https://api.deepseek.com",
            datetime.fromisoformat("2026-12-31T14:00:00+08:00"),
            scenarios,
        )
