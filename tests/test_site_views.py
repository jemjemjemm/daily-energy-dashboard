import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from scripts.generate_html_report import render
from tools.assemble_site import split_report, publish_assembly_index


class SiteViewsTest(unittest.TestCase):
    def test_reviewed_weekend_news_is_indexed_without_fabricating_daily(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'assembly/reports').mkdir(parents=True)
            (root / 'issues').mkdir()
            (root / 'report-index.json').write_text(json.dumps(dict(count=0, availableDates=[], reports=[])), encoding='utf-8')
            (root / 'issues/2026-12-19-morning.json').write_text(json.dumps(dict(date='2026-12-19', status='published')), encoding='utf-8')
            with patch('tools.assemble_site.render_committee_news', return_value='<div>reviewed news</div>'):
                publish_assembly_index(root, root / 'issues')
            index = json.loads((root / 'assembly/report-index.json').read_text(encoding='utf-8'))
            self.assertEqual(index['availableDates'], ['2026-12-19'])
            self.assertEqual(index['count'], 1)
            page = (root / 'assembly/reports/2026-12-19.html').read_text(encoding='utf-8')
            self.assertIn('일정 원문 미확보', page)
            self.assertIn('reviewed news', page)
            self.assertFalse((root / 'reports/2026-12-19.html').exists())

    def test_future_generated_reports_publish_both_views(self):
        data = {'schedules': [{'time': '09:00', 'title': '일정 보존 확인'}]}
        daily, assembly = split_report(render(data, '2026-09-18'))
        self.assertNotIn('일정 보존 확인', daily)
        self.assertIn('일정 보존 확인', assembly)
        self.assertIn('../../schedules/2026-09-18.html', assembly)
        self.assertIn('section-num">5</span><span class="section-title">News Trend - Morning', daily)
        self.assertIn('section-num">6</span><span class="section-title">News Trend - Evening', daily)
        self.assertIn('section-num">1</span><span class="section-title">금일 주요 일정', assembly)
        self.assertIn('data-slot="morning"', assembly)
        self.assertIn('data-slot="evening"', assembly)
        self.assertEqual(assembly.count('class="committee-news"'), 6)
        self.assertNotIn('committee-slot', daily)

    def test_missing_schedule_fails_build_instead_of_losing_data(self):
        with self.assertRaises(ValueError):
            split_report('<html><body>unexpected format</body></html>')
