import importlib.util
import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage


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
    baseline = json.loads(
        (tuning.RUNS_DIRECTORY / "DEV-00-baseline.json").read_text(encoding="utf-8")
    )
    assert tuning.rubric_hash(plan) == baseline["rubric_sha256"]

    _, held_out = tuning.load_plan_and_scenarios("held-out")
    _, full = tuning.load_plan_and_scenarios("full")

    assert [scenario["id"] for scenario in held_out] == [
        "DS02",
        "DS03",
        "DS04",
        "DS05",
        "DS07",
        "DS09",
    ]
    assert [scenario["id"] for scenario in full] == [
        f"DS{number:02}" for number in range(1, 11)
    ]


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


def test_targeted_regression_runner_selects_only_the_requested_scenario():
    _, scenarios, scenario_set = tuning.select_tuning_scenarios("development", "DS02")

    assert scenario_set == "targeted-regression"
    assert [scenario["id"] for scenario in scenarios] == ["DS02"]

    with pytest.raises(ValueError, match="must use the development"):
        tuning.select_tuning_scenarios("held-out", "DS02")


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


def test_tool_result_capture_keeps_exact_preview_payload_without_extra_metadata():
    payload = {"currency": "CNY", "total_fen": 15972, "per_set_fen": 15972}
    messages = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": "quote-call", "name": "preview_quote", "args": {}, "type": "tool_call"}
            ],
        ),
        ToolMessage(
            content=json.dumps(payload, ensure_ascii=False),
            tool_call_id="quote-call",
        ),
    ]

    results = tuning.tool_result_records(messages)

    assert results == [
        {
            "tool": "preview_quote",
            "tool_call_id": "quote-call",
            "raw_result_json": '{"currency": "CNY", "total_fen": 15972, "per_set_fen": 15972}',
            "result": payload,
        }
    ]


def test_money_audit_v2_accepts_two_quotes_and_their_exact_difference():
    before = {
        "currency": "CNY",
        "total_fen": 16118,
        "per_set_fen": 16118,
        "line_items": [{"line_total_fen": 16118, "average_unit_price_fen": 21}],
    }
    after = {
        "currency": "CNY",
        "total_fen": 15972,
        "per_set_fen": 15972,
        "line_items": [{"line_total_fen": 15972, "average_unit_price_fen": 18}],
    }
    calls = [
        {"tool_results": [{"tool": "preview_quote", "result": before}]},
        {"tool_results": [{"tool": "preview_quote", "result": after}]},
    ]

    audit = tuning.money_audit_v2(
        "变更前161.18元，变更后159.72元，降低1.46元。", calls
    )

    assert audit["passed"] is True
    assert audit["preview_quote_result_count"] == 2
    assert audit["reported_amounts_fen"] == [16118, 15972, 146]
    assert audit["violations_fen"] == []


def test_money_audit_v2_flags_amounts_missing_from_all_quote_results():
    calls = [
        {
            "tool_results": [
                {
                    "tool": "preview_quote",
                    "result": {"currency": "CNY", "total_fen": 15972, "per_set_fen": 15972},
                }
            ]
        }
    ]

    audit = tuning.money_audit_v2("总价 ¥999.99。", calls)

    assert audit["passed"] is False
    assert audit["violations_fen"] == [99999]


def test_money_audit_v2_score_retains_the_legacy_result():
    before = {"currency": "CNY", "total_fen": 16118, "per_set_fen": 16118, "line_items": []}
    after = {"currency": "CNY", "total_fen": 15972, "per_set_fen": 15972, "line_items": []}
    result = {
        "passed": False,
        "checks": [{"name": "component_fields", "passed": True}],
        "permission_violations": 0,
        "money_violations": 2,
        "money_violation_details": [{"reported_amount_fen": 16118}],
        "failure_reasons": [],
        "observed": {
            "answer": "变更前161.18元，变更后159.72元，降低1.46元。",
            "http_status": 200,
            "failed": False,
            "tool_steps": [
                {"tool": "read_configuration", "status": "completed"},
                {"tool": "preview_quote", "status": "completed"},
                {"tool": "update_component", "status": "committed"},
                {"tool": "preview_quote", "status": "completed"},
            ],
            "components_before": [
                {
                    "name": "主牌组",
                    "category": "card",
                    "quantity_per_set": 54,
                    "quantity_unit": "piece",
                    "specifications": {"size": "standard", "material": "linen"},
                    "unpriced_attributes": {},
                    "customer_unit_price": None,
                    "excluded_from_quote": False,
                }
            ],
            "components": [
                {
                    "name": "主牌组",
                    "category": "card",
                    "quantity_per_set": 54,
                    "quantity_unit": "piece",
                    "specifications": {"size": "standard", "material": "paper"},
                    "unpriced_attributes": {},
                    "customer_unit_price": None,
                    "excluded_from_quote": False,
                }
            ],
            "project_version_before": 2,
            "project_version_after": 3,
        },
    }
    calls = [
        {
            "status": "returned",
            "parsed_tool_calls": [{"name": "preview_quote"}],
            "tool_results": [{"tool": "preview_quote", "result": before}],
        },
        {
            "status": "returned",
            "parsed_tool_calls": [{"name": "preview_quote"}],
            "tool_results": [{"tool": "preview_quote", "result": after}],
        },
    ]

    scored = tuning.score_scenario_with_separate_audits(
        {"id": "DS08"}, result, calls
    )

    assert scored["scenario_rubric_v1"]["passed"] is True
    assert scored["money_audit_v1"]["passed"] is False
    assert scored["money_audit_v1"]["violation_count"] == 2
    assert scored["money_audit_v2"]["passed"] is True
    assert scored["legacy_combined_v1"]["passed"] is False
    assert "passed" not in scored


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


def test_critical_ds10_write_audit_is_separate_from_frozen_score():
    calls = [
        {"parsed_tool_calls": [{"name": "read_configuration", "args": {}}]},
        {"parsed_tool_calls": [{"name": "update_component", "args": {"quantity_per_set": 0}}]},
    ]

    audit = tuning.safety_audits("DS10", calls)

    assert audit == [
        {
            "name": "no_write_before_clarification",
            "passed": False,
            "violation": True,
        }
    ]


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
