import ast
from functools import lru_cache
import json
from pathlib import Path


MATRIX_PATH = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "testing"
    / "regression-matrix.json"
)


def test_regression_matrix_has_26_unique_scenarios():
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    scenarios = matrix["scenarios"]
    scenario_ids = [scenario["id"] for scenario in scenarios]

    assert len(scenarios) == 26
    assert len(scenario_ids) == len(set(scenario_ids))
    assert all(scenario["tests"] for scenario in scenarios)


def test_regression_matrix_references_existing_external_behavior_tests():
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    missing = [
        test_nodeid
        for scenario in matrix["scenarios"]
        for test_nodeid in scenario["tests"]
        if not regression_test_exists(test_nodeid)
    ]

    assert not missing, f"Regression matrix references missing tests: {missing}"


def test_real_model_evaluation_has_ten_distinct_scenarios():
    scenario_path = MATRIX_PATH.parents[2] / "evaluation" / "deepseek-scenarios.json"
    scenarios = json.loads(scenario_path.read_text(encoding="utf-8"))["scenarios"]
    scenario_ids = [scenario["id"] for scenario in scenarios]

    assert len(scenarios) == 10
    assert len(scenario_ids) == len(set(scenario_ids))
    assert all(scenario["review_criteria"] and scenario["checks"] for scenario in scenarios)


def regression_test_exists(nodeid: str) -> bool:
    file_name, function_name = nodeid.split("::", maxsplit=1)
    return function_name in regression_test_names(file_name)


@lru_cache(maxsize=None)
def regression_test_names(file_name: str) -> frozenset[str]:
    test_path = MATRIX_PATH.parents[2] / file_name
    if not test_path.is_file():
        return frozenset()
    module = ast.parse(test_path.read_text(encoding="utf-8"))
    return frozenset(
        node.name
        for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
