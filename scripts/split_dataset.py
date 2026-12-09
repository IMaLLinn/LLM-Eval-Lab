import hashlib
import json
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
VERSION = "v1.1-draft-80dev-20holdout-30anchor"
DEV_QUOTA = {"support": 40, "code": 24, "knowledge": 16}
HOLDOUT_QUOTA = {"support": 10, "code": 6, "knowledge": 4}
GRADERS = {"support": "judge_rubric", "knowledge": "judge_rubric", "code": "unit_test", "benchmark": "numeric"}


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def prompt_key(row):
    return " ".join(row["prompt"].split()).casefold()


def check_rows(rows, split):
    for row in rows:
        for field in ("id", "prompt", "origin", "review_status"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"{split}: 缺少有效字段 {field}")
        grader = GRADERS.get(row.get("category"))
        if not grader or row.get("grader_type") != grader or row.get("expected") is None:
            raise ValueError(f"{split}: 题型、评分器或参考答案无效")
        if grader == "judge_rubric" and not row.get("rubric"):
            raise ValueError(f"{split}: Judge 题缺少 rubric")
        if grader == "unit_test" and (
            not row.get("entrypoint") or not row.get("test_cases")
            or any(not isinstance(case.get("args"), list) or "expected" not in case for case in row["test_cases"])
        ):
            raise ValueError(f"{split}: 代码题缺少函数名或有效用例")
    if len({row["id"] for row in rows}) != len(rows) or len({prompt_key(row) for row in rows}) != len(rows):
        raise ValueError(f"{split}: 发现重复 ID 或题面")


def write_rows(path, rows):
    content = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def write_manifest(path, manifest):
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main():
    questions = read_rows(DATA / "questions.jsonl")
    check_rows(questions, "公开题库")
    dev, anchors = [], []
    for row in questions:
        if row["category"] == "benchmark":
            anchors.append({**row, "is_anchor": True, "eval_type": "anchor"})
        else:
            eval_type = row.get("eval_type", "capability" if row.get("difficulty") == "hard" else "regression")
            if row.get("split") != "dev" or eval_type not in ("regression", "capability"):
                raise ValueError("公开业务题必须属于 dev，且具有有效的评测标签")
            dev.append({**row, "is_anchor": False, "eval_type": eval_type})
    if Counter(row["category"] for row in dev) != DEV_QUOTA or len(anchors) != 30:
        raise ValueError("公开题库配额错误")

    holdout_path = DATA / "holdout_locked.jsonl"
    holdout = []
    if holdout_path.is_file():
        holdout = read_rows(holdout_path)
        check_rows(holdout, "私有留出集")
        if Counter(row["category"] for row in holdout) != HOLDOUT_QUOTA or any(
            row.get("split") != "holdout" or row.get("eval_type") not in ("regression", "capability")
            for row in holdout
        ):
            raise ValueError("私有留出集配额、划分或标签错误")
        exposed = questions + read_rows(DATA / "calibration.jsonl") + read_rows(DATA / "calibration_v01.jsonl")
        exposed_ids = {row.get("id") or row.get("question_id") for row in exposed}
        exposed_prompts = {prompt_key(row) for row in exposed}
        if any(row["id"] in exposed_ids or prompt_key(row) in exposed_prompts for row in holdout):
            raise ValueError("私有留出集与公开题库或校准集重叠")

    manifest = {
        "dataset_version": VERSION,
        "hash_format": "SHA-256 over UTF-8 bytes with LF line endings",
        "files": {
            "dev": {
                "path": "data/dev.jsonl",
                "count": len(dev),
                "sha256": write_rows(DATA / "dev.jsonl", dev),
                "by_category": dict(Counter(row["category"] for row in dev)),
                "by_eval_type": dict(Counter(row["eval_type"] for row in dev)),
            },
            "anchors": {
                "path": "data/anchors.jsonl",
                "count": len(anchors),
                "sha256": write_rows(DATA / "anchors.jsonl", anchors),
            },
        },
        "holdout_quota": {"count": sum(HOLDOUT_QUOTA.values()), "by_category": HOLDOUT_QUOTA},
    }
    if holdout:
        private_dir = DATA / "private"
        private_dir.mkdir(exist_ok=True)
        write_manifest(private_dir / "holdout_manifest.json", {
            "dataset_version": VERSION,
            "count": len(holdout),
            "sha256": write_rows(holdout_path, holdout),
            "ids": [row["id"] for row in holdout],
        })
    write_manifest(DATA / "dataset_manifest.json", manifest)
    print(f"开发集 {len(dev)} 道，公开锚点 {len(anchors)} 道，已校验本地私有题 {len(holdout)} 道。")


if __name__ == "__main__":
    main()
