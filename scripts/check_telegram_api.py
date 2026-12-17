"""Read-only Telegram connectivity check; never log identifiers or token URLs."""
import json
import os
from pathlib import Path
import sys

import requests


def probe(token, method, payload):
    try:
        response = requests.post(f'https://api.telegram.org/bot{token}/{method}', json=payload, timeout=20)
        data = response.json()
        summary = dict(http_status=response.status_code,
                       ok=response.status_code == 200 and data.get('ok') is True)
        if not summary['ok']:
            summary['error_code'] = data.get('error_code')
        return summary, data.get('result', {})
    except (requests.RequestException, ValueError) as exc:
        # Exception text and response bodies may contain the token or chat ID.
        return dict(ok=False, error_type=type(exc).__name__), {}


def main():
    token, chat_id = os.getenv('TELEGRAM_BOT_TOKEN'), os.getenv('TELEGRAM_CHAT_ID')
    result = dict(token_present=bool(token), chat_id_present=bool(chat_id),
                  message_sent=False, delivery_verified=False, ok=False)
    if token and chat_id:
        result['bot_authentication'], bot = probe(token, 'getMe', {})
        if result['bot_authentication']['ok'] and bot.get('is_bot') is True:
            result['chat_access'], chat = probe(token, 'getChat', {'chat_id': chat_id})
            result['ok'] = result['chat_access']['ok'] and bool(chat.get('id'))
            if result['ok']:
                result['chat_type'] = chat.get('type')
                if chat.get('type') in ('group', 'supergroup', 'channel'):
                    result['bot_membership'], member = probe(token, 'getChatMember', {'chat_id': chat_id, 'user_id': bot['id']})
                    status = member.get('status')
                    result['membership_status'] = status
                    result['ok'] = result['bot_membership']['ok'] and status in ('creator', 'administrator', 'member', 'restricted')
                    if status == 'restricted':
                        result['text_send_permission'] = member.get('can_send_messages') is True
                        result['ok'] = result['ok'] and result['text_send_permission']
                    if chat.get('type') == 'channel':
                        result['text_send_permission'] = status == 'creator' or member.get('can_post_messages') is True
                        result['ok'] = result['ok'] and result['text_send_permission']
    path = Path('.cache/telegram-api-check.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
