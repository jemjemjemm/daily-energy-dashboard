"""Check GitHub-injected Naver credentials without printing their values."""
import json
import os
from pathlib import Path
import sys

import requests


def main():
    result = {"endpoint": "https://openapi.naver.com/v1/search/news.json",
              "credentials_present": all(os.getenv(k) for k in ("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"))}
    if result["credentials_present"]:
        try:
            response = requests.get(result["endpoint"], params={"query": "유가", "display": 1},
                                    headers={"X-Naver-Client-Id": os.environ["NAVER_CLIENT_ID"],
                                             "X-Naver-Client-Secret": os.environ["NAVER_CLIENT_SECRET"]}, timeout=20)
            result["http_status"] = response.status_code
            payload = response.json()
            result["ok"] = response.status_code == 200 and isinstance(payload.get("items"), list)
            if result["ok"]:
                result.update(total=payload.get("total"), returned=len(payload["items"]))
            else:
                result["error_code"] = payload.get("errorCode", "unknown")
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
    sys.exit(main())
