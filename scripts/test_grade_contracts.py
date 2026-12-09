import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from analyze import calculate
from graderesult import grade_code, grade_format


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


if __name__ == "__main__":
    unittest.main()
