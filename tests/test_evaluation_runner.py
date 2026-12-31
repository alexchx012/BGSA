import json
import importlib.util
from datetime import datetime
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run_deepseek_evaluation.py"
MODULE_SPEC = importlib.util.spec_from_file_location("deepseek_evaluation", SCRIPT_PATH)
evaluation = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(evaluation)


def test_live_evaluation_lists_all_ten_specified_scenarios():
    scenarios = evaluation.load_scenarios()

    assert len(scenarios) == 10
    assert len({scenario["id"] for scenario in scenarios}) == 10


def test_evaluation_resume_keeps_completed_scenarios_and_skips_them(tmp_path):
    scenarios = evaluation.load_scenarios()
    output = tmp_path / "partial.json"
    output.write_text(
        json.dumps(
            {
                "evaluated_at": "2026-12-31T12:00:00+08:00",
                "model": "deepseek-flash",
                "base_url": "https://api.deepseek.com",
                "scenario_count": 10,
                "scenario_fingerprint": evaluation.scenario_fingerprint(scenarios),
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
    assert pending == [f"DS{number:02}" for number in range(2, 11)]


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


def test_missing_deepseek_key_records_not_run_without_mock_substitution(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    output = tmp_path / "not-run.json"

    report = evaluation.run_evaluation(output)

    assert report["status"] == "not_run"
    assert report["accuracy"] is None
    assert all(item["status"] == "not_run" for item in report["scenarios"])
    assert "missing_server_api_key" in report["scenarios"][0]["reason"]
