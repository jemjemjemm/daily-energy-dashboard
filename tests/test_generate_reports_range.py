import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.generate_reports_range import (
    cached_incomplete_schedule_file,
    closed_news_slots,
    fetch_schedule,
    normalize_date_text,
    valid_schedule_file,
    write_result_file,
)


class SchedulePublicationValidationTests(unittest.TestCase):
    def test_backfill_keeps_evening_pending_until_1700_kst(self):
        from datetime import datetime, timedelta, timezone
        kst = timezone(timedelta(hours=9))
        with patch('scripts.generate_reports_range.datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 29, 11, 0, tzinfo=kst)
            self.assertEqual(closed_news_slots('2026-12-29', 'both'), ['morning'])
            self.assertEqual(closed_news_slots('2026-12-29', 'evening'), [])
            self.assertEqual(closed_news_slots('2026-12-28', 'both'), ['morning', 'evening'])
            clock.now.return_value = datetime(2026, 12, 29, 17, 0, tzinfo=kst)
            self.assertEqual(closed_news_slots('2026-12-29', 'both'), ['morning', 'evening'])

    def test_monday_after_chuseok_is_a_report_workday(self):
        from datetime import date
        from scripts.generate_reports_range import KOREAN_HOLIDAYS_2026, previous_report_workday
        from scripts.validate_report_html import is_holiday

        # KASI 2026 calendar: Chuseok holidays Sep 24-26, followed by Sunday.
        self.assertIn("2026-09-26", KOREAN_HOLIDAYS_2026)
        self.assertNotIn("2026-09-28", KOREAN_HOLIDAYS_2026)
        self.assertFalse(is_holiday("2026-09-28"))
        self.assertEqual(previous_report_workday(date(2026, 9, 29), True, True), date(2026, 9, 28))

    def test_normalizes_form_encoded_date_separator(self):
        self.assertEqual(normalize_date_text("2026+07-13", "--start"), "2026-07-13")
        self.assertEqual(normalize_date_text(" 2026.07.15 ", "--end"), "2026-07-15")

    def write_payload(self, directory: str, payload: dict) -> str:
        path = Path(directory) / "schedule.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_rejects_success_placeholder_without_source_or_body(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_payload(directory, {
                "success": True,
                "date": "2026-07-10",
                "article_url": "",
                "raw_text": "",
                "items": [],
            })
            self.assertFalse(valid_schedule_file(path, "2026-07-10"))

    def test_accepts_source_backed_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_payload(directory, {
                "success": True,
                "date": "2026-07-10",
                "article_url": "https://www.safetimes.co.kr/news/articleView.html?idxno=244094",
                "raw_text": "■ 분야별\n[정치]\n[산업]\n▲ IEA, 월간 석유리포트\n" + ("10:00 산업부 회의\n" * 30),
            })
            self.assertTrue(valid_schedule_file(path, "2026-07-10"))

    def test_rejects_partial_source_backed_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_payload(directory, {
                "success": True,
                "date": "2026-07-10",
                "article_url": "https://www.safetimes.co.kr/news/articleView.html?idxno=244094",
                "raw_text": "photo lead only",
            })
            self.assertFalse(valid_schedule_file(path, "2026-07-10"))

    def test_cached_incomplete_source_is_not_fetched_again(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2026-07-15.json"
            path.write_text(json.dumps({
                "success": True,
                "date": "2026-07-15",
                "article_url": "https://www.safetimes.co.kr/news/articleView.html?idxno=244257",
                "raw_text": "기사 원문은 있으나 분야별 일정 섹션이 없는 본문" * 30,
            }, ensure_ascii=False), encoding="utf-8")
            args = SimpleNamespace(schedule_dir=directory, max_pages="80")

            self.assertTrue(cached_incomplete_schedule_file(str(path), "2026-07-15"))
            with patch("scripts.generate_reports_range.run") as run_mock:
                self.assertFalse(fetch_schedule(args, "2026-07-15", str(path)))
            run_mock.assert_not_called()

    def test_failed_fetch_keeps_existing_file_and_returns_false(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2026-07-15.json"
            original = '{"success": false, "marker": "keep-me"}'
            path.write_text(original, encoding="utf-8")
            args = SimpleNamespace(schedule_dir=directory, max_pages="1")

            with patch("scripts.generate_reports_range.run", return_value=False):
                self.assertFalse(fetch_schedule(args, "2026-07-15", str(path)))

            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_result_file_records_only_generated_dates_for_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "backfill-results.json"
            write_result_file(
                str(path),
                "2026-05-01",
                "2026-05-07",
                ["2026-05-06"],
                [
                    {"date": "2026-05-01", "reason": "holiday"},
                    {"date": "2026-05-04", "reason": "schedule_source_unavailable"},
                ],
            )

            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["generated_dates"], ["2026-05-06"])
            self.assertEqual(payload["skipped_dates"][1]["reason"], "schedule_source_unavailable")


if __name__ == "__main__":
    unittest.main()
