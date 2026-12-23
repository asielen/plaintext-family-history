"""The browser driver the site's tests share (tests/_cdp.py)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cdp import Cdp  # noqa: E402


class WaitForTests(unittest.TestCase):
    def wait(self, *answers):
        """What `wait_for` gives when the page answers these in turn (a dict is a refusal)."""
        left = iter(answers)

        class Page(Cdp):
            def __init__(self):
                pass

            def value(self, expression):
                got = next(left)
                if isinstance(got, dict):
                    raise RuntimeError(got)
                return got
        return Page().wait_for('the next page is here', 5)

    def test_a_question_that_meets_a_page_change_is_asked_again(self):
        # It failed a pull request that had nothing to do with it.
        self.assertEqual(self.wait(False, {'code': -32000, 'message': 'Inspected target navigated or closed'}, 7), 7)

    def test_a_mistake_in_the_pages_own_code_fails_at_once(self):
        with self.assertRaises(RuntimeError):
            self.wait({'exceptionId': 1, 'text': 'Uncaught'}, 7)


if __name__ == '__main__':
    unittest.main()
