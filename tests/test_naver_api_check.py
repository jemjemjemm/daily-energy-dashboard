import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts.check_naver_api import main


class NaverApiCheckTests(unittest.TestCase):
    def check_response(self, status, payload):
        response = Mock(status_code=status)
        response.json.return_value = payload
        with tempfile.TemporaryDirectory() as temp, \
             patch.dict(os.environ, {'NAVER_CLIENT_ID': 'private-id', 'NAVER_CLIENT_SECRET': 'private-secret'}), \
             patch('scripts.check_naver_api.requests.get', return_value=response), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            previous = os.getcwd()
            try:
                os.chdir(temp)
                code = main()
                saved = Path('.cache/naver-api-check.json').read_text(encoding='utf-8')
            finally:
                os.chdir(previous)
        self.assertNotIn('private-id', saved + output.getvalue())
        self.assertNotIn('private-secret', saved + output.getvalue())
        return code, json.loads(saved)

    def test_success_requires_search_items(self):
        code, result = self.check_response(200, {'items': [{'title': 'news', 'originallink': 'https://example.com/news', 'pubDate': 'Thu, 17 Dec 2026 08:00:00 +0900'}], 'total': 12})
        self.assertEqual(code, 0)
        self.assertEqual(result['returned'], 1)
        self.assertTrue(result['ok'])

    def test_authentication_failure_keeps_status_and_error_code(self):
        code, result = self.check_response(401, {'errorCode': '024', 'errorMessage': 'Authentication failed'})
        self.assertEqual(code, 1)
        self.assertEqual(result['http_status'], 401)
        self.assertEqual(result['error_code'], '024')
        self.assertFalse(result['ok'])

    def test_api_gateway_error_is_recorded_without_response_body(self):
        code, result = self.check_response(401, {'error': {'errorCode': '200', 'details': 'private-secret'}})
        self.assertEqual(code, 1)
        self.assertEqual(result['error_code'], '200')

    def test_empty_or_malformed_success_is_not_accepted(self):
        for items in [[], [{'title': 'news'}]]:
            with self.subTest(items=items):
                code, result = self.check_response(200, {'items': items})
                self.assertEqual(code, 1)
                self.assertFalse(result['ok'])
