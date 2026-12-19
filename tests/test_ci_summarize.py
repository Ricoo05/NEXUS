from __future__ import annotations

import unittest

from scripts.ci_summarize import summarize

SAMPLE = """test_a (tests.x.A.test_a) ... ok
test_b (tests.x.A.test_b) ... FAIL
test_c (tests.x.A.test_c) ... ERROR

======================================================================
FAIL: test_b (tests.x.A.test_b)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "x.py", line 3, in test_b
AssertionError: False is not true : 100% sure

======================================================================
ERROR: test_c (tests.x.A.test_c)
----------------------------------------------------------------------
Traceback (most recent call last):
PermissionError: [WinError 5] Access is denied

----------------------------------------------------------------------
Ran 3 tests in 0.5s

FAILED (failures=1, errors=1)
"""


class SummarizeTests(unittest.TestCase):
    def test_one_annotation_per_failure_with_the_assertion_and_a_summary(self) -> None:
        lines = summarize(SAMPLE)
        errors = [l for l in lines if l.startswith("::error")]
        self.assertEqual(len(errors), 2)
        self.assertIn("test_b", errors[0])
        self.assertIn("AssertionError: False is not true : 100%25 sure", errors[0])
        self.assertNotIn("\n", errors[0])
        self.assertIn("WinError 5", errors[1])
        self.assertNotIn("Ran 3 tests", errors[1])  # the footer is not part of the last failure
        self.assertIn("Ran 3 tests in 0.5s | FAILED (failures=1, errors=1)", lines[-1])

    def test_clean_run_has_only_the_summary(self) -> None:
        lines = summarize("test_a ... ok\n\n----------------------------------------------------------------------\nRan 1 test in 0.1s\n\nOK\n")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("::notice"))

    def test_caps_annotations_and_length(self) -> None:
        many = "".join(f"======\nFAIL: t{i} (m.C.t{i})\n------\n" + "x" * 5000 + "\n" for i in range(15))
        lines = summarize(many)
        self.assertEqual(sum(1 for l in lines if l.startswith("::error")), 10)
        self.assertTrue(all(len(l) < 1900 for l in lines if l.startswith("::error")))
        self.assertTrue(any("5 more failures" in l for l in lines))


if __name__ == "__main__":
    unittest.main()
