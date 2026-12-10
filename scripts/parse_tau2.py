import argparse
import hashlib
import json
from math import isfinite
from pathlib import Path


def parse_tau2(source):
    raw = Path(source).read_bytes()
    data = json.loads(raw)
    raw_sha256 = hashlib.sha256(raw).hexdigest()
    info = data["info"]

    task_ids = [task["id"] for task in data["tasks"]]
    num_trials = info["num_trials"]
    if len(task_ids) != len(set(task_ids)) or type(num_trials) is not int or num_trials < 1:
        raise ValueError("任务清单或试次数非法")

    expected = {(task_id, trial) for task_id in task_ids for trial in range(num_trials)}
    seen = set()
    rows = []

    for sim in data["simulations"]:
        trial = sim["trial"]
        key = (sim["task_id"], trial)
        if type(trial) is not int or key not in expected or key in seen:
            raise ValueError(f"非法或重复试次: {key}")
        seen.add(key)

        reward_info = sim.get("reward_info") or {}
        reward = reward_info.get("reward")
        if reward is not None and (type(reward) not in (int, float) or not 0 <= reward <= 1):
            raise ValueError(f"非法 reward: {key}")

        latency = sim["duration"]
        agent_cost = sim.get("agent_cost")
        user_cost = sim.get("user_cost")
        for value in (latency, agent_cost, user_cost):
            if value is not None and (
                type(value) not in (int, float) or not isfinite(value) or value < 0
            ):
                raise ValueError(f"非法耗时或费用: {key}")

        messages = sim["messages"]
        rows.append({
            "id": sim["task_id"],
            "trial": trial + 1,
            "category": "agent",
            "domain": info["environment_info"]["domain_name"],
            "model": info["agent_info"]["llm"],
            "user_model": info["user_info"]["llm"],
            "agent_llm_args": info["agent_info"]["llm_args"],
            "user_llm_args": info["user_info"]["llm_args"],
            "framework_commit": info["git_commit"],
            "run_seed": info["seed"],
            "trial_seed": sim.get("seed"),
            "simulation_id": sim["id"],
            "raw_sha256": raw_sha256,
            "latency": latency,
            "agent_cost": agent_cost,
            "user_cost": user_cost,
            "cost": agent_cost + user_cost if agent_cost is not None and user_cost is not None else None,
            "currency": "USD",
            "termination_reason": sim["termination_reason"],
            "tool_calls": sum(len(message.get("tool_calls") or []) for message in messages),
            "tool_errors": sum(
                message.get("error") is True for message in messages if message["role"] == "tool"
            ),
            "grading": {
                "pass": None if reward is None else reward == 1,
                "reward": reward,
                "db_match": (reward_info.get("db_check") or {}).get("db_match"),
            },
            "official_reward_info": reward_info,
            "messages": messages,
        })

    if seen != expected:
        raise ValueError(f"缺少试次: {expected - seen}")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    if args.output.exists() and args.output.samefile(args.source):
        parser.error("输出文件必须与原始结果不同")

    rows = parse_tau2(args.source)
    with args.output.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"成功转换 {len(rows)} 条 Agent 评测记录")
