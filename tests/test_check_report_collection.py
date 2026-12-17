import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import check_report_collection as probe


class CollectionProbeTests(unittest.TestCase):
    def run_probe(self, status):
        response = Mock(status_code=status)
        response.json.return_value = {'items': [{'title': 'news'}], 'total': 1}

        def oil(**kwargs):
            probe.requests.get(probe.NAVER_NEWS_API_URL, params={'query': '유가담합', 'start': 1})
            return [{'title': 'oil', 'url': 'https://example.com'}], [], {'naver': 1, 'daum': 0, 'google': 0}

        def assembly(day, slot, output, *, search_only=False):
            self.assertTrue(search_only)
            probe.requests.get(probe.NAVER_NEWS_API_URL, params={'query': '산중위', 'start': 1})
            probe.save(output, {'search_log': [{'portal': 'naver', 'status': 'ok', 'count': 1}], 'articles': []})

        with tempfile.TemporaryDirectory() as temp, \
             patch.object(sys, 'argv', ['probe', '--date', '2026-12-14', '--slot', 'morning', '--output', temp]), \
             patch.object(probe.requests, 'get', return_value=response), \
             patch.object(probe, 'collect_all', side_effect=oil), \
             patch.object(probe.committee, 'collect', side_effect=assembly), \
             contextlib.redirect_stdout(io.StringIO()):
            code = probe.main()
            result = json.loads((Path(temp) / 'result.json').read_text(encoding='utf-8'))
            self.assertTrue((Path(temp) / 'oil-2026-12-13-night-raw.json').exists())
            calls = json.loads((Path(temp) / 'naver-requests.json').read_text(encoding='utf-8'))
            self.assertEqual(len(calls), 2)
            self.assertEqual(set(calls[0]), {'query', 'start', 'http_status'} | ({'returned', 'total'} if status == 200 else set()))
            return code, result

    def test_real_collector_probe_requires_successful_responses_for_both_collectors(self):
        code, result = self.run_probe(200)
        self.assertEqual(code, 0)
        self.assertTrue(result['ok'])
        self.assertEqual(result['naver_http_status_counts'], {'200': 2})

    def test_failed_http_cannot_be_reported_as_success(self):
        code, result = self.run_probe(401)
        self.assertEqual(code, 1)
        self.assertFalse(result['ok'])

    def test_search_only_preserves_raw_results_without_claiming_editorial_review(self):
        collector = probe.committee
        with tempfile.TemporaryDirectory() as temp, \
             patch.dict('os.environ', {'NAVER_CLIENT_ID': '', 'NAVER_CLIENT_SECRET': ''}), \
             patch.object(collector, 'TOPICS', {'industry': ['test']}), \
             patch.object(collector, 'collect_naver_public', return_value=[{'url': 'https://example.com', 'title': 'candidate'}]), \
             patch.object(collector, 'collect_daum_public', return_value=[]), \
             patch.object(collector, 'collect_google_rss', return_value=[]), \
             patch.object(collector, 'parse_article_html', side_effect=AssertionError('Unexpected source review')):
            target = Path(temp) / 'probe.review.json'
            collector.collect('2026-12-14', 'morning', target, search_only=True)
            self.assertFalse(target.exists())
            data = json.loads(target.with_suffix('.collection.json').read_text(encoding='utf-8'))
            self.assertTrue(data['collection_only'])
            self.assertEqual(data['search_log'][0]['count'], 1)
            self.assertEqual(data['articles'], [])
