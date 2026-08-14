# -*- coding: utf-8 -*-
"""
crawl_naver.py
==============
Naver Finance 테마-종목 크롤러 (실제 구현).

대상: https://finance.naver.com/sise/theme.naver  (테마 목록, 서버렌더 HTML)
 - 테마 목록 페이지(page=1..N) -> 각 테마 상세(sise_group_detail) -> 구성종목

업데이트 주기: monthly
출력(raw) 컬럼: keyword(테마명), short_code(6자리), stock_name, Description

robots/이용약관: 개인 분석용 저빈도 수집. 요청 간 sleep, User-Agent 명시.
과도한 트래픽 금지(상업적 재배포 금지).
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd
import requests
from bs4 import BeautifulSoup

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from crawl_base import save_raw_data  # noqa: E402
sys.path.insert(0, str(_HERE.parent / "src"))
from utils_io import get_logger  # noqa: E402

SOURCE = "naver"
BASE = "https://finance.naver.com"
THEME_LIST_URL = BASE + "/sise/theme.naver"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Referer": BASE + "/sise/theme.naver",
}
ENCODING = "cp949"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def _get(session: requests.Session, url: str, retries: int = 3, sleep_sec: float = 0.4,
         timeout: int = 12) -> Optional[BeautifulSoup]:
    """GET + cp949 디코딩 + 재시도. 실패 시 None."""
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, headers=HEADERS, timeout=timeout)
            r.encoding = ENCODING
            if r.status_code == 200:
                return BeautifulSoup(r.text, "lxml")
        except requests.RequestException:
            pass
        time.sleep(sleep_sec * attempt)
    return None


# ---------------------------------------------------------------------------
# 1) 테마 목록
# ---------------------------------------------------------------------------
def _detect_last_page(soup: BeautifulSoup) -> int:
    """페이지네이션에서 마지막 페이지 번호를 추출."""
    pages = []
    for a in soup.select(".Nnavi a, td.pgRR a, td.pgR a"):
        m = re.search(r"page=(\d+)", a.get("href", ""))
        if m:
            pages.append(int(m.group(1)))
    return max(pages) if pages else 1


def get_theme_list(session: requests.Session, pages: Optional[int] = None,
                   sleep_sec: float = 0.4, logger=None) -> List[Tuple[str, int]]:
    """
    테마 목록을 (theme_name, theme_no) 리스트로 반환.
    pages=None 이면 자동으로 전체 페이지 수집.
    """
    first = _get(session, f"{THEME_LIST_URL}?&page=1", sleep_sec=sleep_sec)
    if first is None:
        raise RuntimeError("네이버 테마 목록 1페이지 로드 실패(네트워크/차단 확인)")

    last = _detect_last_page(first)
    if pages is not None:
        last = min(last, pages)
    if logger:
        logger.info(f"[naver] 테마 목록 페이지 수집: 1~{last}")

    themes: List[Tuple[str, int]] = []
    seen = set()
    for p in range(1, last + 1):
        soup = first if p == 1 else _get(session, f"{THEME_LIST_URL}?&page={p}", sleep_sec=sleep_sec)
        if soup is None:
            if logger:
                logger.info(f"   [경고] {p}페이지 로드 실패, 건너뜀")
            continue
        for a in soup.select('a[href*="sise_group_detail"]'):
            m = re.search(r"no=(\d+)", a.get("href", ""))
            name = a.get_text(strip=True)
            if not m or not name:
                continue
            no = int(m.group(1))
            if no in seen:
                continue
            seen.add(no)
            themes.append((name, no))
        time.sleep(sleep_sec)
    if logger:
        logger.info(f"[naver] 테마 {len(themes)}개 수집")
    return themes


# ---------------------------------------------------------------------------
# 2) 테마 상세 -> 구성종목
# ---------------------------------------------------------------------------
def get_theme_stocks(session: requests.Session, theme_no: int,
                     sleep_sec: float = 0.4) -> List[Tuple[str, str]]:
    """테마 상세 페이지에서 (stock_code, stock_name) 리스트 추출."""
    url = f"{BASE}/sise/sise_group_detail.naver?type=theme&no={theme_no}"
    soup = _get(session, url, sleep_sec=sleep_sec)
    if soup is None:
        return []
    stocks = []
    seen = set()
    # 종목 링크: /item/main.naver?code=XXXXXX (board 링크 제외)
    for a in soup.select('table.type_5 a[href*="/item/main.naver?code="]'):
        m = re.search(r"code=(\d{6})", a.get("href", ""))
        name = a.get_text(strip=True)
        if not m or not name:
            continue
        code = m.group(1)
        if code in seen:
            continue
        seen.add(code)
        stocks.append((code, name))
    return stocks


# ---------------------------------------------------------------------------
# 메인 크롤
# ---------------------------------------------------------------------------
def crawl_naver(crawl_date=None, pages: Optional[int] = None,
                max_themes: Optional[int] = None, sleep_sec: float = 0.4,
                logger=None) -> pd.DataFrame:
    """
    Naver Finance 테마-종목 raw data를 크롤링한다.
    반환 컬럼(원본 양식 유지): keyword, short_code, stock_name, Description

    Parameters
    ----------
    pages       : 테마 목록 페이지 수 제한(None=전체). 테스트 시 1~2 권장
    max_themes  : 수집할 테마 수 제한(None=전체). 테스트용
    sleep_sec   : 요청 간 대기(서버 부하 방지)
    """
    if logger is None:
        logger = get_logger("crawler")
    session = requests.Session()

    themes = get_theme_list(session, pages=pages, sleep_sec=sleep_sec, logger=logger)
    if max_themes is not None:
        themes = themes[:max_themes]

    rows = []
    for i, (name, no) in enumerate(themes, start=1):
        stocks = get_theme_stocks(session, no, sleep_sec=sleep_sec)
        for code, sname in stocks:
            rows.append({
                "keyword": name,
                "short_code": code,
                "stock_name": sname,
                "Description": "",  # 테마 상세에는 종목별 설명이 없어 비움(normalize에서 자동 생성)
            })
        if i % 20 == 0:
            logger.info(f"   [naver] 진행 {i}/{len(themes)} 테마, 누적 {len(rows)}행")
        time.sleep(sleep_sec)

    df = pd.DataFrame(rows, columns=["keyword", "short_code", "stock_name", "Description"])
    logger.info(f"[naver] 크롤 완료: 테마 {df['keyword'].nunique()}개, 행 {len(df)}, "
                f"종목 {df['short_code'].nunique()}개")
    return df


def main(crawl_date=None, pages=None, max_themes=None) -> Path:
    logger = get_logger("crawler")
    df = crawl_naver(crawl_date, pages=pages, max_themes=max_themes, logger=logger)
    if df.empty:
        logger.info("[naver] 수집 결과가 비어 있어 저장을 건너뜁니다.")
        return None
    path = save_raw_data(df, SOURCE, crawl_date)
    print(f"[crawl_naver] raw 저장: {path} (rows={len(df)})")
    return path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Naver Finance 테마 크롤러")
    p.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    p.add_argument("--pages", type=int, default=None, help="테마 목록 페이지 수 제한(테스트)")
    p.add_argument("--max-themes", type=int, default=None, help="테마 수 제한(테스트)")
    a = p.parse_args()
    main(a.date, pages=a.pages, max_themes=a.max_themes)
