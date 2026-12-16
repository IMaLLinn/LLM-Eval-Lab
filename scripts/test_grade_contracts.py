import json
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from analyze import (
    bootstrap, calculate, compare_models, mcnemar, pareto_frontier, percentile,
    regression_warning, release_gate, summarize, uncertainty, validate, wilson,
)
from graderesult import JudgeFailure, grade_code, grade_format, grade_results, grade_with_llm


def scored_trials(question_id, results, **fields):
    return [
        {**fields, "id": question_id, "trial": trial, "grading": {"pass": result}}
        for trial, result in enumerate(results, 1)
    ]


class GradeContracts(unittest.TestCase):
    def grade(self, code, cases, **contract):
        item = {"id": "fixture", "answer": code, "entrypoint": "solve", "test_cases": cases, **contract}
        with patch("builtins.input", return_value="y"), redirect_stdout(StringIO()):
            return grade_code(item, review_code=True)

    def test_nested_types_are_strict(self):
        cases = [{"args": [], "expected": {"items": [[1, 1.0]]}}]
        self.assertIs(self.grade("def solve(): return {'items': [[1, 1.0]]}", cases)["pass"], True)
        for code in (
            "def solve(): return {'items': [[True, 1.0]]}",
            "def solve(): return {'items': [[1, 1]]}",
            "def solve(): return {'items': [(1, 1.0)]}",
            "class Text(str): pass\ndef solve(): return {Text('items'): [[1, 1.0]]}",
        ):
            with self.subTest(code=code):
                self.assertIs(self.grade(code, cases)["pass"], False)

    def test_new_return_object_is_required_only_when_declared(self):
        cases = [{"args": [[1, 2]], "expected": [1, 2]}, {"args": [[]], "expected": []}]
        same = "def solve(items): return items"
        fresh = "def solve(items): return list(items)"
        self.assertIs(self.grade(same, cases)["pass"], True)
        self.assertIs(self.grade(fresh, cases, fresh_return_arg=0)["pass"], True)
        self.assertIs(self.grade(same, cases, fresh_return_arg=0)["pass"], False)

    def test_post_call_arguments_checked_only_for_explicit_case(self):
        code = "def solve(items):\n    items.append(2)\n    return items"
        case = {"args": [[1]], "expected": [1, 2]}
        self.assertIs(self.grade(code, [case])["pass"], True)
        case["args_after"] = [[1]]
        self.assertIs(self.grade("def solve(items): return items + [2]", [case])["pass"], True)
        self.assertIs(self.grade(code, [case])["pass"], False)

    def test_one_sentence_constraint_is_opt_in(self):
        spec = {"type": "plain", "max_sentences": 1}
        self.assertTrue(grade_format({"answer": "先分配，再释放。", "format_spec": spec}))
        self.assertTrue(grade_format({"answer": "比例为 1.5 倍", "format_spec": spec}))
        self.assertFalse(grade_format({"answer": "先分配。再释放。", "format_spec": spec}))
        self.assertTrue(grade_format({"answer": "先分配。再释放。"}))

    def test_model_failure_and_judge_failure_have_different_outcomes(self):
        rows = [
            {"id": "failed", "status": "failed", "split": "dev", "grader_type": "judge_rubric"},
            {"id": "judge", "status": "success", "split": "dev", "grader_type": "judge_rubric",
             "answer": "格式有效的示例"},
            {"id": "bad-format", "status": "success", "split": "dev", "grader_type": "judge_rubric",
             "answer": "普通文字", "format_spec": {"type": "json", "required_keys": ["answer"]}},
        ]
        rate_limit = HTTPError("https://example.invalid", 429, "fixture", None, None)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "raw.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            with patch("graderesult.grade_with_llm", side_effect=[rate_limit, {"content_pass": True}]) as judge:
                with redirect_stdout(StringIO()):
                    grade_results(path)
            saved = [json.loads(line) for line in path.with_name("graded_raw.jsonl").read_text(encoding="utf-8").splitlines()]

        self.assertEqual(judge.call_count, 2)
        self.assertIs(saved[0]["grading"]["pass"], False)
        self.assertEqual(saved[0]["grading"]["error_type"], "model_request_failure")
        self.assertIsNone(saved[1]["grading"]["pass"])
        self.assertIs(saved[1]["grading"]["format_pass"], True)
        self.assertEqual(saved[1]["grading"]["error_detail"], "HTTP 429")
        self.assertIs(saved[2]["grading"]["content_pass"], True)
        self.assertIs(saved[2]["grading"]["pass"], False)

    def test_judge_retries_transient_error_and_records_both_attempts(self):
        row = {"prompt": "fixture", "expected": "yes", "rubric": ["correct"], "answer": "yes"}
        model = "qwen-flash-2025-07-28"
        response = {
            "id": "fixture-id", "model": model,
            "choices": [{"finish_reason": "stop",
                         "message": {"content": '{"content_pass": true, "reason": "fixture"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        limited = HTTPError("https://example.invalid", 429, "fixture", None, None)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bailiankey.txt").write_text("fixture-key", encoding="utf-8")
            with patch("graderesult.ROOT", root), patch("callmodel.sleep"):
                with patch("callmodel.urlopen", side_effect=[limited, BytesIO(json.dumps(response).encode())]) as call:
                    result = grade_with_llm(row, model)

        self.assertEqual(call.call_count, 2)
        self.assertIs(result["content_pass"], True)
        self.assertEqual([attempt["error"] for attempt in result["judge_attempts"]], ["http_429", None])
        self.assertIsNone(result["judge_attempts"][0]["cost"])

    def test_resume_keeps_completed_score_and_previous_attempts(self):
        rows = [
            {"id": name, "trial": 1, "split": "dev", "status": "success",
             "grader_type": "judge_rubric", "answer": "fixture"}
            for name in ("done", "pending")
        ]
        success = {"content_pass": True, "judge_attempts": [{"attempt": 1, "cost": 0.001}]}
        failure = JudgeFailure("http_429", [{"attempt": 1, "cost": None}])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "raw.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            with redirect_stdout(StringIO()), patch("graderesult.grade_with_llm", side_effect=[success, failure]):
                grade_results(path)
            with redirect_stdout(StringIO()), patch("graderesult.grade_with_llm", return_value=success) as judge:
                grade_results(path, resume=True)
            graded_path = path.with_name("graded_raw.jsonl")
            saved = [json.loads(line) for line in graded_path.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(judge.call_count, 1)
        self.assertEqual(judge.call_args.args[0]["id"], "pending")
        self.assertEqual(len(saved[0]["grading"]["judge_attempts"]), 1)
        self.assertEqual([a["cost"] for a in saved[1]["grading"]["judge_attempts"]], [None, 0.001])


class CalibrationSlice(unittest.TestCase):
    def test_exclusion_keeps_only_nonoverlapping_questions(self):
        rows = [{"id": id, "trial": trial, "grading": {"pass": passed}, "calibration_overlap": overlap}
                for id, passed, overlap in (("fresh", False, False), ("seen", True, True))
                for trial in (1, 2, 3)]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "graded.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            with redirect_stdout(StringIO()) as all_results:
                calculate(path)
            with redirect_stdout(StringIO()) as independent:
                calculate(path, exclude_calibration_overlap=True)
            self.assertIn("pass@1: 50.00%", all_results.getvalue())
            self.assertIn("pass@1: 0.00%", independent.getvalue())

            del rows[0]["calibration_overlap"]
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "缺少校准重叠标记"):
                calculate(path, exclude_calibration_overlap=True)


class BasicMetrics(unittest.TestCase):
    def test_validation_detects_an_entire_missing_question(self):
        questions = [
            {"id": question_id, "category": "support", "eval_type": "regression", "calibration_overlap": overlap}
            for question_id, overlap in (("fresh", False), ("overlap", True))
        ]
        manifest = {"dataset_version": "fixture", "files": {"dev": {"sha256": "digest", "count": 2}}}
        rows = [
            trial for question in questions
            for trial in scored_trials(question["id"], [True, False, True],
                                       **{key: value for key, value in question.items() if key != "id"},
                                       model="fixture", run_id="same", dataset_version="fixture",
                                       dataset_sha256="digest")
        ]
        validate(rows, questions, manifest)
        with self.assertRaisesRegex(ValueError, "缺失记录.*overlap"):
            validate(rows[:3], questions, manifest)
        with self.assertRaisesRegex(ValueError, "重复试次"):
            validate(rows + [rows[0]], questions, manifest)
        rows[0]["grading"]["pass"] = None
        with self.assertRaisesRegex(ValueError, "尚未有效评分"):
            validate(rows, questions, manifest)

    def test_failures_remain_in_denominators_and_unknown_cost_stays_unknown(self):
        rows = scored_trials("code-fixture", [False, False, True], category="code", test_cases=[{}] * 5)
        rows[0].update(status="success", latency=7, retry_count=1,
                       attempts=[{"status": "failed", "cost": None}, {"status": "success", "cost": 0.005}])
        rows[0]["grading"].update(format_pass=True, tests_passed=4, tests_total=5)
        rows[1].update(status="failed", latency=2, retry_count=0, attempts=[{"status": "failed", "cost": 0.003}])
        rows[2].update(status="success", latency=1, retry_count=0, attempts=[{"status": "success", "cost": 0.002}])
        rows[2]["grading"].update(format_pass=True, tests_passed=5, tests_total=5)

        metrics = summarize(rows)
        self.assertEqual(metrics["pass@1"], 1 / 3)
        self.assertEqual(metrics["tests_passed"], 9)
        self.assertEqual(metrics["tests_total"], 15)
        self.assertEqual(metrics["unit_test_pass_rate"], 0.6)
        self.assertEqual(metrics["format_pass_rate"], 2 / 3)
        self.assertEqual(metrics["format_rate_when_scored"], 1.0)
        self.assertEqual(metrics["first_failure_rate"], 2 / 3)
        self.assertEqual(metrics["final_failure_rate"], 1 / 3)
        self.assertEqual(metrics["final_api_failure_rate"], 1 / 3)
        self.assertEqual(metrics["p95"], 7)
        self.assertEqual(metrics["unknown_cost_requests"], 1)
        self.assertAlmostEqual(metrics["known_cost"], 0.01)
        self.assertIsNone(metrics["average_cost"])

        rows[0]["attempts"][0]["cost"] = 0.001
        self.assertAlmostEqual(summarize(rows)["average_cost"], 0.011 / 3)

    def test_nearest_rank_tail_percentiles(self):
        values = [10] * 5 + [1] * 95
        self.assertEqual(percentile(values, 0.95), 1)
        self.assertEqual(percentile(values, 0.99), 10)
        with self.assertRaisesRegex(ValueError, "没有延迟数据"):
            percentile([], 0.95)


class StatisticalInference(unittest.TestCase):
    def test_wilson_and_reproducible_question_bootstrap(self):
        lower, upper = wilson(64, 80)
        self.assertAlmostEqual(lower, 0.69954, places=5)
        self.assertAlmostEqual(upper, 0.87297, places=5)
        self.assertIsNone(wilson(0, 0))
        self.assertEqual(bootstrap([0.6] * 5, repeats=50), (0.6, 0.6))
        rows = scored_trials("majority", [True, False, True]) + scored_trials("not-majority", [False, True, False])
        metrics = uncertainty(rows)
        self.assertEqual(metrics["majority@3"], 0.5)
        self.assertEqual(metrics["majority_ci"], wilson(1, 2))
        self.assertEqual(metrics["pass^3_ci"], wilson(0, 2))
        self.assertEqual(metrics, uncertainty(list(reversed(rows))))

    def test_mcnemar_pairs_questions_and_selects_the_requested_method(self):
        rows_a = []
        rows_b = []
        for i, (a, b) in enumerate([(True, True)] * 44 + [(True, False)] * 16 +
                                   [(False, True)] * 4 + [(False, False)] * 16):
            rows_a.extend(scored_trials(str(i), [a, False, a]))
            rows_b.extend(scored_trials(str(i), [b, False, b]))

        result = compare_models(rows_a, list(reversed(rows_b)))
        self.assertEqual((result["questions"], result["n10"], result["n01"]), (80, 16, 4))
        self.assertEqual(result["method"], "exact")
        self.assertAlmostEqual(result["majority_difference"], 0.15)
        self.assertAlmostEqual(result["p_value"], 0.01181793212890625)
        self.assertEqual(mcnemar(0, 0), (1.0, "no_discordance"))
        self.assertEqual(mcnemar(13, 12), (1.0, "corrected_chi2"))
        with self.assertRaisesRegex(ValueError, "两个模型题目不一致"):
            compare_models(rows_a, rows_b[:-3])


class ModelSelection(unittest.TestCase):
    def test_unavailable_gate_evidence_stays_unknown(self):
        rows = []
        for question_id, category in (
            ("support-011", "support"), ("support-012", "support"),
            ("support-021", "support"), ("code", "code"), ("knowledge", "knowledge"),
        ):
            for row in scored_trials(question_id, [True] * 3, category=category, eval_type="regression",
                                     status="success", latency=5, retry_count=0,
                                     attempts=[{"status": "success", "cost": 0.02}], test_cases=[{}]):
                row["grading"].update(format_pass=True, tests_total=1, tests_passed=1)
                rows.append(row)
        gate = release_gate(rows)
        self.assertEqual(gate["verdict"], "PASS")
        self.assertEqual(gate["checks"]["critical_pass^3"]["status"], "PASS")
        self.assertEqual(gate["checks"]["p95"]["status"], "PASS")
        self.assertEqual(gate["checks"]["average_cost"]["status"], "PASS")

        rows[0]["latency_basis"] = "sum_of_recorded_request_latencies_excluding_manual_pause"
        rows[0]["attempts"] = [{"status": "success", "cost": None}]
        gate = release_gate(rows)
        self.assertEqual(gate["checks"]["p95"]["status"], "UNKNOWN")
        self.assertEqual(gate["checks"]["average_cost"]["status"], "UNKNOWN")
        for row in rows:
            row["latency"] = 6
        self.assertEqual(release_gate(rows)["verdict"], "FAIL")

    def test_pareto_excludes_dominated_and_unqualified_models(self):
        models = [
            {"model": name, "pass@1": quality, "p95": 4, "average_cost": cost, "verdict": verdict}
            for name, quality, cost, verdict in (
                ("A", 0.84, 0.004, "PASS"), ("B", 0.90, 0.012, "PASS"),
                ("C", 0.96, 0.018, "PASS"), ("D", 0.87, 0.016, "PASS"),
                ("E", 0.99, 0.001, "UNKNOWN"),
            )
        ]
        self.assertEqual([model["model"] for model in pareto_frontier(models)], ["A", "B", "C"])

    def test_regression_warning_uses_sample_standard_deviation(self):
        alert = regression_warning([0.82, 0.80, 0.84], 0.77)
        self.assertAlmostEqual(alert["mean"], 0.82)
        self.assertAlmostEqual(alert["std"], 0.02)
        self.assertAlmostEqual(alert["lower"], 0.78)
        self.assertTrue(alert["warning"])
        with self.assertRaisesRegex(ValueError, "至少需要三轮"):
            regression_warning([0.82, 0.80], 0.77)


class WeekFive(unittest.TestCase):
    def test_review_export(self):
        from week5_review import validate
        cards = [{"key": "agent/1/1", "fields": {"first": ["M", 3], "gate": ["G", ["未发现", "待定"]]}}]
        row = {"first": "1", "gate": "未发现", "note": "test"}
        doc = {"version": "test", "answers": {"agent/1/1": row}}
        self.assertEqual(len(validate(doc, cards, "test")), 1)
        row["gate"] = "待定"
        self.assertFalse(validate(doc, cards, "test"))
        row["first"] = "4"
        with self.assertRaises(ValueError):
            validate(doc, cards, "test")
        with self.assertRaises(ValueError):
            validate(doc, cards, "other")

    def test_checklist_drift(self):
        from week5_results import parse
        job = {"id": "test", "payload": {"messages": [{"content": '{"rubric":["a"]}'}]}}
        def read(items):
            msg = {"content": json.dumps({"rubric": items})}
            raw = {"id": "test", "choices": [{"message": msg, "finish_reason": "stop"}]}
            return parse(job, "criteria", {"status": 200, "raw": json.dumps(raw)})
        item = {"evidence": "test", "pass": False}
        self.assertTrue(read([item])["field_drift"])
        for items in [[], [item, item], [dict(item, **{"pass": "false"})], [dict(item, evidence="")]]:
            with self.assertRaises(ValueError):
                read(items)

    def test_batch_reserve(self):
        from week5_batch import reserve
        self.assertEqual(reserve({"messages": [], "max_tokens": 256}), 15*258 + 150*256)

    def test_order_reversal(self):
        from bias import debias
        self.assertEqual(debias("A", "B"), "A")
        self.assertEqual(debias("B", "A"), "B")
        for pair in [("A", "A"), ("B", "B"), ("tie", "B"), ("A", "tie")]:
            self.assertEqual(debias(*pair), "tie")

    def test_panel_prevalence(self):
        from panel_judge import agreement
        self.assertEqual(agreement([(True, True)] * 29 + [(True, False)])[2], 0)
        self.assertIsNone(agreement([(False, False)])[2])
        with self.assertRaises(ValueError):
            agreement([(False, None)])

    def test_overlap_units(self):
        from check_contamination import audit, matches
        data = {1: {"prompt": "Ａ   bcdefgh"}, 2: {"prompt": "a bcdefgh"}}
        self.assertEqual(audit(data, data)[:2], (1, [0, 1, 1, 0]))
        self.assertEqual(matches("abcdefghijklm", "ABCDEFGHIJKLM"), [True, 1, 1])
        self.assertEqual(matches("abc", "xyz"), [False, None, None])

    def test_stress_flip_vs_correctness(self):
        from stress_test import summarize
        result = summarize([("q", True, False, False), ("q", True, False, True)])
        self.assertEqual((result["questions"], result["flip"], result["loss"],
                          result["fixed"], result["broken"]), (1, 1, 2, 1, 1))


if __name__ == "__main__":
    unittest.main()
