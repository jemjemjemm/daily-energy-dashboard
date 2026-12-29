#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
from pathlib import Path

try:
    from tools.committee_news import render as render_committee_news
except ModuleNotFoundError:  # Direct script execution in GitHub Actions.
    from committee_news import render as render_committee_news

ROOT = Path(__file__).resolve().parents[1]


def standalone_assembly_report(date: str) -> str:
    """A reviewed news slot remains accessible when no Daily source exists."""
    day = html.escape(date)
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>국회 동향 {day}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f7fb;color:#18324b;font-family:Arial,"Malgun Gothic",sans-serif;overflow-wrap:anywhere}}
main{{max-width:1080px;margin:auto;padding:12px}}.header{{background:#0a2444;color:white;padding:14px;border-radius:10px}}
.section{{background:white;margin-top:12px;border:1px solid #e1e7ef;border-radius:10px;overflow:hidden}}
.section-header{{padding:14px;background:#edf3fb;font-weight:bold}}.section-num{{margin-right:10px}}.source-status{{padding:0 14px;font-size:13px;line-height:1.6}}
</style></head><body><main><header class="header">국회 동향 · {day}</header>
<section class="section"><div class="section-header"><span class="section-num">1</span><span class="section-title">금일 주요 일정</span></div>
<p class="source-status">해당 날짜의 일정 원문 미확보 · 일정 없음으로 단정하지 않음. Daily 완결본은 미발간 상태이며, 아래 국회 주요 이슈는 별도로 확인한 기사 기준입니다.</p></section>
<section class="section" id="assembly-issues"><div class="section-header"><span class="section-num">2</span><span class="section-title">주요 이슈</span></div>
{render_committee_news(date)}</section></main></body></html>'''


def publish_assembly_index(output: Path, issue_dir: Path | None = None) -> None:
    issue_dir = issue_dir or ROOT / 'docs/assembly-content/issues'
    index = load_index(output / 'report-index.json')
    reports = {r['date']: dict(r) for r in index['reports']}
    for path in sorted(issue_dir.glob('*.json')):
        report = json.loads(path.read_text(encoding='utf-8'))
        date = report.get('date', '')
        if report.get('status') != 'published' or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
            continue
        if date not in reports:
            (output / f'assembly/reports/{date}.html').write_text(standalone_assembly_report(date), encoding='utf-8')
            reports[date] = dict(date=date, title=f'국회 동향 {date}', url=f'assembly/reports/{date}.html')
    dates = sorted(reports)
    index.update(count=len(dates), latestDate=max(dates, default=''), availableDates=dates,
                 reports=[reports[date] for date in reversed(dates)])
    (output / 'assembly/report-index.json').write_text(json.dumps(index, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def split_report(text: str, date: str | None = None) -> tuple[str, str]:
    """Publish the canonical pipeline report as Daily and parliamentary views.

    Keep the source report intact so historical content and pipeline quality
    validation use exactly the same data. Every deployment splits all dates.
    """
    # Remove the retired attribution from archived reports as well as new ones.
    text = re.sub(r'\s*<footer class="footer">SK Innovation Communication Division[^<]*</footer>', '', text)
    sections = list(re.finditer(r'<section\b[^>]*>.*?</section>', text, re.S))
    schedule = [m for m in sections if re.search(
        r'class="section-title">금일 주요 일정', m.group())]
    if len(schedule) != 1:
        raise ValueError("Expected exactly one schedule section in source report")
    if date is None:
        match = re.search(r'<title>[^<]*?(\d{4})[.-](\d{2})[.-](\d{2})', text)
        if not match:
            raise ValueError('Missing report date')
        date = '-'.join(match.groups())
    schedule_text = schedule[0].group().replace(
        '<span class="section-num">5</span>', '<span class="section-num">1</span>', 1)
    daily = text[:schedule[0].start()] + text[schedule[0].end():]
    for old, new in ((6, 5), (7, 6)):
        daily = daily.replace(f'<span class="section-num">{old}</span>',
                              f'<span class="section-num">{new}</span>')
    active = re.search(r'<meta name="report-slot" content="(morning|evening)">', text)
    if active:
        def fold_news(match):
            section = match.group()
            slot_match = re.search(r'News Trend - (Morning|Evening)', section)
            if not slot_match:
                return section
            slot = slot_match[1].lower()
            expanded = ' open' if slot == active[1] else ''
            section = section.replace('<div class="section-header">', '<summary class="section-header">', 1)
            section = section.replace('</div></div>', '</div></summary>', 1)
            section = re.sub(r'(<section\b[^>]*>)', rf'\1<details class="daily-news-slot" data-slot="{slot}"{expanded}>', section, count=1)
            return section.replace('</section>', '</details></section>')
        daily = re.sub(r'<section\b[^>]*>.*?</section>', fold_news, daily, flags=re.S)
        daily = daily.replace('</head>', '<style>.daily-news-slot>summary{cursor:pointer;list-style:none}.daily-news-slot>summary::after{content:"＋"}.daily-news-slot[open]>summary::after{content:"−"}</style></head>', 1)
    # Keep the original modal markup/scripts and embedded monthly data.
    start = sections[0].start()
    end = sections[-1].end()
    assembly = text[:start] + schedule_text + text[end:]
    assembly = assembly.replace('Daily Issue Report', '국회 동향')
    assembly = assembly.replace('../schedules/', '../../schedules/')
    # Parliamentary reports use a compact date-only header.
    assembly = re.sub(
        r'<header class="header">.*?(<div class="header-date">.*?</div>).*?</header>',
        r'<header class="header assembly-header">\1</header>', assembly, count=1, flags=re.S)
    assembly = assembly.replace('</head>', '<style>.assembly-header{padding:10px 16px}.assembly-header .header-date{margin:0}</style></head>', 1)
    assembly = assembly.replace('</main>', '''
    <section class="section" id="assembly-issues">
      <div class="section-header"><div class="section-heading"><span class="section-num">2</span><span class="section-title">주요 이슈</span></div></div>
      <!-- COMMITTEE NEWS -->
    </section>
  </main>''', 1)
    assembly = assembly.replace('<!-- COMMITTEE NEWS -->', render_committee_news(date), 1)
    return daily, assembly


def publish_views(output: Path) -> None:
    assembly_dir = output / 'assembly/reports'
    assembly_dir.mkdir(parents=True, exist_ok=True)
    for path in sorted((output / 'reports').glob('*.html')):
        daily, assembly = split_report(path.read_text(encoding='utf-8'), path.stem)
        path.write_text(daily, encoding='utf-8')
        (assembly_dir / path.name).write_text(assembly, encoding='utf-8')

    dashboard = (output / 'index.html').read_text(encoding='utf-8')
    assembly_dashboard = dashboard.replace('<head>', '<head>\n  <base href="../">', 1)
    assembly_dashboard = assembly_dashboard.replace('class="daily-dashboard"', 'class="assembly-dashboard"', 1)
    assembly_dashboard = assembly_dashboard.replace('Daily Issue Dashboard', '국회 동향')
    assembly_dashboard = assembly_dashboard.replace('Daily Issue Report', '국회 동향')
    assembly_dashboard = assembly_dashboard.replace(
        "['report-index.json','./report-index.json','docs/report-index.json','public/report-index.json']",
        "['assembly/report-index.json']")
    assembly_dashboard = assembly_dashboard.replace('정유 · 석유화학 · LNG AI 리포트', '본회의 · 상임위 일정 + 월간 국회일정캘린더')
    assembly_dashboard = assembly_dashboard.replace('href="./" aria-current="page"', 'href="./"')
    assembly_dashboard = assembly_dashboard.replace('href="assembly/"', 'href="assembly/" aria-current="page"')
    assembly_dashboard = assembly_dashboard.replace('r.url || `reports/${r.date}.html`', '`assembly/reports/${r.date}.html`')
    assembly_dashboard = assembly_dashboard.replace('r.url || `reports/${date}.html`', '`assembly/reports/${date}.html`')
    assembly_dashboard = assembly_dashboard.replace(
        'state.reports=(data.reports||[]).slice()',
        "state.reports=(data.reports||[]).map(r=>({...r,title:String(r.title||'').replace('Daily Issue Report','국회 동향')})).slice()")
    assembly_dashboard = re.sub(r'\s*<!-- OIL START -->.*?<!-- OIL END -->', '', assembly_dashboard, flags=re.S)
    (output / 'assembly/index.html').write_text(assembly_dashboard, encoding='utf-8')
    publish_assembly_index(output)

    oil = (output / 'oil/index.html').read_text(encoding='utf-8')
    oil = re.sub(r'<nav\b.*?</nav>', '', oil, flags=re.S)
    oil = oil.replace('<h1>Oil Price Issue Report</h1>', '')
    oil = oil.replace('</head>', '<style>.header-inner{padding:10px 0}.page-shell{margin-top:14px}body{overflow:hidden}</style></head>')
    (output / 'oil/embed.html').write_text(oil, encoding='utf-8')
    # Preserve old bookmarks, including ?report= archive links.
    (output / 'oil/index.html').write_text('''<!doctype html><html lang="ko"><head>
<meta charset="utf-8"><title>Oil Price Issue Report</title></head><body>
<a href="../#oil-report">Daily · Oil Price Issue Report</a>
<script>location.replace('../'+location.search+'#oil-report');</script>
</body></html>''', encoding='utf-8')


def copy_tree(source: Path, destination: Path) -> None:
    if not source.exists():
        raise SystemExit(f"[ERROR] required source is missing: {source.relative_to(ROOT)}")
    shutil.copytree(source, destination, dirs_exist_ok=True)


def load_index(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_index(index_path: Path, report_dir: Path, suffix: str) -> None:
    index = load_index(index_path)
    if isinstance(index, list):
        files = sorted(report_dir.glob(f"*{suffix}"))
        if len(files) != len(index):
            raise SystemExit(
                f"[ERROR] index/file mismatch for {index_path}: index={len(index)}, files={len(files)}"
            )
        return
    reports = index.get("reports", [])
    dates = index.get("availableDates", [])
    files = sorted(report_dir.glob(f"*{suffix}"))
    if index.get("count") != len(reports) or len(dates) != len(reports):
        raise SystemExit(f"[ERROR] inconsistent index counts: {index_path}")
    if len(files) != len(reports):
        raise SystemExit(
            f"[ERROR] index/file mismatch for {index_path}: index={len(reports)}, files={len(files)}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble the Daily and oil reports into one Pages artifact")
    parser.add_argument("--output", default="_site")
    args = parser.parse_args()

    output = (ROOT / args.output).resolve()
    if output == ROOT or ROOT not in output.parents:
        raise SystemExit("[ERROR] output must be a child directory of the repository")
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)

    docs = ROOT / "docs"
    for child in docs.iterdir():
        if child.name == "_site":
            continue
        target = output / child.name
        if child.is_dir():
            copy_tree(child, target)
        else:
            shutil.copy2(child, target)

    copy_tree(ROOT / "shared", output / "shared")
    oil_output = output / "oil"
    oil_output.mkdir()
    shutil.copy2(ROOT / "oil/index.html", oil_output / "index.html")
    copy_tree(ROOT / "oil/assets", oil_output / "assets")
    copy_tree(ROOT / "oil/reports", oil_output / "reports")
    (oil_output / "data/reports").mkdir(parents=True)
    shutil.copy2(ROOT / "oil/data/report-index.json", oil_output / "data/report-index.json")
    copy_tree(ROOT / "oil/data/reports", oil_output / "data/reports")
    publish_views(output)
    (output / ".nojekyll").touch()

    validate_index(output / "report-index.json", output / "reports", ".html")
    validate_index(oil_output / "data/report-index.json", oil_output / "data/reports", ".json")
    print("[OK] Pages artifact assembled")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
