import json
import unittest

from judging.common import ROOT
from judging.review_audit import recount
from judging.rubric.report import manual_review


class ReviewAuditTest(unittest.TestCase):
    def test_archived_assessment(self):
        passed, lines = recount()
        self.assertFalse(passed)
        self.assertIn("173/217", lines[0])
        self.assertIn("142/142", lines[1])

    def test_automated_review_is_not_manual(self):
        review = json.loads((ROOT / "review-control-1.automated.json").read_bytes())
        queue = json.loads((ROOT / "runs/kt4/control-1/rubric/review_queue.json").read_bytes())
        queue.pop("queue_sha256")
        with self.assertRaisesRegex(ValueError, "экспертом"):
            manual_review(review, queue)
