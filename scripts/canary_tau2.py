import argparse
import json
import os
from copy import deepcopy
from pathlib import Path

if __package__:
    from .parse_tau2 import parse_results
else:
    from parse_tau2 import parse_results


def evaluate(task, sim, strict_replay):
    from tau2.data_model.simulation import SimulationRun
    from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation

    simulation = SimulationRun.model_validate({**sim, "reward_info": None})
    result = evaluate_simulation(
        simulation=simulation,
        task=task,
        evaluation_type=EvaluationType.ENV,
        solo_mode=False,
        domain="retail",
        strict_replay=strict_replay,
    )
    return result


def tool_pair_indices(messages, name):
    indices = []
    for index, message in enumerate(messages):
        calls = message.get("tool_calls") or []
        if not any(call["name"] == name for call in calls):
            continue

        responses = messages[index + 1:index + 2]
        if (
            len(calls) != 1 or not responses or responses[0]["role"] != "tool"
            or responses[0]["id"] != calls[0]["id"]
        ):
            raise ValueError(f"{name} 缺少可单独修改的调用与返回")
        indices.append(index)
    return indices


def run_canaries(filename):
    # LiteLLM 在导入时默认尝试下载价格表。离线重放使用随包附带的版本。
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from tau2.data_model.tasks import Task

    data = json.loads(Path(filename).read_bytes())
    original = data["simulations"][0]
    if (
        data["info"]["environment_info"]["domain_name"] != "retail"
        or original["task_id"] != "0"
        or original["mode"] != "half_duplex"
    ):
        raise ValueError("本测试针对 Retail 任务 0 的半双工轨迹")
    if original["reward_info"]["reward"] != 1:
        raise ValueError("原始轨迹必须成功")

    task = Task.model_validate(next(task for task in data["tasks"] if task["id"] == "0"))
    messages = original["messages"]
    exchange, = tool_pair_indices(messages, "exchange_delivered_order_items")
    first_product, second_product = tool_pair_indices(messages, "get_product_details")

    missing_action = deepcopy(original)
    del missing_action["messages"][exchange:exchange + 2]

    invalid_tool = deepcopy(original)
    invalid_messages = invalid_tool["messages"]
    invalid_messages[exchange]["tool_calls"][0]["name"] = "nonexistent_tool"
    invalid_messages[exchange + 1].update(error=True, content="Unknown tool")

    wrong_arguments = deepcopy(original)
    arguments = wrong_arguments["messages"][exchange]["tool_calls"][0]["arguments"]
    if len(arguments["item_ids"]) != 2 or len(arguments["new_item_ids"]) != 2:
        raise ValueError("原始换货操作必须包含两件商品")
    arguments["item_ids"] = arguments["item_ids"][:1]
    arguments["new_item_ids"] = arguments["new_item_ids"][:1]

    alternative_path = deepcopy(original)
    alternate_messages = alternative_path["messages"]
    first_pair = slice(first_product, first_product + 2)
    second_pair = slice(second_product, second_product + 2)
    alternate_messages[first_pair], alternate_messages[second_pair] = (
        alternate_messages[second_pair], alternate_messages[first_pair]
    )

    cases = [
        ("correct", deepcopy(original), 1, True),
        ("missing_action", missing_action, 0, True),
        ("invalid_tool", invalid_tool, 0, True),
        ("wrong_arguments", wrong_arguments, 0, False),
        ("alternative_path", alternative_path, 1, True),
    ]
    passed = 0
    for name, simulation, expected, strict_replay in cases:
        result = evaluate(task, simulation, strict_replay)
        simulation["reward_info"] = result.model_dump(mode="json")
        sample = {
            "info": {**data["info"], "num_trials": 1},
            "tasks": [{"id": "0"}],
            "simulations": [{**simulation, "trial": 0}],
        }
        row, = parse_results(sample, None)
        actual = result.db_check.db_reward
        success = actual == expected and row["grading"] == {
            "pass": bool(expected), "reward": expected, "db_match": bool(expected),
        }
        passed += int(success)
        print(f"{name}: expected={expected}, actual={actual}, {'PASS' if success else 'FAIL'}")

    print(f"\nCanary tests: {passed}/{len(cases)}")
    if passed != len(cases):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("filename", type=Path)
    args = parser.parse_args()
    os.environ.setdefault("LOGURU_LEVEL", "ERROR")
    run_canaries(args.filename)
