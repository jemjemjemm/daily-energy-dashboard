"""Validate, select and publish reviewed parliamentary news without inventing news."""
from __future__ import annotations

import argparse
import html
import json
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / 'docs/assembly-content/issues'
KST = timezone(timedelta(hours=9))
COMMITTEES = (
    ('industry', '산업통상자원중소벤처기업위원회', '산중위'),
    ('climate_labor', '기후에너지환경노동위원회', '기노위'),
    ('finance', '재정경제기획위원회', '재경위'),
)
LEGACY_COMMITTEES = (
    ('industry', '산업통상자원중소벤처기업위원회', '산자위'),
    ('finance', '기획재정위원회', '기재위'),
    ('affairs', '정무위원회', '정무위'),
)
CATEGORIES = ('정유·유가/담합', '석유화학', '배터리', 'LNG·전력', '도시가스',
              '재생에너지·수소', 'E&P·해외자원개발', 'SMR·신재생 원전(신사업)')
MAJOR_PRESS = {'조선일보', '중앙일보', '동아일보', '한국경제', '매일경제', '서울경제',
               '한국일보', '서울신문', '세계일보', '한겨레', '경향신문', '국민일보',
               '머니투데이', '파이낸셜뉴스', '아시아경제', '아주경제', '이투데이', '조선비즈', '노컷뉴스', '데일리안', '쿠키뉴스',
               '뉴데일리', '아시아투데이'}  # 아시아투데이: 2026-11-30 정유·석화 배출권 정책 보도 원문·최초 입력 및 종합매체 성격 확인
SPECIALIST_PRESS = {'시대신문',  # 2026-12-20 SAF 혼합 의무·석유사업법 계류 보도: 산업재계 원문 본문·최초시각 및 발행사 확인
                    '디지털투데이',  # 2026-12-17: RIA 조세특례·재경위 검토보고서 원문과 최초 입력시각 및 경제정책 전문보도 확인
                    '경북구미신문',  # 2026-12-14: guminews.net 노동감독관 법 시행 원문·최초 입력시각 및 지역 정책보도 확인
                    '매일일보',  # 2026-12-10: 최고가격제 운영·정산 원문과 최초 승인시각 및 경제·산업정책 보도 확인
                    '필드뉴스',  # 2026-12-09: 최고가격제 손실보전 정산 기사 본문·최초시각 및 산업경제 전문보도 확인
                    '이뉴스투데이',  # 2026-12-03: 최고가격제 정산·이의신청 기사 원문 본문·최초 입력시각 및 산업경제 전문보도 확인
                    '시사경제신문', '일간투데이',  # 2026-12-02: SAF 공급의무 법안·정유석화 환경협약 점검 원문과 최초 입력시각 및 경제·지역정책 전문보도 검토
                    '녹색경제신문',  # 2026-12-01: 정유·석화 사업장 배출저감 환경협약 이행점검 원문·최초 입력 및 환경경제 전문매체 성격 확인
                    '팜인사이트',  # 2026-11-30: 농정 전문매체의 농협 과세·국세청장 청문회 원문과 최초 입력시각 확인
                    '한스경제',  # 2026-11-26: 산업장관 최고가격제·손실정산 보도 원문·최초 입력시각 및 경제전문 매체 확인
                    '아시아에이', '위키리크스한국',  # 2026-11-25: 정산정책·원전법안 원문/최초시각 및 경제·에너지 전문보도 맥락 검토
                    '아이뉴스24',  # 산업부 석유화학 정책 원문·최초 입력시각 확인(2026-11-24)
                    '전자신문', '이데일리', '헤럴드경제', '뉴스핌', '뉴스토마토',
                    '에너지경제', '에너지경제신문', '전기신문', '에너지신문', '아시아타임즈', '매일노동뉴스', '뉴스웨이', '투데이에너지',
                    'CEO스코어데일리', 'EBN산업경제', 'IT조선', '대한경제', '디지털데일리',
                    'MTN 머니투데이방송', '연합인포맥스', '컨슈머타임스', '가스신문', 'ESG경제신문', 'ESG경제',
                    'YTN', '울산신문', '에너지데일리', '에너지플랫폼뉴스',
                      '주간한국', '세정일보', '이투뉴스', '일간NTN', '경제뉴스TV', '택스워치', '조세일보'}  # 조세일보: 조세정책 전문매체의 토론회 원문·최초 보도시각 확인(2026-11-23)


@lru_cache(maxsize=1)
def committee_roster():
    return json.loads((ROOT / 'data/committee-news/roster.json').read_text(encoding='utf-8'))['members']


def window(date: str, slot: str) -> tuple[datetime, datetime]:
    day = datetime.strptime(date, '%Y-%m-%d').replace(tzinfo=KST)
    if slot == 'morning':
        return day - timedelta(days=1) + timedelta(hours=17), day + timedelta(hours=8)
    if slot == 'evening':
        return day + timedelta(hours=8), day + timedelta(hours=17)
    raise ValueError('slot must be morning or evening')


def period_label(date: str, slot: str) -> str:
    start, end = window(date, slot)
    return f'수집 기간: {start:%Y-%m-%d %H:%M} ~ {end:%Y-%m-%d %H:%M} (KST)'


def press_rank(press: str) -> int:
    if press == '연합뉴스':
        return 1
    if press in MAJOR_PRESS:
        return 2
    if press in {'뉴시스', '뉴스1'}:
        return 3
    if press in SPECIALIST_PRESS:
        return 4
    raise ValueError(f'Unreviewed publisher: {press}')


def validate_article(article: dict, *, committees=COMMITTEES) -> datetime:
    for key in ('title', 'url', 'press', 'summary', 'event_id', 'committee_reason', 'time_evidence'):
        if not isinstance(article.get(key), str) or not article[key].strip():
            raise ValueError(f'Missing {key}')
    parsed = urlsplit(article['url'])
    if parsed.scheme != 'https' or not parsed.netloc or parsed.hostname in {'news.google.com', 'search.naver.com'}:
        raise ValueError('An original HTTPS article URL is required')
    if article.get('verified') is not True:
        raise ValueError('Article body and original publication time must be reviewed')
    press_rank(article['press'])
    allowed = {c[0] for c in committees}
    committees = article.get('committees', [])
    if len(committees) != 1 or not set(committees) <= allowed:
        raise ValueError('Unknown/missing committee')
    roster = committee_roster()
    for member in article.get('members', []):
        if not any(m['name'] == member and m['committee'] == committees[0] for m in roster):
            raise ValueError(f'Member/committee mismatch: {member}')
    if not set(article.get('categories', [])) <= set(CATEGORIES):
        raise ValueError('Unknown priority industry category')
    if article.get('categories') and not article.get('category_reason'):
        raise ValueError('Direct priority-industry relevance must be explained')
    scores = article.get('importance', {})
    if any(type(scores.get(key)) is not int or not 0 <= scores[key] <= 3
           for key in ('legislation', 'impact', 'speaker')):
        raise ValueError('Importance requires legislation/impact/speaker scores 0..3')
    published = datetime.fromisoformat(article['published_at'])
    if published.utcoffset() != timedelta(hours=9):
        raise ValueError('Publication timestamp must include +09:00')
    return published


def importance_key(article: dict) -> tuple:
    scores = article['importance']
    return (-scores['legislation'], -scores['impact'], -scores['speaker'], press_rank(article['press']), article['url'])


def select_articles(candidates: list[dict], date: str, slot: str, *, committees=COMMITTEES) -> list[dict]:
    start, end = window(date, slot)
    eligible = []
    for article in candidates:
        published = validate_article(article, committees=committees)
        # Include the explicitly requested start and end timestamps.
        if start <= published <= end:
            eligible.append(article)
    # A story belongs to one committee; never repeat it across committees.
    winners = {}
    urls = set()
    for article in sorted(eligible, key=lambda a: (press_rank(a['press']), *importance_key(a), a['published_at'])):
        if article['event_id'] not in winners and article['url'] not in urls:
            winners[article['event_id']] = article
            urls.add(article['url'])
    result = []
    for committee, _, _ in committees:
        articles = sorted((a for a in winners.values() if a['committees'] == [committee]), key=importance_key)
        result.append({'id': committee, 'priority': [a for a in articles if a.get('categories')][:10], 'all': articles[:10]})
    return result


def report_committees(report: dict) -> tuple:
    # Preserve the original classification of reports issued before the scope change.
    ids = [c['id'] for c in report['committees']]
    for committees in (COMMITTEES, LEGACY_COMMITTEES):
        if ids == [c[0] for c in committees]:
            return committees
    raise ValueError('Committee order changed')


def validate_report(report: dict) -> None:
    start, end = window(report['date'], report['slot'])
    if report.get('period') != period_label(report['date'], report['slot']) or report.get('status') != 'published':
        raise ValueError('Invalid report metadata')
    committees = report_committees(report)
    owners = {}
    for committee in report['committees']:
        for kind in ('priority', 'all'):
            articles = committee[kind]
            if len(articles) > 10 or len({a['event_id'] for a in articles}) != len(articles):
                raise ValueError('Duplicate event or more than 10 articles')
            for article in articles:
                for identity in (('event', article['event_id']), ('url', article['url'])):
                    if owners.setdefault(identity, committee['id']) != committee['id']:
                        raise ValueError('Article/event repeated across committees')
                if not start <= validate_article(article, committees=committees) <= end or committee['id'] not in article['committees']:
                    raise ValueError('Wrong time window or committee')
                if kind == 'priority' and not article.get('categories'):
                    raise ValueError('Priority article has no industry category')
            if articles != sorted(articles, key=importance_key):
                raise ValueError('Articles are not sorted by importance')


def publish(review: dict, date: str, slot: str, output_dir: Path = REPORT_DIR) -> Path:
    if review.get('date') != date or review.get('slot') != slot or not review.get('search_log'):
        raise ValueError('Review must match requested date/slot and include a search log')
    if datetime.now(KST) < window(date, slot)[1]:
        raise ValueError('Cannot publish a completed report before the window ends')
    report = {'date': date, 'slot': slot, 'status': 'published', 'period': period_label(date, slot),
              'published_at': datetime.now(KST).isoformat(timespec='seconds'),
              'committees': select_articles(review['articles'], date, slot)}
    for key in ('review_method', 'limitations'):
        if review.get(key):
            report[key] = review[key]
    validate_report(report)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f'{date}-{slot}.json'
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)
    return path


STYLE = '''<style>
.committee-reports{padding:10px 12px}.committee-slot{margin:0 0 12px;border:1px solid #e1e7ef;border-radius:9px;overflow:hidden}
.committee-slot>summary{padding:12px;background:#edf3fb;font-size:14px;font-weight:800;cursor:pointer;color:#0a2444}
.committee-period{padding:10px 12px;margin:0;color:#576477;font-size:11px;overflow-wrap:anywhere}
.committee-news{padding:0 12px 12px}.committee-news h3{font-size:13px;margin:14px 0 8px;color:#0a2444}
.committee-news h4{font-size:12px;margin:12px 0 7px}.committee-article{padding:10px 0;border-bottom:1px solid #e5e7eb;font-size:12px;overflow-wrap:anywhere}
.committee-article p{margin:5px 0}.committee-article a,.committee-all a{color:#185fa5;text-decoration:underline}
.committee-all{padding-left:17px;font-size:12px}.committee-all li{padding:5px 0;overflow-wrap:anywhere}
.committee-empty,.committee-status{font-size:12px;color:#687386}.committee-status{padding:0 12px}.committee-tag{font-size:10px;background:#e6f1fb;color:#185fa5;padding:2px 4px;border-radius:3px}
</style>'''


def render(date: str, directory: Path = REPORT_DIR) -> str:
    esc = html.escape
    parts = [STYLE, '<div class="committee-reports">']
    published = {}
    for name in ('morning', 'evening'):
        path = directory / f'{date}-{name}.json'
        if path.exists():
            published[name] = json.loads(path.read_text(encoding='utf-8'))
    active_slot = max(published, key=lambda name: (published[name].get('published_at', ''), name == 'evening'), default='morning')
    for slot in ('morning', 'evening'):
        path = directory / f'{date}-{slot}.json'
        report = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
        if report:
            validate_report(report)
            if report['date'] != date or report['slot'] != slot:
                raise ValueError(f'Report/file mismatch: {path}')
        span = '전일 17:00 - 당일 08:00' if slot == 'morning' else '당일 08:00 - 17:00'
        expanded = ' open' if slot == active_slot else ''
        parts.append(f'<details class="committee-slot" data-slot="{slot}"{expanded}><summary>{slot.title()} ({span})</summary>')
        parts.append(f'<p class="committee-period">📋 {slot.title()} 국회 상임위 주요 이슈 리포트<br>{period_label(date, slot)}</p>')
        parts.append('<p class="committee-status">발간 완료 · 시간대·중복 조건을 충족한 확인 기사만 수록</p>' if report else '<p class="committee-status">미발간</p>')
        if report and report.get('limitations'):
            parts.append('<p class="committee-status">수집·검증 제한: ' + esc(' / '.join(report['limitations'])) + '</p>')
        for i, (key, name, short) in enumerate(COMMITTEES, start=1):
            group = next((c for c in report['committees'] if c['id'] == key), None) if report else None
            parts.append(f'<div class="committee-news" data-committee="{key}"><h3>{i}. {name}({short})</h3>')
            for kind, label in (('priority', '우선산업 관련'), ('all', '전체 뉴스')):
                parts.append(f'<h4>[{label}]</h4>')
                articles = group[kind] if group else []
                if not articles:
                    message = '해당 시간대 수집된 뉴스 없음' if report else '아직 발간되지 않은 리포트입니다.'
                    if report and report.get('limitations') and group and not group['all']:
                        message = '수집·검증 제한으로 확인 기사 미확보 · 뉴스 부재로 단정하지 않음'
                    if report and group is None:
                        message = '미수집 · 상임위 구성 변경 전 보고서로, 기노위는 당시 수집 대상에 포함되지 않았습니다.'
                    parts.append(f'<p class="committee-empty">{message}</p>')
                elif kind == 'priority':
                    for a in articles:
                        clock = datetime.fromisoformat(a['published_at']).strftime('%H:%M')
                        tags = ' '.join(f'<span class="committee-tag">[{esc(tag)}]</span>' for tag in a['categories'])
                        member_line = f'<p>관련 의원: {esc(", ".join(a["members"]))} ({short})</p>' if a.get('members') else ''
                        parts.append(f'<article class="committee-article">{tags}<br><strong>{esc(a["title"])}</strong><p>요약: {esc(a["summary"])}</p>{member_line}<p>출처: {esc(a["press"])} / {clock}</p><a href="{esc(a["url"], quote=True)}" target="_blank" rel="noopener">링크: {esc(a["url"])}</a></article>')
                else:
                    parts.append('<ul class="committee-all">')
                    for a in articles:
                        clock = datetime.fromisoformat(a['published_at']).strftime('%H:%M')
                        member_line = f' · 관련 의원: {esc(", ".join(a["members"]))} ({short})' if a.get('members') else ''
                        parts.append(f'<li>{esc(a["title"])} ({esc(a["press"])}, {clock}){member_line} — <a href="{esc(a["url"], quote=True)}" target="_blank" rel="noopener">링크</a></li>')
                    parts.append('</ul>')
            parts.append('</div>')
        legacy = next((c for c in report['committees'] if c['id'] == 'affairs'), None) if report else None
        if legacy:
            parts.append('<details class="committee-legacy"><summary>기존 정무위 수록 기사 보존</summary><ul class="committee-all">')
            for a in legacy['all']:
                clock = datetime.fromisoformat(a['published_at']).strftime('%H:%M')
                parts.append(f'<li>{esc(a["title"])} ({esc(a["press"])}, {clock}) → <a href="{esc(a["url"], quote=True)}" target="_blank" rel="noopener">원문</a></li>')
            parts.append('</ul></details>')
        parts.append('</details>')
    parts.append('</div>')
    return ''.join(parts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--slot', choices=('morning', 'evening'), required=True)
    parser.add_argument('--date', default=datetime.now(KST).date().isoformat())
    parser.add_argument('--input', required=True, type=Path, help='Source-reviewed candidate JSON')
    args = parser.parse_args()
    print(publish(json.loads(args.input.read_text(encoding='utf-8-sig')), args.date, args.slot))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
