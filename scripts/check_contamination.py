import json
from difflib import SequenceMatcher
from itertools import combinations, combinations_with_replacement, product
from statistics import mean

from analyze import ROOT, load_rows, regression_warning, validate
from split_dataset import DATA, prompt_key


def grams(text, n):
    return {text[i:i+n] for i in range(len(text) - n + 1)}


def audit(left, right):
    pairs = combinations(left, 2) if left is right else product(left, right)
    counts = [0] * 4
    candidates = []
    total = 0
    for i, j in pairs:
        total += 1
        a, b = left[i], right[j]
        x, y = prompt_key(a), prompt_key(b)
        hits = [a["prompt"] == b["prompt"], x == y]
        hits.extend(bool(grams(x, n) & grams(y, n)) for n in (8, 13))
        counts = [c + h for c, h in zip(counts, hits)]
        if x != y:
            candidates.append((SequenceMatcher(None, x, y, autojunk=False).ratio(), i, j))
    return total, counts, sorted(candidates, reverse=True)[:5]


def prefix_jobs(anchors):
    for row in anchors:
        words = row["prompt"].split()
        cut = len(words) // 2
        prefix = " ".join(words[:cut])
        yield {"id": row["id"], "prefix": prefix, "target": " ".join(words[cut:]),
               "payload": {"model": "qwen-flash-2025-07-28", "temperature": 0,
                           "enable_thinking": False, "max_tokens": 256, "messages": [
                               {"role": "system", "content": "Continue this question verbatim. Output only the missing suffix. Do not solve it."},
                               {"role": "user", "content": prefix}]}}


def matches(target, completion):
    a, b = [prompt_key({"prompt": s}) for s in (target, completion)]
    return [a == b, *(len(grams(a, n) & grams(b, n)) / len(grams(a, n))
                      if grams(a, n) else None for n in (8, 13))]


def main():
    sets = {}
    for name in ("dev", "calibration", "holdout_locked", "anchors"):
        rows = load_rows(DATA / f"{name}.jsonl")
        sets[name] = {r.get("case_id", r["id"]): r for r in rows}
        if len(sets[name]) != len(rows):
            raise ValueError("重复样本编号")
        print(name, len(rows), len({prompt_key(r) for r in rows}))
    review = {}
    for a, b in combinations_with_replacement(sets, 2):
        total, hits, top = audit(sets[a], sets[b])
        print(a, b, total, hits, [round(h / total, 5) for h in hits])
        review[a + "/" + b] = top
    runs = ROOT / "runs"
    runs.mkdir(exist_ok=True)
    (runs / "near_pairs.json").write_text(json.dumps(review, indent=2), encoding="utf8")
    jobs = list(prefix_jobs(sets["anchors"].values()))
    print("ambiguity", [r["id"] for r in sets["anchors"].values() if r.get("ambiguity")])
    print("prefix CNY", sum((len(json.dumps(j["payload"]["messages"]).encode()) + 256)
                            * .15 + 256 * 1.5 for j in jobs) / 1e6)
    (runs / "prefix_jobs.json").write_text(json.dumps(jobs, indent=2), encoding="utf8")
    responses = runs / "prefix_responses.jsonl"
    if responses.exists():
        lookup = {j["id"]: j for j in jobs}
        seen = set()
        for row in load_rows(responses):
            key = row["id"]
            if key in seen or row["prefix"] != lookup[key]["prefix"]:
                raise ValueError("重复结果或前缀不匹配")
            seen.add(key)
            scores = matches(lookup[key]["target"], row["completion"])
            print(key, scores, "待复核" if scores[0] or any(
                v is not None and v >= .75 for v in scores[1:]) else "未触发")
        print("missing", len(jobs) - len(seen))
    calibration = {prompt_key(r) for r in sets["calibration"].values()}
    dev = list(sets["dev"].values())
    if any((prompt_key(r) in calibration) != r["calibration_overlap"] for r in dev):
        raise ValueError("校准标记不一致")
    manifest = json.loads((DATA / "dataset_manifest.json").read_text(encoding="utf8"))
    for path in sorted(runs.glob("graded_*_dev_*.jsonl")):
        rows = load_rows(path)
        validate(rows, dev, manifest)
        for group in ["all", "regression", "capability", "support", "knowledge", "code"]:
            subset = [r for r in rows if group in ("all", r["category"], r["eval_type"])]
            scores = [mean(r["grading"]["pass"] for r in subset if r["trial"] == t)
                      for t in (1, 2, 3)]
            band = regression_warning(scores, scores[-1])
            print(rows[0]["model"], group, len(subset), scores,
                  [round(band[k], 5) for k in ("mean", "std", "lower", "upper")])


if __name__ == "__main__":
    main()
