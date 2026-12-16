"""Reduce the append-only paid batch without making network calls."""
import json
from collections import defaultdict

from analyze import load_rows
from check_contamination import matches
from panel_judge import gold_rows, agreement
from stress_test import summarize
from week5_batch import jobs, RUNS, LOG


def parse(job, group, response):
    if response.get("status") != 200 or response.get("error"):
        raise ValueError("request")
    raw = json.loads(response["raw"])
    choice = raw["choices"][0]
    text = choice["message"]["content"]
    if choice["finish_reason"] != "stop" or not text.strip():
        raise ValueError("incomplete")
    base = dict(id=job["id"], request_id=raw["id"])
    if group == "prefix":
        scores = matches(job["target"], text)
        return dict(base, prefix=job["prefix"], completion=text, scores=scores,
                    flag=scores[0] or any(v is not None and v >= .75 for v in scores[1:]))
    output = json.loads(text)
    if group == "criteria":
        field = "criteria" if "criteria" in output else "rubric"
        criteria = output[field]
        drift = field != "criteria" or any("reason" not in c for c in criteria)
        criteria = [{"pass": c["pass"], "reason": c.get("reason", c.get("evidence"))}
                    for c in criteria]
        expected = json.loads(job["payload"]["messages"][-1]["content"])["rubric"]
        if len(criteria) != len(expected) or any(
            type(c["pass"]) is not bool or not isinstance(c["reason"], str)
            or not c["reason"].strip() for c in criteria
        ):
            raise ValueError("invalid checklist")
        return dict(base, criteria=criteria, field_drift=drift)
    if (type(output["content_pass"]) is not bool or not isinstance(output["reason"], str)
            or not output["reason"].strip()):
        raise ValueError("invalid verdict")
    return dict(base, digest=job["digest"], group=group,
                content_pass=output["content_pass"], reason=output["reason"])


def main():
    plan = dict(jobs())
    started, finished = {}, {}
    for event in load_rows(LOG):
        key = event["key"]
        if "payload" in event:
            if key in started or event["payload"] != plan[key]["payload"]:
                raise ValueError("重复或变更的请求")
            started[key] = event
        elif key in started and key not in finished:
            finished[key] = event
        else:
            raise ValueError("响应无对应请求或重复")
    gold = {r["id"]: r for r in gold_rows()}
    report = {"attempts": len(started), "missing": sorted(plan.keys() - started.keys()),
              "errors": {}, "groups": {}}
    outputs = {"prefix": [], "stress": [], "criteria": []}
    pairs = defaultdict(list)
    for key, start in started.items():
        group, case = key.split("/")
        info = report["groups"].setdefault(group, dict(n=0, valid=0, input=0, output=0,
                                                       units=0, unknown=0))
        info["n"] += 1
        response = finished.get(key, {})
        try:
            usage = json.loads(response["raw"])["usage"]
            info["input"] += usage["prompt_tokens"]
            info["output"] += usage["completion_tokens"]
            info["units"] += 15*usage["prompt_tokens"] + 150*usage["completion_tokens"]
        except (KeyError, ValueError, TypeError):
            info["unknown"] += 1
        try:
            row = parse(plan[key], group, response)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            report["errors"][key] = [response.get("status"), response.get("error"), str(exc)[:100]]
            continue
        info["valid"] += 1
        outputs[group if group in outputs else "stress"].append(row)
        if group != "prefix":
            r = gold[case]
            before = r["grading"]["content_pass"]
            after = all(c["pass"] for c in row["criteria"]) if group == "criteria" else row["content_pass"]
            pairs[group].append((r["question_id"], before, after, r["human_content_pass"]))
            if before != after:
                info.setdefault("changes", []).append([case, before, after])
    for group, values in pairs.items():
        info = report["groups"][group]
        info["attempted"] = info.pop("n")
        info.update(summarize(values))
        info["control_pass"] = sum(v[1] for v in values)
        info["new_pass"] = sum(v[2] for v in values)
        info["vs_gold"] = agreement([(v[3], v[2]) for v in values])
    prefixes = outputs["prefix"]
    report["field_drift"] = [r["id"] for r in outputs["criteria"] if r["field_drift"]]
    report["flags"] = [r["id"] for r in prefixes if r["flag"]]
    report["exact"] = sum(r["scores"][0] for r in prefixes)
    report["estimated_cny"] = sum(v["units"] for v in report["groups"].values()) / 1e8
    report["reserved_cny"] = sum(finished.get(k, r)["units"] for k, r in started.items()) / 1e8
    for group, rows in outputs.items():
        with (RUNS / f"{group}_responses.jsonl").open("w", encoding="utf8") as f:
            for row in rows:
                print(json.dumps(row, ensure_ascii=False), file=f)
    (RUNS / "week5_metrics.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(len(started), len(finished), report["estimated_cny"], report["errors"])


if __name__ == "__main__":
    main()
