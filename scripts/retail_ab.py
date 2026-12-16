"""Offline preflight and paired comparison for the Week 5 intervention."""
import json
import sys
from pathlib import Path

from analyze import ROOT, compare_models, load_rows, question_scores
from parse_tau2 import retail_report, retail_summary

TASKS = "0 1 6 5 11 15 17 22 35 66".split()
MODEL = "dashscope/qwen-flash-2025-07-28"
CHANGE = ("When the relevant state has not changed, use the previous tool result "
          "instead of repeating the same call with identical arguments, unless "
          "a transient failure or a required verification justifies a retry.")
ARGS = ("tau2 run --domain retail --task-split-name base --agent llm_agent "
        f"--user user_simulator --agent-llm {MODEL} --user-llm {MODEL} "
        f"--task-ids {' '.join(TASKS)} --num-trials 3 --max-concurrency 1 "
        "--max-steps 30 --max-errors 10 --timeout 180 --max-retries 0 "
        "--seed 42 --save-to retail_no_repeat_v1").split()


def compare(before, after):
    def config(rows):
        fields = ("trial_seed", "run_seed", "framework_commit", "model", "user_model",
                  "agent_llm_args", "user_llm_args", "domain")
        return {(r["id"], r["trial"]): [r[k] for k in fields] for r in rows}

    if config(before) != config(after):
        raise ValueError("任务、种子或配置不匹配")
    a, b = question_scores(before), question_scores(after)
    print("B", retail_summary(after))
    print("B-A", compare_models(after, before))
    print("逐题 pass@1 变化", {k: b[k] - a[k] for k in TASKS})
    print("关键题退步", [k for k in ("15", "17") if b[k] < 1])


if __name__ == "__main__":
    before = load_rows(ROOT / "runs/retail_week5.jsonl")
    print("A", retail_summary(before))
    print(CHANGE, " ".join(ARGS))
    if len(sys.argv) == 2:
        path = Path(sys.argv[1])
        after, _ = retail_report([path], TASKS)
        if {r["simulation_id"] for r in before} & {r["simulation_id"] for r in after}:
            raise ValueError("不能复用原模拟作为改进结果")
        compare(before, after)
