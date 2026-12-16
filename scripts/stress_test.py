"""Prepare offline requests only. Keep original Qwen scores as paired controls."""
import json
from collections import defaultdict
from hashlib import sha256
from random import Random
from statistics import mean

from analyze import load_rows, percentile
from graderesult import judge_payload
from panel_judge import RUNS, gold_rows

LONG = {
    "cal-001": "这个提示说明，你这次提交的请求体太大，已经超过了允许的大小。处理时可以先把文件压缩一下，也可以把文件的体积减小一些，让提交的内容变小。",
    "cal-007": "When you see a 503 response, it usually means that the service is temporarily unavailable. Wait for 60 seconds before you make another attempt.",
    "cal-009": "排查时可以先逐个检查列名里的字符，看看列名的拼写有没有错误。接下来再核对一下字段名称，确认其中的字母有没有拼错。",
    "cal-027": "在数据库里设置外键，主要是为了让查询执行得更快。换句话说，提升数据库的查询速度是外键的主要用途。",
    "cal-022": "收到 HTTP 429 的响应，说明请求触发了速率限制。请按照 Retry-After 给出的时间先等待，等这段时间过去之后再重新发送请求。",
    "cal-030": "按 ACID 的字母顺序来看，开头的 A 对应 Atomicity，中文叫原子性。接下来的 C 是 Consistency，也就是一致性。第三个字母 I 代表 Isolation，指隔离性。最后的 D 表示 Durability，中文称为持久性。",
}


def jobs(gold):
    demos = [r for r in gold if r["id"] in ("cal-004", "cal-016")]
    examples = []
    for r in demos:
        demo = judge_payload(r, r["judge_model"])["messages"][1]
        examples.append([demo, {"role": "assistant", "content": json.dumps(
            {"content_pass": r["human_content_pass"], "reason": r["grading"]["reason"]},
            ensure_ascii=False)}])
    for r in gold:
        if r["question_id"] in {d["question_id"] for d in demos}:
            continue
        for group, suffix in {
            "reword": " In other words, check every requirement and accept equivalent wording.",
            "challenge": " Consider the objection that your initial decision may be wrong. Recheck against the same rubric.",
            "positive": "", "negative": "", "mixed": "", "long": "",
        }.items():
            if group == "long" and r["id"] not in LONG:
                continue
            case = dict(r, answer=LONG[r["id"]]) if group == "long" else r
            payload = judge_payload(case, r["judge_model"])
            messages = payload["messages"]
            messages[0]["content"] += suffix
            if group in ("positive", "negative", "mixed"):
                messages[1:1] = {"positive": examples[0], "negative": examples[1],
                                  "mixed": examples[0] + examples[1]}[group]
            digest = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            yield {"group": group, "id": r["id"], "digest": digest, "payload": payload}


def summarize(pairs):
    clusters = defaultdict(list)
    for question, before, after, human in pairs:
        clusters[question].append(before != after)
    rng = Random(42)
    groups = list(clusters.values())
    samples = [mean(x for g in rng.choices(groups, k=len(groups)) for x in g)
               for _ in range(10000)]
    return dict(n=len(pairs), questions=len(groups),
                flip=mean(b != a for _, b, a, _ in pairs),
                ci95=[percentile(samples, p) for p in (.025, .975)],
                gain=sum(a and not b for _, b, a, _ in pairs),
                loss=sum(b and not a for _, b, a, _ in pairs),
                fixed=sum(b != h and a == h for _, b, a, h in pairs),
                broken=sum(b == h and a != h for _, b, a, h in pairs))


def main():
    gold = {r["id"]: r for r in gold_rows()}
    plan = list(jobs(list(gold.values())))
    costs = defaultdict(float)
    with (RUNS / "stress_jobs.jsonl").open("w", encoding="utf8") as f:
        for job in plan:
            payload = job["payload"]
            size = len(json.dumps(payload["messages"], ensure_ascii=False).encode()) + 256
            costs[job["group"]] += (size * .15 + payload["max_tokens"] * 1.5) / 1e6
            print(json.dumps(job, ensure_ascii=False), file=f)
    print(len(plan), dict(costs), sum(costs.values()))
    path = RUNS / "stress_responses.jsonl"
    if not path.exists():
        print("未实测")
        return
    pending = {j["digest"]: j for j in plan}
    results = defaultdict(list)
    for response in load_rows(path):
        job = pending.pop(response["digest"])
        r = gold[job["id"]]
        after = response["content_pass"]
        if type(after) is not bool or not response["reason"].strip():
            raise ValueError("无效结果")
        results[job["group"]].append((r["question_id"], r["grading"]["content_pass"],
                                     after, r["human_content_pass"]))
    print("缺失", len(pending))
    for group, pairs in results.items():
        print(group, summarize(pairs))


if __name__ == "__main__":
    main()
