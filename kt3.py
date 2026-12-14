"""Run the seven KT3 scenarios and the archived Luna evaluation without a network."""
import sys
import unittest
from unittest.mock import patch

from judging import runner
from tests import test_archive, test_harness

SCENARIOS = {
    "Выбор второго шага, перестановка A/B и ревью": [
        "first_response_controls_second_request", "luna_full_batch_and_offline_review",
    ],
    "Арбитраж по результатам двух оценок": ["diagnostics_and_arbitration"],
    "Конфликт первичных критических флагов": ["primary_conflict_stops_before_arbitration"],
    "Повтор второго шага после HTTP 429": ["swapped_stage_retries_after_rate_limit"],
    "Лимит девяти попыток": ["rubric_stops_at_nine_attempts", "control_and_shared_repair_slot"],
    "Дедлайн и позднее возобновление": ["batch_deadline_covers_final_output", "expired_resume_does_not_send_requests"],
    "Отмена записи, потеря ответа и восстановление из S3": [
        "cancel_s3_checkpoint_and_resume", "retry_after_releases_slot_and_resume_uses_unknown_attempt",
        "output_limit_repair_survives_resume",
    ],
}


def main():
    suite = unittest.TestSuite()
    for number, (title, methods) in enumerate(SCENARIOS.items(), 1):
        print(f"{number}. {title}", flush=True)
        for method in methods:
            suite.addTest(test_harness.HarnessTest(f"test_{method}"))
    suite.addTest(test_archive.ArchiveTest("test_openai_luna_800"))
    # Only the control flow is exercised with mocked HTTP. Avoid downloading the
    # tokenizer on a fresh machine. The full unittest suite tests real token limits.
    with patch.object(runner, "measure_inputs", return_value={}):
        result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
