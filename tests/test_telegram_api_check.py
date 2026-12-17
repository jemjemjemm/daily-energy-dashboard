import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests
from scripts.check_telegram_api import main


class TelegramApiCheckTests(unittest.TestCase):
    def run_check(self, responses, credentials=True):
        mocked=[]
        for status, data in responses:
            r=Mock(status_code=status);r.json.return_value=data;mocked.append(r)
        env={'TELEGRAM_BOT_TOKEN':'private-token' if credentials else '', 'TELEGRAM_CHAT_ID':'private-chat' if credentials else ''}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, env), \
             patch('scripts.check_telegram_api.requests.post', side_effect=mocked) as post, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            previous=os.getcwd()
            try:
                os.chdir(temp); code=main()
                saved=Path('.cache/telegram-api-check.json').read_text(encoding='utf-8')
            finally: os.chdir(previous)
        for value in ['private-token','private-chat','private-name']:
            self.assertNotIn(value,saved+output.getvalue())
        for call in post.call_args_list:
            self.assertNotIn('/sendMessage',call.args[0])
        return code,json.loads(saved),post.call_count

    def test_authentication_and_chat_access_without_delivery(self):
        code,r,n=self.run_check([(200,{'ok':True,'result':{'id':1,'is_bot':True,'first_name':'private-name'}}),
                                 (200,{'ok':True,'result':{'id':2,'type':'private','first_name':'private-name'}})])
        self.assertEqual(code,0);self.assertEqual(n,2)
        self.assertFalse(r['message_sent']);self.assertFalse(r['delivery_verified'])

    def test_invalid_token_stops_without_querying_chat(self):
        code,r,n=self.run_check([(401,{'ok':False,'error_code':401,'description':'private-token'})])
        self.assertEqual(code,1);self.assertEqual(n,1)

    def test_invalid_chat_is_not_success(self):
        code,r,n=self.run_check([(200,{'ok':True,'result':{'id':1,'is_bot':True}}),
                                 (400,{'ok':False,'error_code':400,'description':'private-chat'})])
        self.assertEqual(code,1);self.assertEqual(r['chat_access']['error_code'],400)

    def test_missing_credentials_never_make_network_calls(self):
        code,r,n=self.run_check([],credentials=False)
        self.assertEqual(code,1);self.assertEqual(n,0)

    def test_transport_error_does_not_log_token_url(self):
        from scripts.check_telegram_api import probe
        with patch('scripts.check_telegram_api.requests.post',side_effect=requests.ConnectionError('private-token private-chat')):
            result,_=probe('private-token','getMe',{})
        self.assertEqual(result,{'ok':False,'error_type':'ConnectionError'})
