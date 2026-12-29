#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate that generated reports keep today schedules and previous-day issues separated."""
from __future__ import annotations
import argparse, json, sys
from datetime import date, timedelta
from pathlib import Path
try:
    from scripts.reviewed_schedule_source import is_reviewed_wire
except ImportError:
    from reviewed_schedule_source import is_reviewed_wire

try:
    from scripts.kr_holidays import KOREAN_HOLIDAYS_2026 as HOLIDAYS_2026
except ImportError:
    from kr_holidays import KOREAN_HOLIDAYS_2026 as HOLIDAYS_2026  # type: ignore

def is_workday(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS_2026

def prev_workday(d: date) -> date:
    cur = d - timedelta(days=1)
    for _ in range(14):
        if is_workday(cur):
            return cur
        cur -= timedelta(days=1)
    return d - timedelta(days=1)

def check(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding='utf-8'))
    rep = data.get('report', {})
    target = rep.get('report_date') or path.name.split('.')[0]
    try:
        target_d = date.fromisoformat(target)
    except Exception:
        return [f'{path}: report_date 파싱 실패: {target!r}']
    auto = data.get('automation', {}).get('safetimes', {})
    today_src = auto.get('today_source_file_date')
    prev_src = auto.get('previous_source_file_date')
    expected_prev = prev_workday(target_d).isoformat()
    errors = []
    if not today_src:
        errors.append(f'{path}: today_source_file_date 누락')
    elif today_src != target:
        errors.append(f'{path}: today_source_file_date={today_src}, expected={target}')

    if not prev_src:
        errors.append(f'{path}: previous_source_file_date 누락')
    elif prev_src != expected_prev:
        errors.append(f'{path}: previous_source_file_date={prev_src}, expected={expected_prev}')

    if today_src and prev_src and prev_src == today_src:
        errors.append(f'{path}: today_source_file_date와 previous_source_file_date가 동일함: {today_src}')

    validation = data.get('automation', {}).get('validation', {})
    if isinstance(validation, dict):
        if validation.get('today_schedule_parse_failed') or validation.get('today_schedule_status') == 'parse_failed':
            errors.append(f'{path}: 금일 주요 일정 원문/파싱 실패 상태')
    today_candidate_count = auto.get('today_source_schedule_candidate_count')
    if today_candidate_count in (None, ''):
        errors.append(f'{path}: today_source_schedule_candidate_count 누락')
    schedules = data.get('schedules', []) if isinstance(data.get('schedules'), list) else []
    schedule_blob = ' '.join(
        str(item.get('title', '')) + ' ' + str(item.get('relevance', ''))
        for item in schedules
        if isinstance(item, dict)
    )
    has_placeholder_schedule = any(
        phrase in schedule_blob
        for phrase in ['수집 지연', '데이터 확인 필요', '원문 데이터 없음', '가격 중심']
    )
    try:
        candidate_count_int = int(today_candidate_count or 0)
    except Exception:
        candidate_count_int = 0
    reviewed_empty = False
    if validation.get('today_schedule_status') == 'reviewed_scope_no_industry_schedule':
        try:
            source = json.loads((path.parent.parent / 'schedules' / f'{target}.json').read_text(encoding='utf-8'))
            reviewed_empty = (is_reviewed_wire(source) and not source.get('items')
                              and auto.get('today_source_url') == source.get('url')
                              and validation.get('schedule_scope_note') == source['source_review']['limitation'])
        except (OSError, ValueError, KeyError):
            pass
        if not reviewed_empty:
            errors.append(f'{path}: verified holiday schedule scope evidence missing')
    if candidate_count_int > 0 and (has_placeholder_schedule or (not schedules and not reviewed_empty)):
        errors.append(f'{path}: 금일 일정 후보가 있으나 report schedules가 비어 있거나 fallback 상태')

    # 정상 수집에서는 대표 기사를 요구한다. 다만 모든 외부 뉴스 수집기가
    # 일시적으로 실패한 경우에는 명시적인 no_articles 상태로 발간을 허용한다.
    news = data.get('news_trend', {}) if isinstance(data.get('news_trend'), dict) else {}
    articles = news.get('articles', []) if isinstance(news.get('articles'), list) else []
    valid_articles = [a for a in articles if isinstance(a, dict) and a.get('title') and a.get('url')]
    news_status = data.get('automation', {}).get('news', {}).get('status')
    if not valid_articles and news_status != 'no_articles':
        errors.append(f'{path}: 조간 신문 트렌드 대표 기사 0건')
    summary_blob = str(news.get('summary', '')) + ' ' + ' '.join(str(a.get('title','')) for a in valid_articles if isinstance(a, dict))
    bad_news_phrases = ['찾지 못했습니다', '대표 기사 미확인', '주요 보도 없음', '자동 수집된 대표 기사 없음']
    if any(p in summary_blob for p in bad_news_phrases):
        errors.append(f'{path}: 조간 fallback 문구 잔존')
    return errors

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--report-dir', default='data/reports')
    ap.add_argument('--date', default='')
    ap.add_argument('--start', default='')
    ap.add_argument('--end', default='')
    args = ap.parse_args()
    paths = []
    rd = Path(args.report_dir)
    if args.date:
        paths = [rd / f'{args.date}.report.json']
    elif args.start and args.end:
        s, e = date.fromisoformat(args.start), date.fromisoformat(args.end)
        cur = s
        while cur <= e:
            if is_workday(cur):
                paths.append(rd / f'{cur.isoformat()}.report.json')
            cur += timedelta(days=1)
    else:
        paths = sorted(rd.glob('*.report.json'))
    all_errors = []
    for p in paths:
        if p.exists():
            all_errors.extend(check(p))
        else:
            all_errors.append(f'{p}: report JSON 파일 누락')
    if all_errors:
        print('\n'.join('[ERROR] '+e for e in all_errors))
        return 1
    print(f'[OK] report source validation passed: {len(paths)} target(s)')
    return 0
if __name__ == '__main__':
    raise SystemExit(main())
