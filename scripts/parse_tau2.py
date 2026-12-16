import argparse
import hashlib
import json
from math import fsum, isfinite
from pathlib import Path


def parse_tau2(source):
    raw = Path(source).read_bytes()
    return parse_results(json.loads(raw), hashlib.sha256(raw).hexdigest())


def parse_results(data, raw_sha256):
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


def retail_summary(rows):
    if __package__:
        from .analyze import pass_metrics, percentile
    else:
        from analyze import pass_metrics, percentile

    metrics = pass_metrics(rows)
    metrics["simulations"] = metrics.pop("requests")
    latencies = [row["latency"] for row in rows if row["latency"] is not None]
    costs = [row["cost"] for row in rows if row["cost"] is not None]
    return {
        **metrics,
        "mean_seconds": fsum(latencies) / len(latencies) if latencies else None,
        "p95_seconds": percentile(latencies, 0.95) if latencies else None,
        "missing_latency": len(rows) - len(latencies),
        "known_usd": fsum(costs) if costs else None,
        "missing_cost": len(rows) - len(costs),
        "total_usd": fsum(costs) if len(costs) == len(rows) else None,
        "tool_calls": sum(row["tool_calls"] for row in rows),
        "tool_errors": sum(row["tool_errors"] for row in rows),
    }


def retail_report(sources, task_ids):
    rows = []
    baseline = None
    for source in sources:
        raw = source.read_bytes()
        data = json.loads(raw)
        info = data["info"]
        if baseline is None:
            baseline = info
        if info != baseline or info["environment_info"]["domain_name"] != "retail":
            raise ValueError("Retail 批次配置不一致")
        for task in data["tasks"]:
            criteria = task["evaluation_criteria"]
            if (criteria["reward_basis"] != ["DB", "NL_ASSERTION"]
                    or criteria.get("nl_assertions") or criteria.get("communicate_info")
                    or criteria.get("env_assertions") or task.get("initial_state")):
                raise ValueError("任务评分口径不一致")
        for sim in data["simulations"]:
            if sim["mode"] != "half_duplex" or sim.get("policy") != info["environment_info"]["policy"]:
                raise ValueError("模拟模式或策略不一致")
            reward_info = sim.get("reward_info") or {}
            if sim["termination_reason"] in ("agent_stop", "user_stop"):
                if (reward_info.get("reward_basis") != ["DB", "NL_ASSERTION"]
                        or not reward_info.get("db_check")):
                    raise ValueError("正常结束的试次缺少预期官方评分")
            elif reward_info.get("reward") != 0:
                raise ValueError("提前终止的试次缺少官方零分")
        rows.extend(parse_results(data, hashlib.sha256(raw).hexdigest()))

    if len(set(task_ids)) != len(task_ids) or set(task_ids) != {r["id"] for r in rows}:
        raise ValueError("任务与预选清单不一致")
    if len({r["simulation_id"] for r in rows}) != len(rows):
        raise ValueError("重复模拟 ID")
    for trial in (1, 2, 3):
        seeds = {r["trial_seed"] for r in rows if r["trial"] == trial}
        if None in seeds or len(seeds) != 1:
            raise ValueError("试次种子缺失或不一致")
    report = {"overall": retail_summary(rows)}
    report["tasks"] = {
        task_id: retail_summary([r for r in rows if r["id"] == task_id])
        for task_id in task_ids
    }
    return rows, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--extra", type=Path, help="同配置的 Retail 扩样结果")
    parser.add_argument("--task-ids", nargs="+", help="核对预选任务并汇总三试次指标")
    args = parser.parse_args()

    sources = [args.source] + ([args.extra] if args.extra else [])
    if args.output.exists() and any(args.output.samefile(path) for path in sources):
        parser.error("输出文件必须与原始结果不同")

    if args.task_ids:
        rows, report = retail_report(sources, args.task_ids)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.extra:
        parser.error("合并时必须提供 --task-ids")
    else:
        rows = parse_tau2(args.source)
    with args.output.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"成功转换 {len(rows)} 条 Agent 评测记录")
