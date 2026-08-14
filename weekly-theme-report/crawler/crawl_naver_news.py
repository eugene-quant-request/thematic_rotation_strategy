# -*- coding: utf-8 -*-
"""
crawl_naver_news.py
===================
Naver Open API '뉴스 검색' (https://developers.naver.com/docs/serviceapi/search/news/news.md)
를 사용해 테마 키워드별 최신 뉴스를 수집한다.

엔드포인트
  GET https://openapi.naver.com/v1/search/news.json
  헤더: X-Naver-Client-Id / X-Naver-Client-Secret
  파라미터: query (필수), display(1~100, 기본 10), start(1~1000, 기본 1),
            sort('sim' 정확도 | 'date' 날짜순, 기본 'sim')

자격증명: 프로젝트 루트 .env 의 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET
  (.env.example 참고. 발급: https://developers.naver.com/apps/)

* 1일 무료 호출 한도(기본 25,000)를 고려해 호출 전 NAVER_NEWS_DAILY_LIMIT 보호 가드 적용.
* 같은 기사가 여러 테마 검색결과에 잡혀도 url_hash 기준으로 자연 중복제거된다.
"""
from __future__ import annotations

import hashlib
import html as _html
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlparse

import requests

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402

API_URL = "https://openapi.naver.com/v1/search/news.json"


# ---------------------------------------------------------------------------
# 자료형
# ---------------------------------------------------------------------------
@dataclass
class NewsItem:
    url_hash: str
    title: str
    description: str
    link: str
    originallink: str
    source_domain: str
    pub_datetime: Optional[datetime]
    pub_date: Optional[str]  # YYYY-MM-DD

    def as_dict(self) -> dict:
        return {
            "url_hash": self.url_hash,
            "title": self.title,
            "description": self.description,
            "link": self.link,
            "originallink": self.originallink,
            "source_domain": self.source_domain,
            "pub_datetime": self.pub_datetime,
            "pub_date": self.pub_date,
        }


# ---------------------------------------------------------------------------
# 텍스트 정리
# ---------------------------------------------------------------------------
_TAG_RE = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    """HTML 태그 제거 + HTML 엔티티 디코딩 + 다중 공백 축소."""
    if not text:
        return ""
    s = _TAG_RE.sub("", text)
    s = _html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc
        if host.startswith("www."):
            host = host[4:]
        return host.lower()
    except Exception:
        return ""


def _parse_pubdate(s: str) -> Optional[datetime]:
    """RFC 822 -> datetime  예) 'Tue, 28 May 2026 09:30:00 +0900'."""
    if not s:
        return None
    try:
        # 표준 RFC 822 파서
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s)
    except Exception:
        return None


def _url_hash(originallink: str, link: str) -> str:
    base = (originallink or link or "").strip().lower()
    return hashlib.md5(base.encode("utf-8")).hexdigest() if base else ""


# ---------------------------------------------------------------------------
# 클라이언트
# ---------------------------------------------------------------------------
class NaverNewsClient:
    """
    Naver 뉴스 검색 API 클라이언트. 페이지네이션 + 재시도 + rate-limit 가드 포함.
    """
    def __init__(self, client_id: Optional[str] = None, client_secret: Optional[str] = None,
                 daily_limit: int = config.NAVER_NEWS_DAILY_LIMIT,
                 sleep_sec: float = 0.15, logger=None):
        if client_id is None or client_secret is None:
            cid, csec = config.naver_news_credentials()
            client_id = client_id or cid
            client_secret = client_secret or csec
        if not client_id or not client_secret:
            raise RuntimeError(
                "Naver API 자격증명이 없습니다. "
                ".env 에 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 설정 필요."
            )
        self.headers = {
            "X-Naver-Client-Id": client_id,
            "X-Naver-Client-Secret": client_secret,
            "User-Agent": "weekly-theme-report/1.0",
        }
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self.daily_limit = int(daily_limit)
        self.sleep_sec = float(sleep_sec)
        self._calls = 0
        self.logger = logger or get_logger("naver_news")

    @property
    def calls_made(self) -> int:
        return self._calls

    def _get(self, params: dict, retries: int = 3, timeout: int = 12) -> Optional[dict]:
        if self._calls >= self.daily_limit:
            self.logger.info(f"[naver_news] 일일 호출 한도({self.daily_limit}) 도달 — 중단")
            return None
        last_err = None
        for attempt in range(1, retries + 1):
            try:
                r = self.session.get(API_URL, params=params, timeout=timeout)
                self._calls += 1
                if r.status_code == 200:
                    return r.json()
                # 401(인증), 429(rate limit), 5xx → 백오프 후 재시도
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(self.sleep_sec * (attempt ** 2))
                    last_err = f"http {r.status_code}: {r.text[:120]}"
                    continue
                # 그 외(400/401 등) → 즉시 종료
                self.logger.info(f"   [경고] HTTP {r.status_code} - {r.text[:160]}")
                return None
            except requests.RequestException as e:
                last_err = repr(e)
                time.sleep(self.sleep_sec * (attempt ** 2))
        self.logger.info(f"   [경고] 호출 실패 (params={params.get('query')}): {last_err}")
        return None

    def search_news(self, query: str, display: int = config.NAVER_NEWS_DISPLAY,
                    max_pages: int = config.NAVER_NEWS_MAX_PAGES,
                    sort: str = "date") -> List[NewsItem]:
        """
        한 키워드에 대해 max_pages × display 만큼 검색. (start 1, 101, 201, ... 최대 1000)
        sort='date' 면 최신순. 동일 url_hash는 자동 dedup.
        """
        items: Dict[str, NewsItem] = {}
        # API 제약: start 최대 1000, display 최대 100
        max_pages = min(max_pages, max(1, 1000 // max(1, display)))
        for page in range(max_pages):
            start = 1 + page * display
            if start > 1000:
                break
            params = {"query": query, "display": min(display, 100),
                      "start": start, "sort": sort}
            j = self._get(params)
            if not j:
                break
            arr = j.get("items") or []
            if not arr:
                break
            for rank_offset, it in enumerate(arr):
                originallink = it.get("originallink") or ""
                link = it.get("link") or ""
                h = _url_hash(originallink, link)
                if not h or h in items:
                    continue
                pub_dt = _parse_pubdate(it.get("pubDate", ""))
                items[h] = NewsItem(
                    url_hash=h,
                    title=_clean(it.get("title", "")),
                    description=_clean(it.get("description", "")),
                    link=link, originallink=originallink,
                    source_domain=_domain_of(originallink) or _domain_of(link),
                    pub_datetime=pub_dt,
                    pub_date=(pub_dt.date().isoformat() if pub_dt else None),
                )
            # 다음 페이지가 있는지(total 기준)
            total = int(j.get("total") or 0)
            if start + display > min(total, 1000):
                break
            time.sleep(self.sleep_sec)
        return list(items.values())


# ---------------------------------------------------------------------------
# 테마별 일괄 수집 (mapping: theme_id -> 검색어 리스트)
# ---------------------------------------------------------------------------
def crawl_themes(theme_queries: Iterable[tuple], client: Optional[NaverNewsClient] = None,
                 display: int = config.NAVER_NEWS_DISPLAY,
                 max_pages: int = config.NAVER_NEWS_MAX_PAGES,
                 sort: str = "date", logger=None) -> Dict[str, List[NewsItem]]:
    """
    theme_queries : [(theme_id, query_keyword), ...]
                    한 테마에 여러 키워드를 쓰려면 같은 theme_id로 여러 행 전달
    반환          : {theme_id: [(NewsItem, query_keyword, rank), ...] flat 리스트} 형태가 아니라
                    {theme_id: [NewsItem...]} 의 단순 dict.
                    매핑(theme_news)용 (query_keyword, rank)는 별도 부수 결과 dict로 반환.
    """
    if logger is None:
        logger = get_logger("naver_news")
    if client is None:
        client = NaverNewsClient(logger=logger)

    by_theme: Dict[str, List[NewsItem]] = {}
    by_theme_meta: Dict[str, List[tuple]] = {}  # theme_id -> [(url_hash, query_keyword, rank)]

    for theme_id, query in theme_queries:
        if not query:
            continue
        items = client.search_news(query=query, display=display,
                                   max_pages=max_pages, sort=sort)
        logger.info(f"   [naver_news] {theme_id:18s} | '{query}' -> {len(items)}건 (calls={client.calls_made})")
        by_theme.setdefault(theme_id, []).extend(items)
        for rank, it in enumerate(items, start=1):
            by_theme_meta.setdefault(theme_id, []).append((it.url_hash, query, rank))

    # 결과를 두 dict로 묶어 반환
    return {"articles": by_theme, "meta": by_theme_meta, "calls": client.calls_made}


if __name__ == "__main__":
    # 단독 실행(자격증명 점검 + 1개 키워드 미니 호출)
    import argparse
    p = argparse.ArgumentParser(description="Naver 뉴스 검색 API 클라이언트 단독 테스트")
    p.add_argument("--query", default="HBM", help="검색어 (기본 HBM)")
    p.add_argument("--display", type=int, default=10)
    p.add_argument("--pages", type=int, default=1)
    a = p.parse_args()
    log = get_logger("naver_news")
    c = NaverNewsClient(logger=log)
    items = c.search_news(a.query, display=a.display, max_pages=a.pages, sort="date")
    print(f"=== '{a.query}' -> {len(items)}건 ===")
    for it in items[:5]:
        print(f"  [{it.pub_date}] {it.title}  ({it.source_domain})")
