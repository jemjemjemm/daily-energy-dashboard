import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from collect_news import collect_naver_api, NAVER_NEWS_API_URL


class NaverApiHubTests(unittest.TestCase):
    def test_hub_headers_json_pagination_and_news_conversion(self):
        row = {'title': '<b>유가</b> 동향', 'originallink': 'https://example.com/news',
               'link': 'https://n.news.naver.com/article/1/2', 'description': '원유 가격 동향',
               'pubDate': 'Thu, 17 Dec 2026 08:00:00 +0900'}
        first, second = Mock(), Mock()
        first.json.return_value = {'items': [row] * 100}
        second.json.return_value = {'items': [row]}
        with patch.dict(os.environ, {'NAVER_CLIENT_ID': 'hub-id', 'NAVER_CLIENT_SECRET': 'hub-secret'}), \
             patch('collect_news.requests.get', side_effect=[first, second]) as get:
            results = collect_naver_api('유가')
        self.assertEqual(len(results), 101)
        self.assertEqual(results[0]['url'], row['originallink'])
        self.assertTrue(results[0]['published_at'])
        self.assertEqual(results[0]['portal'], 'naver')
        self.assertEqual([c.kwargs['params']['start'] for c in get.call_args_list], [1, 101])
        for call in get.call_args_list:
            self.assertEqual(call.args[0], 'https://naverapihub.apigw.ntruss.com/search/v1/news')
            self.assertEqual(call.kwargs['params']['format'], 'json')
            self.assertEqual(call.kwargs['headers']['X-NCP-APIGW-API-KEY-ID'], 'hub-id')
            self.assertEqual(call.kwargs['headers']['X-NCP-APIGW-API-KEY'], 'hub-secret')
            self.assertNotIn('X-Naver-Client-Id', call.kwargs['headers'])
