#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
generate_reports_range.py v4

기간 내 주말 제외 평일 리포트를 일괄 생성합니다.
각 날짜별로 세이프타임즈 일정 수집을 먼저 시도하고,
성공하면 일정 기반 리포트를 만들고,
실패하면 빈 리포트/fallback 리포트를 보강한 뒤 가격 중심 리포트를 생성합니다.

이 스크립트는 반드시 --start, --end를 받습니다.
--date를 받는 파일이 아닙니다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# 2026년 한국 공휴일/휴무일 중 대시보드 평일 백필에서 제외할 날짜
# 근로자의 날은 법정 공휴일은 아니지만 국내 업무일정 리포트 운영상 휴무일로 취급합니다.
try:
    from scripts.kr_holidays import KOREAN_HOLIDAYS_2026
except ImportError:
    from kr_holidays import KOREAN_HOLIDAYS_2026  # type: ignore


def parse_args():
    parser = argparse.ArgumentParser(description="기간별 평일 리포트 일괄 생성")
    parser.add_argument("--report-slot", choices=["morning", "evening", "both"], default="both")
    parser.add_argument("--start", required=True, help="시작일 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="종료일 YYYY-MM-DD")
    parser.add_argument("--skip-weekends", action="store_true", default=True, help="토/일 제외")
    parser.add_argument("--skip-korean-holidays", action="store_true", default=True, help="한국 공휴일/휴무일 제외")
    parser.add_argument("--report-dir", default="data/reports")
    parser.add_argument("--schedule-dir", default="data/schedules")
    parser.add_argument("--price-dir", default="data/prices")
    parser.add_argument("--history", default="data/prices/history.json")
    parser.add_argument("--html-dir", default="docs/reports")
    parser.add_argument("--index-out", default="docs/report-index.json")
    parser.add_argument("--base-report", default="report_sample.json")
    parser.add_argument("--chart-months", default="2")
    parser.add_argument("--max-pages", default="12")
    parser.add_argument("--assembly-dir", default="data/assembly")
    parser.add_argument(
        "--result-file",
        default="",
        help="생성/건너뜀 날짜를 기록할 JSON 파일 (후속 검증용)",
    )
    return parser.parse_args()


def has_completed_news_slot(path: str | Path, slot: str) -> bool:
    try:
        payload = json.loads(Path(path).read_text(encoding='utf-8'))
        news = payload.get('news_trend' if slot == 'morning' else 'news_trend_afternoon', {})
        return bool(news.get('articles') and news.get('summary') and news.get('report_slot') == slot)
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def closed_news_slots(date_text: str, requested_slot: str) -> list[str]:
    """Range backfills must respect the same cutoffs as single-day runs."""
    kst = timezone(timedelta(hours=9))
    now = datetime.now(kst)
    day = date.fromisoformat(date_text)
    slots = ['morning', 'evening'] if requested_slot == 'both' else [requested_slot]
    return [slot for slot in slots if now >= datetime.combine(
        day, datetime.min.time(), kst) + timedelta(hours=8 if slot == 'morning' else 17)]


def normalize_date_text(value: str, option_name: str) -> str:
    """Normalize form-encoded/common date separators to ISO YYYY-MM-DD."""
    normalized = re.sub(r"[+\s./]+", "-", str(value or "").strip())
    try:
        return date.fromisoformat(normalized).isoformat()
    except ValueError as exc:
        raise ValueError(f"{option_name}는 YYYY-MM-DD 형식이어야 합니다: {value}") from exc


def date_range(start: str, end: str):
    s = datetime.strptime(start, "%Y-%m-%d").date()
    e = datetime.strptime(end, "%Y-%m-%d").date()
    if s > e:
        raise ValueError("--start가 --end보다 늦습니다.")
    cur = s
    while cur <= e:
        yield cur
        cur += timedelta(days=1)


def is_report_workday(d, skip_weekends: bool, skip_holidays: bool) -> bool:
    if skip_weekends and d.weekday() >= 5:
        return False
    if skip_holidays and d.isoformat() in KOREAN_HOLIDAYS_2026:
        return False
    return True


def previous_report_workday(d, skip_weekends: bool, skip_holidays: bool):
    cur = d - timedelta(days=1)
    # 월요일 또는 연휴 다음 영업일에는 직전 리포트 영업일을 기준일 전일 이슈로 사용한다.
    for _ in range(14):
        if is_report_workday(cur, skip_weekends=skip_weekends, skip_holidays=skip_holidays):
            return cur
        cur -= timedelta(days=1)
    return d - timedelta(days=1)


def run(cmd, allow_fail: bool = False) -> bool:
    print("[RUN]", " ".join(cmd))
    completed = subprocess.run(cmd, text=True)
    if completed.returncode != 0:
        if allow_fail:
            print(f"[WARN] 명령 실패를 허용하고 다음 단계로 진행합니다: {' '.join(cmd)}")
            return False
        raise RuntimeError(f"명령 실패: {' '.join(cmd)}")
    return True


def file_exists(path: str) -> bool:
    return Path(path).exists()


def valid_schedule_file(path: str, expected_date: str) -> bool:
    """Return True only for a publishable, source-backed schedule payload."""
    data = read_json_optional(path)
    if not data or data.get("success") is not True:
        return False
    if data.get("date") != expected_date:
        return False
    if not (data.get("article_url") or data.get("url")):
        return False
    if not str(data.get("raw_text") or data.get("body") or "").strip():
        return False
    try:
        from scripts.fetch_safetimes_schedule import has_complete_schedule_body
    except ModuleNotFoundError:
        from fetch_safetimes_schedule import has_complete_schedule_body  # type: ignore
    if not has_complete_schedule_body(data.get("raw_text") or data.get("body") or ""):
        return False
    return True


def cached_incomplete_schedule_file(path: str, expected_date: str) -> bool:
    """Return True for a fetched article that permanently lacks schedule sections.

    Historical range runs must not search the same SafeTimes article and nearby
    article ids again when the repository already contains the matching source
    response.  The daily workflow remains responsible for refreshing new data.
    """
    data = read_json_optional(path)
    if not data or data.get("success") is not True or data.get("date") != expected_date:
        return False
    if not (data.get("article_url") or data.get("url")):
        return False
    body = str(data.get("raw_text") or data.get("body") or "").strip()
    if not body:
        return False
    try:
        from scripts.fetch_safetimes_schedule import has_complete_schedule_body
    except ModuleNotFoundError:
        from fetch_safetimes_schedule import has_complete_schedule_body  # type: ignore
    return not has_complete_schedule_body(body)


def fetch_schedule(args, date_text: str, schedule_path: str) -> bool:
    """Return whether a valid source exists; never remove an existing schedule/report."""
    if valid_schedule_file(schedule_path, date_text):
        print(f"[OK] 기존 유효 세이프타임즈 일정 JSON 사용: {schedule_path}")
        return True

    if cached_incomplete_schedule_file(schedule_path, date_text):
        print(f"[WARN] 저장된 원문에 분야별 일정 본문이 없어 재검색 없이 보존합니다: {schedule_path}")
        return False

    if file_exists(schedule_path):
        print(f"[WARN] 기존 일정 JSON이 유효하지 않아 원본은 보존한 채 재수집을 시도합니다: {schedule_path}")

    ok = run([
        sys.executable,
        "scripts/fetch_safetimes_schedule.py",
        "--date", date_text,
        "--out-dir", args.schedule_dir,
        # 과거 원문은 재시도해도 내용이 바뀌지 않으므로 한 번만 확인한다.
        # 일일 수집 workflow는 별도로 재시도 정책을 유지한다.
        "--max-retries", "1",
        "--retry-delay", "0",
        "--max-pages", str(args.max_pages),
        "--soft-fail",
    ], allow_fail=True)
    if not ok or not valid_schedule_file(schedule_path, date_text):
        print(f"[WARN] 유효한 주요일정 원문을 확보하지 못해 이 날짜만 건너뜁니다: {schedule_path}")
        return False
    return True



def read_json_optional(path: str):
    p = Path(path)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_json(path: str, payload) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_result_file(path: str, start: str, end: str, generated_dates: list[str], skipped_dates: list[dict[str, str]]) -> None:
    if not path:
        return
    write_json(path, {
        "schema_version": "1.0",
        "start": start,
        "end": end,
        "generated_dates": generated_dates,
        "skipped_dates": skipped_dates,
    })


def normalize_source_metadata(report_path: str, date_text: str, previous_date_text: str, schedule_path: str, previous_schedule_path: str) -> None:
    """구버전 초안/보강 스크립트가 source metadata를 누락해도 Backfill 검증이 깨지지 않도록 보정합니다.

    이는 내용을 조작하는 것이 아니라, 기준일/직전영업일 분리 검증에 필요한 파일 기준일을 명시하는 단계입니다.
    """
    report = read_json_optional(report_path)
    if not report:
        return
    schedule_data = read_json_optional(schedule_path)
    prev_data = read_json_optional(previous_schedule_path)
    report_meta = report.setdefault("report", {})
    report_meta.setdefault("report_date", date_text)
    report_meta.setdefault("previous_source_date", previous_date_text)
    automation = report.setdefault("automation", {})
    safe = automation.setdefault("safetimes", {})
    safe["today_source_file_date"] = safe.get("today_source_file_date") or date_text
    safe["previous_source_file_date"] = safe.get("previous_source_file_date") or previous_date_text
    if schedule_data:
        safe["today_source_title"] = safe.get("today_source_title") or schedule_data.get("title", "")
        safe["today_source_url"] = safe.get("today_source_url") or schedule_data.get("article_url", "") or schedule_data.get("url", "")
    if prev_data:
        safe["previous_source_title"] = safe.get("previous_source_title") or prev_data.get("title", "")
        safe["previous_source_url"] = safe.get("previous_source_url") or prev_data.get("article_url", "") or prev_data.get("url", "")
    write_json(report_path, report)


def main() -> int:
    args = parse_args()
    args.start = normalize_date_text(args.start, "--start")
    args.end = normalize_date_text(args.end, "--end")

    required_files = [
        "scripts/fetch_safetimes_schedule.py",
        "scripts/build_report_draft_from_schedule.py",
        "scripts/ensure_report_draft.py",
        "scripts/merge_prices_into_report.py",
        "scripts/generate_html_report.py",
        "scripts/generate_schedule_detail_html.py",
        "scripts/generate_report_index.py",
        args.history,
        args.base_report,
    ]

    for file_name in required_files:
        if not Path(file_name).exists():
            print(f"[ERROR] 필수 파일이 없습니다: {file_name}")
            return 1

    generated_dates: list[str] = []
    skipped_dates: list[dict[str, str]] = []

    # 국회 일정은 월 필터 API를 월별 한 번만 호출하고, 기존 월 캐시가 있으면 재사용한다.
    # 인증키/API 장애는 에너지 리포트 생성 실패로 전파하지 않는다.
    if os.environ.get("ASSEMBLY_API_KEY", "").strip() and Path("scripts/fetch_assembly_schedule.py").exists():
        run([
            sys.executable,
            "scripts/fetch_assembly_schedule.py",
            "--start", args.start,
            "--end", args.end,
            "--out-dir", args.assembly_dir,
        ], allow_fail=True)
    else:
        print("[INFO] 국회 API 키가 없거나 수집기가 없어 기존 월 캐시만 사용합니다.")

    for d in date_range(args.start, args.end):
        date_text = d.isoformat()

        if args.skip_weekends and d.weekday() >= 5:
            print(f"[SKIP] 주말 제외: {date_text}")
            skipped_dates.append({"date": date_text, "reason": "weekend"})
            continue

        if args.skip_korean_holidays and date_text in KOREAN_HOLIDAYS_2026:
            print(f"[SKIP] 공휴일/휴무일 제외: {date_text}")
            skipped_dates.append({"date": date_text, "reason": "holiday"})
            continue

        previous_d = previous_report_workday(d, skip_weekends=args.skip_weekends, skip_holidays=args.skip_korean_holidays)
        previous_date_text = previous_d.isoformat()

        print(f"\n=== {date_text} 리포트 생성 ===")
        print(f"[INFO] 기준일 일정={date_text}, 전일/직전 영업일 이슈 기준={previous_date_text}")

        schedule_path = f"{args.schedule_dir}/{date_text}.json"
        previous_schedule_path = f"{args.schedule_dir}/{previous_date_text}.json"
        report_path = f"{args.report_dir}/{date_text}.report.json"

        # 1. 세이프타임즈 일정 수집. 실패해도 전체 백필은 멈추지 않음.
        if not fetch_schedule(args, date_text, schedule_path):
            print(f"[SKIP] 기존 리포트/HTML을 변경하지 않고 다음 날짜로 진행: {date_text}")
            skipped_dates.append({"date": date_text, "reason": "schedule_source_unavailable"})
            continue

        # 1-1. 기준일 전일/직전 영업일 일정도 별도로 수집한다.
        # 주요 이해관계자 동향/이슈는 이 파일을 기준으로 만들며, 금일 일정과 절대 같은 데이터를 복사하지 않는다.
        fetch_schedule(args, previous_date_text, previous_schedule_path)

        # 2. 일정 JSON이 있으면 일정 기반 리포트 재생성.
        # 기존 정상 리포트는 삭제하지 않는다. 있으면 일정 영역만 패치해 뉴스/가격을 보존한다.
        if valid_schedule_file(schedule_path, date_text):
            build_cmd = [
                sys.executable,
                "scripts/build_report_draft_from_schedule.py",
                "--date", date_text,
                "--schedule-dir", args.schedule_dir,
                "--previous-date", previous_date_text,
                "--previous-schedule-dir", args.schedule_dir,
                "--base-report", args.base_report,
                "--out-dir", args.report_dir,
            ]
            if file_exists(report_path):
                build_cmd.append("--patch-existing")
            run(build_cmd)
            normalize_source_metadata(report_path, date_text, previous_date_text, schedule_path, previous_schedule_path)
        else:
            print(f"[SKIP] 기준일 일정 JSON이 없어 기존 산출물을 보존합니다: {schedule_path}")
            continue

        # 3. 리포트가 없거나 빈/fallback이면 보강.
        run([
            sys.executable,
            "scripts/ensure_report_draft.py",
            "--date", date_text,
            "--out-dir", args.report_dir,
            "--base-report", args.base_report,
            "--refresh-fallback",
        ])
        normalize_source_metadata(report_path, date_text, previous_date_text, schedule_path, previous_schedule_path)

        # 3-1. 조간신문 트렌드 반영.
        # 기사 후보 0건은 정상 상태가 아니므로 백필도 실패시켜 검수하게 한다.
        if not Path("scripts/fetch_news_candidates.py").exists() or not Path("scripts/apply_news_to_report.py").exists():
            raise RuntimeError("뉴스 후보 수집/반영 스크립트가 없습니다.")
        slots = closed_news_slots(date_text, args.report_slot)
        if not slots:
            print(f"[SKIP] Reporting window has not closed: {date_text} {args.report_slot}")
            continue
        for slot in slots:
            if has_completed_news_slot(report_path, slot):
                print(f"[OK] Preserve existing Daily news: {date_text} {slot}")
                continue
            run([
                sys.executable, "scripts/fetch_news_candidates.py",
                "--date", date_text, "--report-slot", slot,
                "--out-dir", "data/news", "--min-required", "1", "--max-items", "12",
                "--request-timeout-seconds", "6", "--global-timeout-seconds", "120",
                "--max-queries-per-collector", "8",
            ])
            run([
                sys.executable, "scripts/apply_news_to_report.py",
                "--date", date_text, "--report-slot", slot,
                "--news-dir", "data/news", "--report-dir", args.report_dir,
                "--min-required", "1",
            ])

        # 4. 가격 병합. 과거 날짜는 history.json 기준.
        run([
            sys.executable,
            "scripts/merge_prices_into_report.py",
            "--date", date_text,
            "--report-dir", args.report_dir,
            "--price-dir", args.price_dir,
            "--history", args.history,
            "--chart-months", str(args.chart_months),
        ])

        # 5. 전체 일정 상세 HTML 생성. 일정 원본이 없거나 상세 생성만 실패해도 리포트 생성은 계속 진행한다.
        schedule_detail_dir = str(Path(args.html_dir).parent / "schedules")
        if file_exists(schedule_path):
            run([
                sys.executable,
                "scripts/generate_schedule_detail_html.py",
                "--date", date_text,
                "--schedule-dir", args.schedule_dir,
                "--out-dir", schedule_detail_dir,
            ], allow_fail=True)
        else:
            print(f"[WARN] 일정 JSON이 없어 상세 HTML 생성을 건너뜁니다: {schedule_path}")

        # 6. HTML 리포트 생성.
        run([
            sys.executable,
            "scripts/generate_html_report.py",
            "--report-slot", slots[-1],
            "--date", date_text,
            "--report-dir", args.report_dir,
            "--out-dir", args.html_dir,
            "--assembly-dir", args.assembly_dir,
        ])
        generated_dates.append(date_text)

    # 7. 캘린더용 index 갱신.
    run([
        sys.executable,
        "scripts/generate_report_index.py",
        "--reports-dir", args.html_dir,
        "--out", args.index_out,
    ])

    print("\n[OK] 기간 리포트 생성 완료")
    print("[OK] 생성 대상 날짜:", ", ".join(generated_dates))
    print("[INFO] 원문 부재로 보존한 날짜:", ", ".join(
        item["date"] for item in skipped_dates if item["reason"] == "schedule_source_unavailable"
    ))
    write_result_file(args.result_file, args.start, args.end, generated_dates, skipped_dates)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
