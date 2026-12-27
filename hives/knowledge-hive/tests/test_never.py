"""Tests for the email pattern in check_knowledge.py's NEVER, which refuses a file that
holds an address.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/knowledge-hive/tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_knowledge  # noqa: E402

EMAIL = dict(check_knowledge.NEVER)["an email address"]


class Email(unittest.TestCase):
    def test_an_address_is_found_whatever_is_around_it(self):
        for text in ("a@example.com", "<jo.b+x@mail.example.org>", "x" * 100 + "@example.com", "jos\u00e9-@example.com",
                     "\u00e9a@example.com", "-a_b@example.com."):
            with self.subTest(text=text):
                self.assertTrue(EMAIL.search(text))

    def test_what_only_looks_like_one_isnt(self):
        for text in ("@example.com", "a@b", "a @example.com", "git@example.com:org/repo", "actions/checkout@v4"):
            with self.subTest(text=text):
                self.assertFalse(EMAIL.search(text))


if __name__ == "__main__":
    unittest.main()
