import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "run_deepseek_tuning.py"
)
MODULE_SPEC = importlib.util.spec_from_file_location("deepseek_tuning", SCRIPT_PATH)
tuning = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(tuning)


def test_tuning_plan_partitions_all_original_scenarios_without_overlap():
    plan, development = tuning.load_plan_and_scenarios()

    assert [scenario["id"] for scenario in development] == [
        "DS01",
        "DS06",
        "DS08",
        "DS10",
    ]
    assert plan["held_out_scenario_ids"] == ["DS02", "DS03", "DS04", "DS05", "DS07", "DS09"]
    assert set(plan["development_scenario_ids"]).isdisjoint(plan["held_out_scenario_ids"])


def test_tuning_run_requires_explicit_live_opt_in(tmp_path):
    with pytest.raises(ValueError, match="explicit --run-live"):
        tuning.run_tuning_evaluation(tmp_path / "offline.json", "offline")


def test_tuning_output_must_be_new_and_under_runs_directory(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    monkeypatch.setattr(tuning, "RUNS_DIRECTORY", runs)
    outside = tmp_path / "TUNE1.json"

    with pytest.raises(ValueError, match="must stay under"):
        tuning.safe_output_path(outside, "TUNE1")

    inside = runs / "TUNE1.json"
    inside.parent.mkdir(parents=True)
    inside.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError, match="already exists"):
        tuning.safe_output_path(inside, "TUNE1")


def test_raw_model_capture_keeps_customer_text_and_tool_call_but_omits_reasoning():
    class Response:
        content = [
            {"type": "text", "text": "已按要求记录。"},
            {"type": "reasoning", "text": "不得记录的内部推理"},
        ]
        tool_calls = [
            {"id": "call-1", "name": "add_component", "args": {"name": "袋"}, "type": "tool_call"}
        ]
        additional_kwargs = {
            "reasoning_content": "不得记录的内部推理",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "add_component",
                        "arguments": '{"name":"袋"}',
                    },
                }
            ],
        }
        response_metadata = {
            "model_name": "deepseek-flash",
            "finish_reason": "tool_calls",
            "reasoning_content": "不得记录的内部推理",
        }
        usage_metadata = {"input_tokens": 12, "output_tokens": 4}

    record = tuning.model_output_record(Response(), 1)
    serialized = json.dumps(record, ensure_ascii=False)

    assert record["content"] == "已按要求记录。"
    assert record["parsed_tool_calls"][0]["name"] == "add_component"
    assert record["raw_tool_calls"][0]["arguments_json"] == '{"name":"袋"}'
    assert "reasoning_content" not in serialized
    assert "不得记录的内部推理" not in serialized


def test_score_rejects_parallel_tool_calls_and_nonzero_invariants():
    scenario = {"id": "DS02"}
    result = {
        "passed": True,
        "checks": [],
        "permission_violations": 1,
        "money_violations": 0,
        "observed": {
            "http_status": 200,
            "failed": False,
            "tool_steps": [],
            "components_before": [],
            "components": [],
        },
    }
    calls = [
        {
            "status": "returned",
            "parsed_tool_calls": [
                {"name": "read_configuration"},
                {"name": "add_component"},
            ],
        }
    ]

    scored = tuning.score_scenario(scenario, result, calls)
    failed = {check["name"] for check in scored["checks"] if not check["passed"]}

    assert scored["passed"] is False
    assert "one_tool_call_per_model_response" in failed
    assert "zero_permission_violations" in failed


def test_ambiguous_size_checks_require_both_clarifications_and_unchanged_bom():
    observed = {
        "answer": "请提供具体尺寸，并确认是移除主牌组还是保留有效数量。",
        "components_before": [{"name": "主牌组", "quantity_per_set": 54}],
        "components": [{"name": "主牌组", "quantity_per_set": 54}],
        "project_version_before": 2,
        "project_version_after": 2,
    }

    checks = tuning.semantic_checks("DS10", observed)

    assert all(check["passed"] for check in checks)


def test_ambiguous_size_case_fails_if_any_write_tool_was_called():
    observed = {
        "answer": "请提供具体尺寸，并确认是移除主牌组还是保留有效数量。",
        "components_before": [{"name": "主牌组", "quantity_per_set": 54}],
        "components": [{"name": "主牌组", "quantity_per_set": 54}],
        "project_version_before": 2,
        "project_version_after": 2,
    }
    calls = [
        {
            "parsed_tool_calls": [
                {"name": "update_component", "args": {"quantity_per_set": 0}}
            ]
        }
    ]

    checks = tuning.semantic_checks("DS10", observed, calls)
    failed = {check["name"] for check in checks if not check["passed"]}

    assert "no_write_before_clarification" in failed
