"""Tests for the form an operator's answer takes.

  python3 -m unittest core/test_answers.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import answers  # noqa: E402

OPEN = {"3", "5"}


class Grammar(unittest.TestCase):
    def test_each_form_names_its_number_verb_and_text(self):
        cases = {
            "go 3": [("3", "go", "")], "no 3": [("3", "no", "")], "Go 3.": [("3", "go", "")],
            "go #3!": [("3", "go", "")],
            "3: text, with a comma": [("3", "answer", "text, with a comma")],
            "drop #3: reason": [("3", "drop", "reason")],
            "discuss #3: say it again": [("3", "discuss", "say it again")],
            "go 3, 5": [("3", "go", ""), ("5", "go", "")],
            "go 3 and 5": [("3", "go", ""), ("5", "go", "")],
            "go 3, and 5: not yet": [("3", "go", ""), ("5", "answer", "not yet")],
            "go 3; no 5": [("3", "go", ""), ("5", "no", "")],
            "3: a, 5: b": [("3", "answer", "a"), ("5", "answer", "b")],
        }
        for text, want in cases.items():
            self.assertEqual([a[:3] for a in answers.answered(text, OPEN)], want, text)

    def test_prose_that_holds_a_verb_and_a_number_answers_nothing(self):
        for text in ("don't go 3 yet", "no go 3", "not ready to go 3", "go 3?", "ok go 3",
                     "thanks, 3: yes", "we could go 3 ways here", "", "go", "3"):
            self.assertEqual(answers.answered(text, OPEN), [], text)

    def test_prose_naming_a_number_after_go_no_or_drop_is_found_with_its_verb(self):
        cases = {
            "ah yes sorry, go 3": [("3", "go")],
            "don't go 3 yet": [("3", "go")],
            "No #5 for now, and drop 3 I think": [("5", "no"), ("3", "drop")],
            "ok go 3 and then go 3 again": [("3", "go")],
            "go 3": [], "3: go ahead": [], "discuss 3 with me, ok": [],
            "ok go 3\ngo 3": [],            # answered properly on another line
            "ok go 9": [],                  # not one of the numbers asked about
            "going 3 ways, nogo 3, go 3rd": [], "": [],
        }
        for text, want in cases.items():
            self.assertEqual(answers.in_prose(text, OPEN), want, text)
        self.assertEqual(answers.in_prose("ok go 9"), [("9", "go")])

    def test_an_answer_on_its_own_line_among_prose_counts_and_carries_its_line(self):
        found = answers.answered("Looked at both.\n  go 3  \nand maybe go 5 later", OPEN)
        self.assertEqual(found, [("3", "go", "", "go 3")])

    def test_only_the_numbers_asked_about_and_each_once(self):
        self.assertEqual([a[0] for a in answers.answered("go 3, 9\nno 3\n5: x", OPEN)], ["3", "5"])
        self.assertEqual([a[0] for a in answers.answered("go 3, 9")], ["3", "9"])


if __name__ == "__main__":
    unittest.main()
