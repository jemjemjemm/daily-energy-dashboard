"""Check GitHub-injected Naver credentials without printing their values."""
import json
import os
from pathlib import Path
import sys
from datetime import datetime, timedelta

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'oil/scripts'))
from collect_news import NAVER_NEWS_API_URL, naver_api_headers, collect_naver_api
from utils_time import KST


def main(*, collect=False):
    result = {"endpoint": NAVER_NEWS_API_URL,
              "credentials_present": all(os.getenv(k) for k in ("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"))}
    if result["credentials_present"]:
        try:
            response = requests.get(result["endpoint"], params={"query": "유가", "display": 3, "start": 1, "sort": "date", "format": "json"},
                                    headers=naver_api_headers(), timeout=20)
            result["http_status"] = response.status_code
            payload = response.json()
            rows = payload.get('items')
            result["ok"] = response.status_code == 200 and isinstance(rows, list) and bool(rows) and all(
                row.get('title') and (row.get('originallink') or row.get('link')) and row.get('pubDate') for row in rows)
            if result["ok"]:
                result.update(total=payload.get("total"), returned=len(payload["items"]))
            else:
                result["error_code"] = payload.get("errorCode") or payload.get('error', {}).get('errorCode', 'invalid_news_response')
            if result['ok'] and collect:
                items = collect_naver_api('유가', datetime.now(KST) - timedelta(hours=1), datetime.now(KST))
                result['collector_count'] = len(items)
                result['collector_valid_news_count'] = sum(bool(i.get('title') and i.get('url') and i.get('published_at')) for i in items)
                result['ok'] = bool(items) and result['collector_valid_news_count'] == len(items)
        except (requests.RequestException, ValueError) as exc:
            result.update(ok=False, error_type=type(exc).__name__)
    else:
        result["ok"] = False
    path = Path(".cache/naver-api-check.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect', action='store_true', help='Also verify the production news collector')
    sys.exit(main(collect=parser.parse_args().collect))
