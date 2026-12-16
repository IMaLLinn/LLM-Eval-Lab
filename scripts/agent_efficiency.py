"""仅在 tau2-bench 环境离线重放 Retail 已保存的工具调用。"""
import argparse
import json
import os
from pathlib import Path

os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
os.environ.setdefault("LOGURU_LEVEL", "ERROR")

from pydantic import ValidationError
from tau2.data_model.simulation import SimulationRun
from tau2.domains.retail.environment import get_environment, get_tasks
from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation


def replay(sim, task, skip=None):
    env = get_environment()
    tools = env.tools.get_tools()
    actions = task.evaluation_criteria.actions or []
    seen = {}
    steps = []
    messages = sim.messages
    i = 0
    while i < len(messages):
        message = messages[i]
        if message.role == "tool":
            raise ValueError(f"孤立工具返回 M{i + 1}")
        calls = getattr(message, "tool_calls", None) or []
        for offset, call in enumerate(calls, 1):
            if i + offset >= len(messages):
                raise ValueError("缺失工具返回")
            response = messages[i + offset]
            if response.role != "tool" or response.id != call.id:
                raise ValueError(f"工具返回错配 M{i + 1}")
            if skip == (i + 1, offset):
                continue
            name, args = call.name, call.arguments
            tool = tools.get(name)
            schema = None
            if tool:
                try:
                    tool.params.model_validate(args, strict=True)
                    schema = not (args.keys() - tool.params.model_fields.keys())
                except ValidationError:
                    schema = False
            actual = env.get_response(call)
            if (actual.error, actual.content) != (response.error, response.content):
                raise ValueError(f"重放返回不一致 M{i + 1}")
            refs = [a.arguments for a in actions if a.name == name]
            key = (name, json.dumps(args, sort_keys=True))
            step = {
                "message": i + 1, "offset": offset, "name": name,
                "TOOL": tool is not None, "SCHEMA": schema,
                "VALUES": args in refs if refs else None, "error": actual.error,
                "tool_type": env.tools.tool_type(name).value if tool else None,
                "repeat_of": seen.get(key),
                "completion_tokens": (message.usage or {}).get("completion_tokens"),
            }
            seen[key] = i + 1
            steps.append(step)
        i += 1 + len(calls)
    return env.get_db_hash(), steps


def diagnose(sim, task):
    criteria = task.evaluation_criteria
    if (sim.mode != "half_duplex" or task.initial_state is not None
            or criteria.nl_assertions or criteria.communicate_info):
        raise ValueError("仅支持无额外断言、无自定义初态的 Retail 半双工任务")
    result = evaluate_simulation(
        simulation=sim, task=task, evaluation_type=EvaluationType.ALL,
        solo_mode=False, domain="retail", strict_replay=True,
    )
    if (result.reward, result.db_check) != (sim.reward_info.reward, sim.reward_info.db_check):
        raise ValueError("官方重评与原始记录不一致")
    final_hash, steps = replay(sim, task)
    for step in steps:
        if step["repeat_of"] is not None:
            skip = (step["message"], step["offset"])
            try:
                reduced_hash, _ = replay(sim, task, skip)
                step["same_final_db"] = reduced_hash == final_hash
            except ValueError as exc:
                step["replay_error"] = str(exc)
    return {"id": task.id, "trial": sim.trial + 1, "reward": result.reward, "steps": steps}


def audit(source):
    data = json.loads(source.read_bytes())
    tasks = {t.id: t for t in get_tasks("base")}
    if data["info"]["environment_info"]["domain_name"] != "retail":
        raise ValueError("仅支持 Retail")
    for raw in data["tasks"]:
        if tasks[raw["id"]].model_dump(mode="json") != raw:
            raise ValueError("任务与本地 base 不一致")
    for raw in data["simulations"]:
        sim = SimulationRun.model_validate(raw)
        yield diagnose(sim, tasks[sim.task_id])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    for row in audit(args.source):
        print(json.dumps(row, ensure_ascii=False))
