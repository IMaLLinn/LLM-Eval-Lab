import hashlib
import json
import unicodedata
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
VERSION = "v1.2"
DEV_QUOTA = {"support": 40, "code": 24, "knowledge": 16}
HOLDOUT_QUOTA = {"support": 10, "code": 6, "knowledge": 4}
GRADERS = {"support": "judge_rubric", "knowledge": "judge_rubric", "code": "unit_test", "benchmark": "numeric"}
EVAL_TYPES = {"regression", "capability"}
REVIEW_STATES = {"pending_manual_review", "ai_reviewed", "reviewed"}


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def prompt_key(row):
    return " ".join(unicodedata.normalize("NFKC", row["prompt"]).split()).casefold()


def check_rows(rows, split):
    for row in rows:
        for field in ("id", "prompt", "origin", "review_status"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"{split}: 缺少有效字段 {field}")
        grader = GRADERS.get(row.get("category"))
        if not grader or row.get("grader_type") != grader or row.get("expected") is None:
            raise ValueError(f"{split}: 题型、评分器或参考答案无效")
        if row["review_status"] not in REVIEW_STATES:
            raise ValueError(f"{split}: 审核状态无效")
        if grader != "numeric" and (
            row.get("eval_type") not in EVAL_TYPES or row.get("difficulty") not in ("normal", "hard")
        ):
            raise ValueError(f"{split}: 业务题缺少有效的难度或显式评测标签")
        if grader == "judge_rubric" and not row.get("rubric"):
            raise ValueError(f"{split}: Judge 题缺少 rubric")
        if grader == "unit_test":
            cases = row.get("test_cases")
            if not row.get("entrypoint") or not cases or any(
                not isinstance(case.get("args"), list) or "expected" not in case for case in cases
            ):
                raise ValueError(f"{split}: 代码题缺少函数名或有效用例")
            if "fresh_return_arg" in row:
                index = row["fresh_return_arg"]
                if type(index) is not int or any(not 0 <= index < len(case["args"]) for case in cases):
                    raise ValueError(f"{split}: 代码题的新对象检查缺少有效的参数下标")
            if any(
                not isinstance(case["args_after"], list) or len(case["args_after"]) != len(case["args"])
                for case in cases if "args_after" in case
            ):
                raise ValueError(f"{split}: 代码题的调用后参数不匹配")
    if len({row["id"] for row in rows}) != len(rows) or len({prompt_key(row) for row in rows}) != len(rows):
        raise ValueError(f"{split}: 发现重复 ID 或题面")


def write_rows(path, rows):
    content = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def write_manifest(path, manifest):
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main():
    source = DATA / "questions.jsonl"
    source_bytes = source.read_bytes()
    if b"\r" in source_bytes:
        raise ValueError("公开源题库必须使用 LF 换行")
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    manifest_path = DATA / "dataset_manifest.json"
    if manifest_path.is_file():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        if previous["dataset_version"] == VERSION and previous["source"]["sha256"] != source_hash:
            raise ValueError("同一数据版本的公开源题库发生变化，请先更新数据集版本")
    questions = read_rows(source)
    check_rows(questions, "公开题库")
    calibration = read_rows(DATA / "calibration.jsonl") + read_rows(DATA / "calibration_v01.jsonl")
    cal_ids = {row.get("id") or row.get("question_id") for row in calibration}
    cal_prompts = {prompt_key(row) for row in calibration}
    dev, anchors = [], []
    for row in questions:
        if row["category"] == "benchmark":
            anchors.append({**row, "is_anchor": True, "eval_type": "anchor"})
        else:
            if row.get("split") != "dev":
                raise ValueError("公开业务题必须属于 dev")
            overlaps = row["id"] in cal_ids or prompt_key(row) in cal_prompts
            if row.get("calibration_overlap") is not overlaps:
                raise ValueError(f"题目 {row['id']} 的校准重叠标记与历史校准记录不符")
            dev.append({**row, "is_anchor": False})
    if Counter(row["category"] for row in dev) != DEV_QUOTA or len(anchors) != 30:
        raise ValueError("公开题库配额错误")

    holdout_path = DATA / "holdout_locked.jsonl"
    private_manifest = DATA / "private" / "holdout_manifest.json"
    holdout = []
    if holdout_path.is_file():
        holdout_bytes = holdout_path.read_bytes()
        if b"\r" in holdout_bytes:
            raise ValueError("本地留出集必须使用 LF 换行")
        holdout_hash = hashlib.sha256(holdout_bytes).hexdigest()
        if private_manifest.is_file():
            previous = json.loads(private_manifest.read_text(encoding="utf-8"))
            if previous["dataset_version"] == VERSION and previous["sha256"] != holdout_hash:
                raise ValueError("同一数据版本的私有留出集发生变化，请先更新数据集版本")
        holdout = read_rows(holdout_path)
        check_rows(holdout, "私有留出集")
        if Counter(row["category"] for row in holdout) != HOLDOUT_QUOTA or any(
            row.get("split") != "holdout" for row in holdout
        ):
            raise ValueError("私有留出集配额或划分错误")
        exposed = questions + calibration
        exposed_ids = {row.get("id") or row.get("question_id") for row in exposed}
        exposed_prompts = {prompt_key(row) for row in exposed}
        if any(row["id"] in exposed_ids or prompt_key(row) in exposed_prompts for row in holdout):
            raise ValueError("私有留出集与公开题库或校准集重叠")

    manifest = {
        "dataset_version": VERSION,
        "rubric_version": "v0.3",
        "hash_format": "SHA-256 over UTF-8 bytes with LF line endings",
        "source": {"path": "data/questions.jsonl", "count": len(questions), "sha256": source_hash},
        "files": {
            "dev": {
                "path": "data/dev.jsonl",
                "count": len(dev),
                "sha256": write_rows(DATA / "dev.jsonl", dev),
                "by_category": dict(Counter(row["category"] for row in dev)),
                "by_eval_type": dict(Counter(row["eval_type"] for row in dev)),
                "by_review_status": dict(Counter(row["review_status"] for row in dev)),
                "calibration_overlap_count": sum(row["calibration_overlap"] for row in dev),
                "calibration_nonoverlap_count": sum(not row["calibration_overlap"] for row in dev),
            },
            "anchors": {
                "path": "data/anchors.jsonl",
                "count": len(anchors),
                "sha256": write_rows(DATA / "anchors.jsonl", anchors),
                "by_review_status": dict(Counter(row["review_status"] for row in anchors)),
                "ambiguity_count": sum("ambiguity" in row for row in anchors),
            },
        },
        "holdout_quota": {"count": sum(HOLDOUT_QUOTA.values()), "by_category": HOLDOUT_QUOTA},
    }
    if holdout:
        private_manifest.parent.mkdir(exist_ok=True)
        write_manifest(private_manifest, {
            "dataset_version": VERSION,
            "count": len(holdout),
            "sha256": holdout_hash,
            "by_review_status": dict(Counter(row["review_status"] for row in holdout)),
            "ids": [row["id"] for row in holdout],
        })
    write_manifest(manifest_path, manifest)
    print(f"开发集 {len(dev)} 道，公开锚点 {len(anchors)} 道，已校验本地私有题 {len(holdout)} 道。")


if __name__ == "__main__":
    main()
