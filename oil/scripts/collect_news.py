"""Collect every configured query from Naver, Daum and Google News."""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote_plus, urljoin

import feedparser
import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

from utils_time import KST, get_period, now_kst, resolve_base_date, resolve_slot

ROOT = Path(__file__).resolve().parents[1]
KEYWORDS = [
    "유가담합", "유가 담합", "정유사 담합", "기름값 담합", "석유 담합", "휘발유 담합",
    "경유 담합", "주유소 담합", "정유업계 담합", "석유제품 담합", "유류가격 담합",
    "공정위 유가 담합", "공정거래위원회 정유사 담합",
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; F-Issue-Report/1.0; +https://jemjemjemm.github.io/F_issue/)"
}
TIMEOUT = 20
NAVER_NEWS_API_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"
RELATIVE_TIME_SOURCE = re.compile(r"^\d+\s*(?:분|시간|일)\s*전$")
EVENT_KEYWORDS = ["SK에너지 담합", "현대오일뱅크 담합", "정유 44조", "유가 짬짜미"]


class PartialCollectionError(Exception):
    def __init__(self, items: list[dict], detail: str):
        super().__init__(detail)
        self.items = items


def clean_text(value: str) -> str:
    value = html.unescape(value or "")
    if "<" in value and ">" in value:
        value = BeautifulSoup(value, "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", value).strip()


def visible_text(node) -> str:
    """Ignore accessibility-only labels such as Naver's '새 창 열림'."""
    return clean_text(node.get_text(" ", strip=True)).replace("새 창 열림", "").strip() if node else ""


def iso_time(value: str | None) -> str:
    if not value:
        return ""
    relative = re.search(r"(\d+)\s*(분|시간|일)\s*전", value)
    if relative:
        amount = int(relative.group(1))
        delta = {"분": timedelta(minutes=amount), "시간": timedelta(hours=amount), "일": timedelta(days=amount)}[relative.group(2)]
        return (now_kst() - delta).isoformat()
    try:
        parsed = date_parser.parse(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=KST)
        return parsed.astimezone(KST).isoformat()
    except (ValueError, TypeError, OverflowError):
        return ""


def raw_item(portal: str, query: str, title: str, url: str, source: str = "", published_at: str = "", snippet: str = "", raw=None) -> dict:
    return {
        "portal": portal, "query": query, "title": clean_text(title), "url": url,
        "source": clean_text(source), "published_at": iso_time(published_at),
        "snippet": clean_text(snippet), "collected_at": now_kst().isoformat(), "raw": raw or {},
    }


def _source_from_site_name(value: str) -> str:
    site_name = clean_text(value)
    if "|" in site_name:
        site_name = site_name.split("|")[-1].strip()
    return site_name


def _source_needs_enrichment(source: str) -> bool:
    value = clean_text(source)
    return not value or bool(RELATIVE_TIME_SOURCE.fullmatch(value))


def resolve_article_source(url: str) -> str:
    if not url:
        return ""
    try:
        response = requests.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
        response.raise_for_status()
    except requests.RequestException:
        return ""
    soup = BeautifulSoup(response.text, "html.parser")
    for attrs in (
        {"property": "og:site_name"},
        {"name": "article:media_name"},
        {"name": "twitter:site"},
        {"name": "author"},
    ):
        tag = soup.find("meta", attrs=attrs)
        candidate = _source_from_site_name(tag.get("content", "")) if tag else ""
        if candidate and not _source_needs_enrichment(candidate):
            return candidate
    return ""


def naver_api_headers() -> dict[str, str]:
    """Map existing GitHub secret names to NAVER API HUB authentication."""
    return {**HEADERS, "X-NCP-APIGW-API-KEY-ID": os.environ["NAVER_CLIENT_ID"],
            "X-NCP-APIGW-API-KEY": os.environ["NAVER_CLIENT_SECRET"]}


def collect_naver_api(query: str, start=None, end=None) -> list[dict]:
    results = []
    for offset in range(1, 1001, 100):
        response = requests.get(
            NAVER_NEWS_API_URL,
            params={"query": query, "display": 100, "start": offset, "sort": "date", "format": "json"},
            headers=naver_api_headers(),
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        rows = response.json().get("items", [])
        results.extend(raw_item("naver", query, row.get("title", ""), row.get("originallink") or row.get("link", ""), published_at=row.get("pubDate", ""), snippet=row.get("description", ""), raw=row) for row in rows)
        if len(rows) < 100 or (start and rows and iso_time(rows[-1].get("pubDate", "")) < start.isoformat()):
            break
    return results


def collect_naver_public(query: str, start=None, end=None) -> list[dict]:
    params = {"where": "news", "query": query, "sort": "1"}
    if start and end:
        params.update(pd="3", ds=start.strftime("%Y.%m.%d"), de=end.strftime("%Y.%m.%d"))
    response = requests.get("https://search.naver.com/search.naver", params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    results = []
    # Naver frequently rotates generated class names. Semantic heatmap targets
    # are substantially more stable; legacy selectors remain as a fallback.
    title_links = soup.select("a[data-heatmap-target='.tit'], a.news_tit")
    for link in title_links:
        node = link.parent
        for _ in range(6):
            if node is None:
                break
            if node.select_one("a[data-heatmap-target='.prof'], .info.press"):
                break
            node = node.parent
        node = node or link.parent
        if not link or not clean_text(link.get("title") or link.get_text()):
            continue
        source_nodes = node.select(".sds-comps-profile-info-title-text, .info.press, a[data-heatmap-target='.prof']")
        source_text = next((visible_text(candidate) for candidate in source_nodes if visible_text(candidate)), "")
        snippet_node = node.select_one("a[data-heatmap-target='.body'], .news_dsc, .api_txt_lines")
        node_text = node.get_text(" ", strip=True)
        date_match = re.search(r"(?:\d+\s*(?:분|시간|일)\s*전|\d{4}\.\d{1,2}\.\d{1,2}\.?)", node_text)
        results.append(raw_item("naver", query, link.get("title") or visible_text(link), link.get("href", ""), source_text, date_match.group(0) if date_match else "", visible_text(snippet_node)))
    if not results and not any(marker in soup.get_text(" ", strip=True) for marker in ("검색결과가 없습니다", "검색 결과가 없습니다")):
        raise ValueError("Naver news result selector returned 0 nodes")
    return results


def parse_daum_results(soup, query: str) -> list[dict]:
    results = []
    selectors = ".c-list-basic > li"
    if not soup.select(selectors):
        selectors = ".wrap_cont, .coll_cont li"
    for node in soup.select(selectors):
        link = node.select_one(".item-title a, a.f_link_b, a.tit-g, a[href].tit_main")
        if not link:
            continue
        title = clean_text(link.get_text())
        if not title:
            continue
        source_node = node.select_one(".item-writer .tit_item, .item-source, .cont_info, .f_nb")
        date_node = node.select_one(".f_nb.date, .gem-subinfo, .txt_date")
        snippet_node = node.select_one(".f_eb, .desc, .item-contents")
        article_url = urljoin("https://search.daum.net", link.get("href", ""))
        source_text = source_node.get_text() if source_node else ""
        results.append(raw_item("daum", query, title, article_url, source_text, date_node.get_text() if date_node else "", snippet_node.get_text() if snippet_node else ""))
    # Resolve missing sources in parallel; one request per item used to run
    # sequentially and dominated Daum collection time.
    pending = [item for item in results if _source_needs_enrichment(item.get("source", ""))]
    if pending:
        with ThreadPoolExecutor(max_workers=8) as pool:
            resolved = list(pool.map(lambda item: resolve_article_source(item["url"]) or "", pending))
        for item, source in zip(pending, resolved):
            item["source"] = clean_text(source)
    if not results and not any(marker in soup.get_text(" ", strip=True) for marker in ("검색결과가 없습니다", "검색 결과가 없습니다")):
        raise ValueError("Daum news result selector returned 0 nodes")
    return results


def collect_daum_public(query: str, start=None, end=None, max_pages: int = 20) -> list[dict]:
    results, seen = [], set()
    for page in range(1, max_pages + 1):
        params = {"w": "news", "q": query, "sort": "recency", "p": page}
        if start and end:
            params.update(period="u", sd=start.strftime("%Y%m%d%H%M%S"), ed=end.strftime("%Y%m%d%H%M%S"))
        try:
            response = requests.get("https://search.daum.net/search", params=params, headers=HEADERS, timeout=TIMEOUT)
            response.raise_for_status()
            found = parse_daum_results(BeautifulSoup(response.content, "html.parser"), query)
        except (requests.RequestException, ValueError) as exc:
            if results:
                raise PartialCollectionError(results, f"{page}페이지 수집 실패; 이전 페이지 결과 보존: {exc}") from exc
            raise
        fresh = [item for item in found if item["url"] not in seen]
        if not fresh:
            break
        results.extend(fresh)
        seen.update(item["url"] for item in fresh)
        if len(found) < 10:
            break
    else:
        raise PartialCollectionError(results, f"다음 최대{max_pages}페이지 수집 한도 도달. 이후 결과 누락 가능.")
    return results


def collect_google_rss(query: str, start=None, end=None) -> list[dict]:
    search_query = query
    if start and end:
        search_query += f" after:{start:%Y-%m-%d} before:{(end + timedelta(days=1)):%Y-%m-%d}"
    url = f"https://news.google.com/rss/search?q={quote_plus(search_query)}&hl=ko&gl=KR&ceid=KR:ko"
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    if getattr(feed, "bozo", False) and not feed.entries:
        raise ValueError(str(feed.bozo_exception))
    results = []
    for entry in feed.entries:
        title = clean_text(entry.get("title", ""))
        source = clean_text(entry.get("source", {}).get("title", ""))
        if source and title.endswith(f" - {source}"):
            title = title[: -(len(source) + 3)].strip()
        results.append(raw_item("google", query, title, entry.get("link", ""), source, entry.get("published", ""), entry.get("summary", ""), dict(entry)))
    return results


def collect_google_serpapi(query: str) -> list[dict]:
    response = requests.get(
        "https://serpapi.com/search.json",
        params={"engine": "google_news", "q": query, "gl": "kr", "hl": "ko", "api_key": os.environ["SERPAPI_KEY"]},
        headers=HEADERS, timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise ValueError(payload["error"])
    results = []
    for row in payload.get("news_results", []):
        source = row.get("source", {})
        source_name = source.get("name", "") if isinstance(source, dict) else str(source)
        results.append(raw_item("google", query, row.get("title", ""), row.get("link", ""), source_name, row.get("date", ""), row.get("snippet", ""), row))
    return results


def collect_google_cse(query: str) -> list[dict]:
    response = requests.get(
        "https://www.googleapis.com/customsearch/v1",
        params={"key": os.environ["GOOGLE_CSE_KEY"], "cx": os.environ["GOOGLE_CSE_ID"], "q": query, "sort": "date"},
        headers=HEADERS, timeout=TIMEOUT,
    )
    response.raise_for_status()
    results = []
    for row in response.json().get("items", []):
        metatags = (row.get("pagemap", {}).get("metatags") or [{}])[0]
        results.append(raw_item(
            "google", query, row.get("title", ""), row.get("link", ""),
            metatags.get("og:site_name", ""),
            metatags.get("article:published_time") or metatags.get("date") or "",
            row.get("snippet", ""), row,
        ))
    return results


def warning(portal: str, query: str, message: str, detail: str) -> dict:
    names = {"naver": "네이버뉴스", "daum": "다음뉴스", "google": "구글뉴스"}
    return {
        "level": "warning", "portal": portal, "query": query, "message": message,
        "user_message": f"{names[portal]}에서 '{query}' 검색 결과를 읽지 못했습니다. 검색 서비스가 일시적으로 응답하지 않거나 화면 구조가 바뀌었을 수 있습니다.",
        "technical_detail": detail[:1000], "created_at": now_kst().isoformat(),
    }


def collect_all(delay: float = 0.15, start=None, end=None) -> tuple[list[dict], list[dict], dict]:
    items, warnings = [], []
    counts = {"naver": 0, "daum": 0, "google": 0}
    naver_api = bool(os.getenv("NAVER_CLIENT_ID") and os.getenv("NAVER_CLIENT_SECRET"))
    if os.getenv("SERPAPI_KEY"):
        google_collector = collect_google_serpapi
    elif os.getenv("GOOGLE_CSE_KEY") and os.getenv("GOOGLE_CSE_ID"):
        google_collector = collect_google_cse
    else:
        google_collector = collect_google_rss
    collectors = {
        "naver": collect_naver_api if naver_api else collect_naver_public,
        "daum": collect_daum_public,
        "google": google_collector,
    }
    coverage_warning = None
    if not naver_api:
        coverage_warning = warning("naver", "전체 검색", "public search coverage limit", "네이버 공개 검색은 첫 화면 결과만 제공하며 start 페이지 인수가 동일 결과를 반환합니다. 공식 API 없이 네이버 전수 수집을 보장할 수 없습니다. Daum 검색과 검색어별 Google RSS로 보완합니다.")
        coverage_warning["user_message"] = "네이버 공개 검색의 페이지 제한으로 일부 기사 누락 가능성이 있습니다. Daum 검색과 구글 검색으로 보완했습니다."
    queries = KEYWORDS + EVENT_KEYWORDS
    naver_blocked = None  # first rate-limit/blocked error; remaining Naver queries are skipped
    naver_skipped = []
    for query in queries:
        for portal, collector in collectors.items():
            if portal == "naver" and naver_blocked:
                naver_skipped.append(query)
                continue
            try:
                if collector in (collect_naver_api, collect_naver_public, collect_daum_public, collect_google_rss):
                    found = collector(query, start, end)
                else:
                    found = collector(query)
                items.extend(found)
                counts[portal] += len(found)
            except Exception as exc:  # continue other queries/portals; expose every failure
                partial = getattr(exc, "items", [])
                items.extend(partial)
                counts[portal] += len(partial)
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if portal == "naver" and status in (403, 429):
                    # Blocked from this network (e.g. GitHub Actions IPs); retrying
                    # every query only repeats the same failure.
                    naver_blocked = f"{type(exc).__name__}: {exc}"
                    naver_skipped.append(query)
                else:
                    warnings.append(warning(portal, query, f"{portal} collection failed", f"{type(exc).__name__}: {exc}"))
            if delay:
                time.sleep(delay)
    if naver_blocked:
        blocked = warning("naver", "전체 검색", "naver blocked", naver_blocked)
        blocked["skipped_queries"] = naver_skipped
        blocked["user_message"] = (f"네이버 검색이 수집 서버에서 차단(HTTP 403)되어 검색어 {len(queries)}개 중 "
                                   f"{len(naver_skipped)}개를 네이버에서 수집하지 못했습니다. Daum·구글 검색 결과로 보완했습니다.")
        warnings.insert(0, blocked)
    elif coverage_warning:
        warnings.insert(0, coverage_warning)
    return items, warnings, counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slot", default="")
    parser.add_argument("--base-date", default="")
    parser.add_argument("--force-refresh", default="false")
    parser.add_argument("--include-previous-night", default="false")
    parser.add_argument("--delay", type=float, default=0.15)
    args = parser.parse_args()
    slot = resolve_slot(args.slot)
    base_date = resolve_base_date(args.base_date)
    targets = [(base_date, slot)]
    if slot == "morning" and args.include_previous_night.lower() == "true":
        targets.append((base_date - timedelta(days=1), "night"))
    paths = [ROOT / "data" / "raw" / f"{day.isoformat()}-{target_slot}-raw.json" for day, target_slot in targets]
    force_refresh = args.force_refresh.lower() == "true"
    if all(path.exists() for path in paths) and not force_refresh:
        print("Raw files already exist: " + ", ".join(str(path.relative_to(ROOT)) for path in paths))
        return 0
    try:
        existing_path = next((path for path in paths if path.exists()), None)
        if existing_path and not force_refresh:
            existing = json.loads(existing_path.read_text(encoding="utf-8"))
            items = existing.get("items", [])
            warnings = existing.get("collection_warnings", [])
            portal_counts = existing.get("portal_counts", {})
            collected_at = existing.get("collected_at") or now_kst().isoformat()
        else:
            periods = [get_period(day, target_slot) for day, target_slot in targets]
            items, warnings, portal_counts = collect_all(args.delay, min(p[0] for p in periods), max(p[1] for p in periods))
            collected_at = now_kst().isoformat()
        for (target_date, target_slot), path in zip(targets, paths):
            if path.exists() and not force_refresh:
                continue
            start, end = get_period(target_date, target_slot)
            payload = {
                "base_date": target_date.isoformat(), "slot": target_slot,
                "period_start": start.isoformat(), "period_end": end.isoformat(),
                "collected_at": collected_at, "keywords": KEYWORDS,
                "portal_counts": portal_counts, "collection_warnings": warnings, "items": items,
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Collected {len(items)} raw results with {len(warnings)} warnings -> {path.relative_to(ROOT)}")
        return 0
    except Exception as exc:
        print(f"Collection failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
