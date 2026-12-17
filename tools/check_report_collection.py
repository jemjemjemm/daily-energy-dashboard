"""Probe dated production collectors without replacing published reviews."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'oil/scripts')]
import requests
from tools import collect_committee_news as committee
from collect_news import collect_all, NAVER_NEWS_API_URL, KEYWORDS, EVENT_KEYWORDS
from utils_time import get_period, now_kst


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', required=True)
    parser.add_argument('--slot', choices=['morning', 'evening'], required=True)
    parser.add_argument('--output', type=Path, default=ROOT / '.cache/collection-recheck')
    args = parser.parse_args()
    folder = args.output
    calls, lock = [], threading.Lock()
    original_get = requests.get

    def monitored_get(url, *positional, **kwargs):
        response = original_get(url, *positional, **kwargs)
        if str(url) == NAVER_NEWS_API_URL:
            params = kwargs.get('params', {})
            record = dict(query=params.get('query'), start=params.get('start'),
                          http_status=response.status_code)
            if response.status_code == 200:
                payload = response.json()
                record.update(returned=len(payload.get('items', [])), total=payload.get('total'))
            with lock:
                calls.append(record)
                save(folder / 'naver-requests.json', calls)
        return response

    def oil_probe():
        targets = [(args.date, args.slot)]
        if args.slot == 'morning':
            targets.append(((date.fromisoformat(args.date) - timedelta(days=1)).isoformat(), 'night'))
        periods = [get_period(day, slot) for day, slot in targets]
        items, warnings, counts = collect_all(start=min(p[0] for p in periods), end=max(p[1] for p in periods))
        for day, slot in targets:
            start, end = get_period(day, slot)
            save(folder / f'oil-{day}-{slot}-raw.json', dict(base_date=day, slot=slot,
                 period_start=start.isoformat(), period_end=end.isoformat(), collected_at=now_kst().isoformat(),
                 keywords=KEYWORDS + EVENT_KEYWORDS, items=items, collection_warnings=warnings, portal_counts=counts))
        return dict(portal_counts=counts, raw_count=len(items), warnings=len(warnings),
                    naver_warnings=sum(w.get('portal') == 'naver' for w in warnings))

    def committee_probe():
        output = folder / f'{args.date}-{args.slot}.review.json'
        error = None
        try:
            committee.collect(args.date, args.slot, output, search_only=True)
        except Exception as exc:
            error = type(exc).__name__ + ': ' + str(exc)
        path = output if output.exists() else output.with_suffix('.collection.json')
        data = json.loads(path.read_text(encoding='utf-8'))
        logs = data.get('search_log', [])
        return dict(naver_queries=sum(r['portal'] == 'naver' for r in logs),
                    naver_successes=sum(r['portal'] == 'naver' and r['status'] == 'ok' for r in logs),
                    naver_raw_count=sum(r['count'] for r in logs if r['portal'] == 'naver'),
                    confirmed=len(data.get('confirmed_candidates', [])), articles=len(data.get('articles', [])),
                    source_review_performed=not data.get('collection_only', False),
                    editorial_error=error)

    with patch.object(requests, 'get', monitored_get), ThreadPoolExecutor(max_workers=2) as pool:
        oil = pool.submit(oil_probe)
        assembly = pool.submit(committee_probe)
        result = dict(date=args.date, slot=args.slot, oil=oil.result(), committee=assembly.result())
    result['naver_http_status_counts'] = dict(Counter(str(c['http_status']) for c in calls))
    result['ok'] = bool(calls) and all(c['http_status'] == 200 for c in calls) and (
        result['oil']['portal_counts']['naver'] > 0 and result['oil']['naver_warnings'] == 0 and
        result['committee']['naver_raw_count'] > 0 and
        result['committee']['naver_successes'] == result['committee']['naver_queries'])
    save(folder / 'result.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
