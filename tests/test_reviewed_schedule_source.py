import copy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.validate_schedule_source import validate_payload
from scripts.validate_report_sources import check
from scripts.generate_html_report import render_schedules
from scripts.generate_schedule_detail_html import render_html

ROOT = Path(__file__).resolve().parents[1]


class ReviewedHolidayScheduleTests(unittest.TestCase):
    def source(self):
        return json.loads((ROOT / 'data/schedules/2026-12-25.json').read_text(encoding='utf-8'))

    def test_reviewed_source_requires_original_time_hash_and_nonbusiness_date(self):
        source = self.source()
        self.assertEqual(validate_payload(source, '2026-12-25'), [])
        for key, value in [('url', 'https://example.com/news'), ('published_at', '2026-12-24T05:00:00+09:00')]:
            bad = copy.deepcopy(source)
            bad[key] = value
            self.assertTrue(validate_payload(bad, '2026-12-25'))
        source['source_review']['source_body_sha256'] = ''
        self.assertTrue(validate_payload(source, '2026-12-25'))
        source = self.source()
        source['date'] = '2026-12-24'
        source['published_at'] = '2026-12-24T05:00:00+09:00'
        self.assertTrue(validate_payload(source, '2026-12-24'))

    def test_empty_industry_section_requires_matching_saved_review(self):
        report = json.loads((ROOT / 'data/reports/2026-12-25.report.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'reports').mkdir()
            (root / 'schedules').mkdir()
            path = root / 'reports/2026-12-25.report.json'
            path.write_text(json.dumps(report), encoding='utf-8')
            self.assertTrue(check(path))
            source_path = root / 'schedules/2026-12-25.json'
            source_path.write_text(json.dumps(self.source()), encoding='utf-8')
            self.assertEqual(check(path), [])
            report['automation']['validation']['schedule_scope_note'] = 'unproven'
            path.write_text(json.dumps(report), encoding='utf-8')
            self.assertTrue(check(path))

    def test_rendering_discloses_scope_and_preserves_actual_schedule_facts(self):
        source = self.source()
        report = {'schedules': [], 'automation': {'validation': {
            'today_schedule_status': 'reviewed_scope_no_industry_schedule',
            'schedule_scope_note': source['source_review']['limitation'],
        }}}
        self.assertIn('확인한 공개 일정 중 산업 일정 미수록', render_schedules(report))
        html = render_html(source, '2026-12-25')
        self.assertIn(source['url'], html)
        self.assertIn('평택역', html)
        self.assertNotIn('주요 일정 없음', html)


if __name__ == '__main__':
    unittest.main()
