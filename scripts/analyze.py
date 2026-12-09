import argparse
import hashlib
import json
import random
from collections import defaultdict
from decimal import Decimal
from math import ceil, comb, erfc, fsum, isfinite, sqrt
from operator import ge, le, lt
from pathlib import Path
from statistics import mean, stdev

ROOT = Path(__file__).resolve().parent.parent


def load_rows(filename):
    with open(filename, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def validate(rows, questions, manifest):
    dev = manifest["files"]["dev"]
    question_map = {q["id"]: q for q in questions}
    if len(question_map) != len(questions) or len(questions) != dev.get("count", len(questions)):
        raise ValueError("开发集题量与清单不一致或存在重复 ID")

    expected = {(question_id, trial) for question_id in question_map for trial in (1, 2, 3)}
    actual = [(row["id"], row["trial"]) for row in rows]
    if any(type(trial) is not int for _, trial in actual):
        raise ValueError("试次必须是整数")

    actual_set = set(actual)
    if len(actual) != len(actual_set):
        raise ValueError("存在重复试次")

    missing = expected - actual_set
    extra = actual_set - expected
    if missing or extra:
        raise ValueError(f"缺失记录: {sorted(missing)}, 多余记录: {sorted(extra)}")

    if len({row["model"] for row in rows}) != 1:
        raise ValueError("混入不同模型的结果")

    if len({row["run_id"] for row in rows}) != 1:
        raise ValueError("混入不同运行批次")

    for row in rows:
        question = question_map[row["id"]]

        if row["dataset_version"] != manifest["dataset_version"]:
            raise ValueError("数据集版本不一致")

        if row["dataset_sha256"] != dev["sha256"]:
            raise ValueError("数据集指纹不一致")

        if type(row.get("calibration_overlap")) is not bool:
            raise ValueError(f"{row['id']} 的 calibration_overlap 不是布尔值")

        for field in ("category", "eval_type", "calibration_overlap"):
            if row.get(field) != question[field]:
                raise ValueError(f"{row['id']} 的 {field} 不一致")

        grading = row.get("grading")
        if not isinstance(grading, dict) or type(grading.get("pass")) is not bool:
            raise ValueError(f"{row['id']} 第 {row['trial']} 次尚未有效评分")


def question_scores(rows):
    groups = defaultdict(list)

    for row in rows:
        groups[row["id"]].append((row["trial"], row["grading"]["pass"]))

    scores = {}
    for question_id, trials in sorted(groups.items()):
        numbers = [trial for trial, _ in trials]
        if any(type(trial) is not int for trial in numbers) or sorted(numbers) != [1, 2, 3]:
            raise ValueError(f"{question_id} 试次不完整或重复")

        results = [result for _, result in trials]
        if any(type(result) is not bool for result in results):
            raise ValueError(f"{question_id} 存在未完成评分")

        scores[question_id] = sum(results) / 3
    return scores


def pass_metrics(rows):
    scores = list(question_scores(rows).values())
    if not scores:
        return {}

    total = len(scores)
    return {
        "questions": total,
        "requests": total * 3,
        "pass@1": fsum(scores) / total,
        "pass@3": sum(score > 0 for score in scores) / total,
        "pass^3": sum(score == 1 for score in scores) / total,
    }


def percentile(values, p):
    if not values:
        raise ValueError("没有延迟数据")
    if not 0 < p <= 1:
        raise ValueError("百分位比例必须在 (0, 1] 内")

    values = sorted(values)
    return values[ceil(len(values) * p) - 1]


def wilson(success, total):
    if not 0 <= success <= total:
        raise ValueError("通过数必须在 0 和题目数之间")
    if total == 0:
        return None

    z = 1.95996398454
    p = success / total
    denominator = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / denominator
    margin = z * sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denominator
    return max(0, center - margin), min(1, center + margin)


def bootstrap(values, repeats=10000, seed=42):
    if not values:
        return None
    if type(repeats) is not int or repeats < 1:
        raise ValueError("Bootstrap 次数必须是正整数")

    rng = random.Random(seed)
    n = len(values)
    means = [fsum(rng.choices(values, k=n)) / n for _ in range(repeats)]
    return percentile(means, 0.025), percentile(means, 0.975)


def mcnemar(n10, n01):
    total = n10 + n01
    if total == 0:
        return 1.0, "no_discordance"

    if total < 25:
        tail = sum(comb(total, i) for i in range(min(n10, n01) + 1))
        return min(1.0, 2 * tail / (2**total)), "exact"

    chi2 = max(0, abs(n10 - n01) - 1)**2 / total
    return erfc(sqrt(chi2 / 2)), "corrected_chi2"


def uncertainty(rows):
    scores = list(question_scores(rows).values())
    if not scores:
        return {}

    n = len(scores)
    majority = sum(score >= 2 / 3 for score in scores)
    all_pass = sum(score == 1 for score in scores)
    return {
        "majority@3": majority / n,
        "majority_ci": wilson(majority, n),
        "pass^3_ci": wilson(all_pass, n),
        "pass@1_ci": bootstrap(scores),
    }


def compare_models(rows_a, rows_b):
    scores_a = question_scores(rows_a)
    scores_b = question_scores(rows_b)
    if scores_a.keys() != scores_b.keys():
        raise ValueError("两个模型题目不一致")
    if not scores_a:
        raise ValueError("没有可比较的配对题目")

    differences = [
        int(scores_a[question_id] >= 2 / 3) - int(scores_b[question_id] >= 2 / 3)
        for question_id in scores_a
    ]
    n10 = differences.count(1)
    n01 = differences.count(-1)
    p_value, method = mcnemar(n10, n01)

    return {
        "questions": len(differences),
        "n10": n10,
        "n01": n01,
        "majority_difference": sum(differences) / len(differences),
        "difference_ci": bootstrap(differences),
        "p_value": p_value,
        "method": method,
        "significant": p_value < 0.05,
    }


def summarize(rows):
    metrics = pass_metrics(rows)
    if not metrics:
        return {}

    total = len(rows)
    latencies = [row["latency"] for row in rows]
    if any(type(value) not in (int, float) or not isfinite(value) or value < 0 for value in latencies):
        raise ValueError("逻辑请求延迟必须是有限非负数")

    metrics["mean_latency"] = sum(latencies) / total
    metrics["p95"] = percentile(latencies, 0.95)
    metrics["p99"] = percentile(latencies, 0.99)

    first_failures = 0
    known_cost = Decimal(0)
    unknown_cost_requests = 0

    for row in rows:
        attempts = row["attempts"]
        if not attempts:
            raise ValueError(f"{row['id']} 第 {row['trial']} 次缺少调用尝试")
        first_failures += attempts[0]["status"] != "success"

        costs = [attempt.get("cost") for attempt in attempts]
        known_cost += sum(Decimal(str(cost)) for cost in costs if cost is not None)
        unknown_cost_requests += any(cost is None for cost in costs)

    final_failures = sum(row["status"] != "success" for row in rows)
    api_failures = sum(row["status"] == "failed" for row in rows)
    metrics["first_failure_rate"] = first_failures / total
    metrics["final_failure_rate"] = final_failures / total
    metrics["final_api_failure_rate"] = api_failures / total
    metrics["retry_count"] = sum(row["retry_count"] for row in rows)

    successful_rows = [row for row in rows if row["status"] == "success"]
    known_formats = [
        row["grading"]["format_pass"] for row in successful_rows
        if type(row["grading"].get("format_pass")) is bool
    ]
    format_passed = sum(known_formats)
    metrics["format_pass_rate"] = format_passed / total
    metrics["format_unknown_count"] = len(successful_rows) - len(known_formats)
    metrics["format_rate_when_scored"] = format_passed / len(known_formats) if known_formats else None

    metrics["known_cost"] = float(known_cost)
    metrics["unknown_cost_requests"] = unknown_cost_requests
    metrics["average_cost"] = float(known_cost / total) if not unknown_cost_requests else None

    code_rows = [row for row in rows if row["category"] == "code"]
    if code_rows:
        tests_total = 0
        tests_passed = 0
        for row in code_rows:
            count = len(row["test_cases"])
            if count == 0:
                raise ValueError(f"{row['id']} 缺少代码单测")
            tests_total += count

            if row["status"] == "success":
                grading = row["grading"]
                passed = grading.get("tests_passed")
                if grading.get("tests_total") != count or type(passed) is not int or not 0 <= passed <= count:
                    raise ValueError(f"{row['id']} 第 {row['trial']} 次的单测结果不一致")
                tests_passed += passed

        metrics["tests_passed"] = tests_passed
        metrics["tests_total"] = tests_total
        metrics["unit_test_pass_rate"] = tests_passed / tests_total

    metrics.update(uncertainty(rows))
    return metrics


def release_gate(rows):
    overall = summarize(rows)
    support = pass_metrics([row for row in rows if row["category"] == "support"])
    code = summarize([row for row in rows if row["category"] == "code"])
    knowledge = pass_metrics([row for row in rows if row["category"] == "knowledge"])
    regression = pass_metrics([row for row in rows if row["eval_type"] == "regression"])
    critical_ids = {"support-011", "support-012", "support-021"}
    critical_rows = [row for row in rows if row["id"] in critical_ids]
    critical = None
    if {row["id"] for row in critical_rows} == critical_ids:
        critical = pass_metrics(critical_rows)["pass^3"]

    rules = (
        ("support_pass@1", support.get("pass@1"), ">=", 0.80),
        ("unit_test_pass_rate", code.get("unit_test_pass_rate"), ">=", 0.60),
        ("knowledge_pass@1", knowledge.get("pass@1"), ">=", 0.75),
        ("overall_pass@1", overall.get("pass@1"), ">=", 0.80),
        ("regression_pass^3", regression.get("pass^3"), ">=", 0.60),
        ("critical_pass^3", critical, ">=", 1.0),
        ("p95", overall.get("p95"), "<=", 5.0),
        ("final_api_failure_rate", overall.get("final_api_failure_rate"), "<", 0.01),
        ("average_cost", overall.get("average_cost"), "<=", 0.02),
    )
    comparisons = {">=": ge, "<=": le, "<": lt}
    excludes_manual_pause = any(
        row.get("latency_basis") == "sum_of_recorded_request_latencies_excluding_manual_pause"
        for row in rows
    )
    checks = {}
    for name, value, operator, threshold in rules:
        result = "UNKNOWN"
        if value is not None:
            result = "PASS" if comparisons[operator](value, threshold) else "FAIL"
        if name == "p95" and excludes_manual_pause and result == "PASS":
            result = "UNKNOWN"

        checks[name] = {
            "value": value,
            "operator": operator,
            "threshold": threshold,
            "status": result,
        }

    statuses = {check["status"] for check in checks.values()}
    verdict = "FAIL" if "FAIL" in statuses else "PASS" if statuses == {"PASS"} else "UNKNOWN"
    return {
        "verdict": verdict,
        "pass@1": overall.get("pass@1"),
        "p95": overall.get("p95"),
        "average_cost": overall.get("average_cost"),
        "checks": checks,
    }


def dominates(a, b):
    no_worse = (
        a["pass@1"] >= b["pass@1"]
        and a["p95"] <= b["p95"]
        and a["average_cost"] <= b["average_cost"]
    )
    strictly_better = (
        a["pass@1"] > b["pass@1"]
        or a["p95"] < b["p95"]
        or a["average_cost"] < b["average_cost"]
    )
    return no_worse and strictly_better


def pareto_frontier(models):
    eligible = [
        model for model in models
        if model["verdict"] == "PASS"
        and all(model.get(key) is not None for key in ("pass@1", "p95", "average_cost"))
    ]
    return [
        a for a in eligible
        if not any(dominates(b, a) for b in eligible if b is not a)
    ]


def regression_warning(history, current):
    if len(history) < 3:
        raise ValueError("至少需要三轮历史结果")

    mu = mean(history)
    sigma = stdev(history)
    lower = mu - 2 * sigma
    upper = mu + 2 * sigma
    return {
        "mean": mu,
        "std": sigma,
        "lower": lower,
        "upper": upper,
        "warning": current < lower,
    }


def calculate(filename, exclude_calibration_overlap=False, category=None, eval_type=None):
    rows = load_rows(filename)

    if exclude_calibration_overlap:
        if any(type(row.get("calibration_overlap")) is not bool for row in rows):
            raise ValueError("结果缺少校准重叠标记")
        rows = [row for row in rows if not row["calibration_overlap"]]

    if category is not None:
        rows = [row for row in rows if row["category"] == category]

    if eval_type is not None:
        rows = [row for row in rows if row["eval_type"] == eval_type]

    metrics = pass_metrics(rows)
    for key, value in metrics.items():
        if key.startswith("pass"):
            print(f"{key}: {value:.2%}")
        else:
            print(f"{key}: {value}")
    return metrics


def print_report(name, rows):
    print(f"\n===== {name} =====")

    for key, value in summarize(rows).items():
        if value is None:
            print(f"{key}: 未知")
        elif key.endswith("_ci"):
            print(f"{key}: [{value[0]:.2%}, {value[1]:.2%}]")
        elif key.startswith(("pass", "majority")) or key.endswith("_rate") or key == "format_rate_when_scored":
            print(f"{key}: {value:.2%}")
        elif isinstance(value, float):
            print(f"{key}: {value:.6f}")
        else:
            print(f"{key}: {value}")


def print_release_gate(rows):
    model = rows[0]["model"]
    result = release_gate(rows)
    print(f"\n===== {model} 发布门（全量开发集）=====")
    for name, check in result["checks"].items():
        value = "未知" if check["value"] is None else f"{check['value']:.6g}"
        print(f"{name}: {value} {check['operator']} {check['threshold']:.6g} → {check['status']}")
    print(f"正式结论: {result['verdict']}")
    return {**result, "model": model}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("filename")
    parser.add_argument("--exclude-calibration-overlap", action="store_true")
    parser.add_argument("--compare", help="用于全量开发集 Majority@3 主检验的第二份评分结果")
    args = parser.parse_args()

    dataset_path = ROOT / "data" / "dev.jsonl"
    manifest = json.loads((ROOT / "data" / "dataset_manifest.json").read_text(encoding="utf-8"))
    actual_hash = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    if actual_hash != manifest["files"]["dev"]["sha256"]:
        raise ValueError("开发集哈希不一致")

    rows = load_rows(args.filename)
    questions = load_rows(dataset_path)
    validate(rows, questions, manifest)

    rows_b = None
    if args.compare:
        rows_b = load_rows(args.compare)
        validate(rows_b, questions, manifest)
        map_b = {(row["id"], row["trial"]): row for row in rows_b}
        for row in rows:
            other = map_b[(row["id"], row["trial"])]
            for field in ("prompt_version", "rubric_version", "grader_version", "temperature",
                          "top_p", "max_tokens", "thinking"):
                if row.get(field) is None or row[field] != other.get(field):
                    raise ValueError(f"{row['id']} 第 {row['trial']} 次比较配置缺失或不一致: {field}")

        print("\n===== 双模型配对主检验（全量开发集 Majority@3）=====")
        print(f"A: {rows[0]['model']}，B: {rows_b[0]['model']}")
        for key, value in compare_models(rows, rows_b).items():
            if key == "majority_difference":
                print(f"{key}: {value * 100:+.2f} pp")
            elif key == "difference_ci":
                print(f"{key}: [{value[0] * 100:+.2f}, {value[1] * 100:+.2f}] pp")
            elif key == "p_value":
                print(f"{key}: {value:.6g}")
            else:
                print(f"{key}: {value}")

    gates = [print_release_gate(rows)]
    if rows_b is not None:
        gates.append(print_release_gate(rows_b))
        frontier = pareto_frontier(gates)
        print("\n===== 帕累托前沿（正式通过发布门）=====")
        print("、".join(candidate["model"] for candidate in frontier) if frontier else "暂无合格候选")

    if args.exclude_calibration_overlap:
        rows = [row for row in rows if not row["calibration_overlap"]]

    print_report("综合结果", rows)
    for category in ("support", "code", "knowledge"):
        print_report(category, [row for row in rows if row["category"] == category])

    for eval_type in ("regression", "capability"):
        print_report(eval_type, [row for row in rows if row["eval_type"] == eval_type])

    if not args.exclude_calibration_overlap:
        print_report("校准非重叠分片", [row for row in rows if not row["calibration_overlap"]])
