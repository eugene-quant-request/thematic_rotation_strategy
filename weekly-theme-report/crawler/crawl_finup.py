# -*- coding: utf-8 -*-
"""
crawl_finup.py
==============
Finup 테마-종목 크롤러 (자동완성 열거 방식).

기존 사내 크롤러(crawling_finup.py)의 방식을 현재 Finup(Next.js) API에 맞게 이식:
  1) 검색창 자동완성으로 '테마 리스트업'
       GET https://finance.finup.co.kr/api/finance/search/auto-complete?searchText={검색어}&limit={n}
       → item.type == 30 이 '테마'(stockCode=null), keyword=테마명, keywordIdx=테마ID
       → 한글 음절/숫자/영문을 두루 검색해 부분일치(substring)로 전체 테마를 누적 열거
  2) 테마별 관련 종목 수집
       GET https://finance.finup.co.kr/api/radar/theme/relation-stocks?keywordIdx={id}
       → resultData[*] : keyword=종목명, stockCode=종목코드, description=편입사유
  3) keyword/short_code/stock_name/Description DataFrame 구성

* CORS 주의: Origin 헤더를 보내면 403(Invalid CORS request). same-origin GET을 모사해
  Origin 없이 User-Agent/Referer만 사용한다.
* 업데이트 주기: monthly. robots/이용약관 고려, 요청 간 sleep, 과도한 트래픽 금지(개인 분석용).
"""
from __future__ import annotations

import sys
import time
import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import requests

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from crawl_base import save_raw_data  # noqa: E402
sys.path.insert(0, str(_HERE.parent / "src"))
import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from utils_date import normalize_date_str  # noqa: E402

SOURCE = "finup"
BASE = "https://finance.finup.co.kr"
AUTOCOMPLETE_URL = BASE + "/api/finance/search/auto-complete"
RELATION_URL = BASE + "/api/radar/theme/relation-stocks?keywordIdx={kid}"

# Origin 미포함(CORS 403 회피)
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Referer": BASE + "/",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

# 자동완성 검색어: 한글 음절(자음14 × 모음5) + 숫자 + 영문 대문자
_KO = [
    "가", "나", "다", "라", "마", "바", "사", "아", "자", "차", "카", "타", "파", "하",
    "거", "너", "더", "러", "머", "버", "서", "어", "저", "처", "커", "터", "퍼", "허",
    "고", "노", "도", "로", "모", "보", "소", "오", "조", "초", "코", "토", "포", "호",
    "구", "누", "두", "루", "무", "부", "수", "우", "주", "추", "쿠", "투", "푸", "후",
    "기", "니", "디", "리", "미", "비", "시", "이", "지", "치", "키", "티", "피", "히",
]
_DIGITS = list("0123456789")
_ALPHA = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
SEARCH_TERMS = _KO + _DIGITS + _ALPHA

THEME_TYPE = 30   # 자동완성 item.type: 30=테마, 20=종목
STOCK_TYPE = 20


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
def _get_json(session: requests.Session, url: str, retries: int = 3, sleep_sec: float = 0.5,
              timeout: int = 12):
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        time.sleep(sleep_sec * attempt)
    return None


# ---------------------------------------------------------------------------
# 1) 자동완성으로 테마 열거
# ---------------------------------------------------------------------------
def get_autocomplete(session: requests.Session, term: str, limit: int = 100) -> List[dict]:
    url = f"{AUTOCOMPLETE_URL}?searchText={urllib.parse.quote(term)}&limit={limit}"
    j = _get_json(session, url)
    if not j:
        return []
    data = j.get("data") if isinstance(j, dict) else j
    return data if isinstance(data, list) else []


def collect_themes(session: requests.Session, terms: Optional[List[str]] = None,
                   limit: int = 100, sleep_sec: float = 0.4, logger=None) -> Dict[int, str]:
    """
    검색어들을 자동완성에 넣어 테마(type==30)를 {keywordIdx: keyword}로 누적 수집한다.
    """
    if logger is None:
        logger = get_logger("crawler")
    terms = terms or SEARCH_TERMS
    themes: Dict[int, str] = {}
    logger.info(f"[finup] 자동완성 테마 열거 시작: 검색어 {len(terms)}개")
    for i, term in enumerate(terms, start=1):
        for it in get_autocomplete(session, term, limit=limit):
            if it.get("type") == THEME_TYPE:
                kid = it.get("keywordIdx")
                kw = (it.get("keyword") or "").strip()
                if kid is not None and kw:
                    themes[int(kid)] = kw
        if i % 20 == 0:
            logger.info(f"   [finup] 검색 {i}/{len(terms)}, 누적 테마 {len(themes)}개")
        time.sleep(sleep_sec + float(np.random.uniform(0, 0.3)))
    logger.info(f"[finup] 테마 열거 완료: 고유 테마 {len(themes)}개")
    return themes


# ---------------------------------------------------------------------------
# 1-2) 테마 누적 레지스트리(역대 발견 테마 기록)
# ---------------------------------------------------------------------------
REGISTRY_COLUMNS = ["keywordIdx", "keyword", "first_seen", "last_seen", "seen_count"]


def load_registry() -> Dict[int, dict]:
    path = config.FINUP_THEME_REGISTRY
    if not Path(path).exists():
        return {}
    try:
        df = pd.read_excel(path)
    except Exception:
        return {}
    reg = {}
    for _, r in df.iterrows():
        try:
            kid = int(r["keywordIdx"])
        except (ValueError, TypeError, KeyError):
            continue
        reg[kid] = {
            "keywordIdx": kid, "keyword": str(r.get("keyword", "") or "").strip(),
            "first_seen": str(r.get("first_seen", "") or "").strip(),
            "last_seen": str(r.get("last_seen", "") or "").strip(),
            "seen_count": int(r.get("seen_count", 0) or 0),
        }
    return reg


def update_registry(themes: Dict[int, str], crawl_date: str, logger=None) -> None:
    reg = load_registry()
    new_cnt = 0
    for kid, kw in themes.items():
        if kid in reg:
            if kw:
                reg[kid]["keyword"] = kw
            reg[kid]["last_seen"] = crawl_date
            reg[kid]["seen_count"] = int(reg[kid].get("seen_count", 0)) + 1
        else:
            reg[kid] = {"keywordIdx": kid, "keyword": kw, "first_seen": crawl_date,
                        "last_seen": crawl_date, "seen_count": 1}
            new_cnt += 1
    df = pd.DataFrame([reg[k] for k in sorted(reg)], columns=REGISTRY_COLUMNS)
    Path(config.FINUP_THEME_REGISTRY).parent.mkdir(parents=True, exist_ok=True)
    df.to_excel(config.FINUP_THEME_REGISTRY, index=False, engine="openpyxl")
    if logger:
        logger.info(f"[finup] 레지스트리 갱신: 누적 {len(reg)}개(신규 {new_cnt}) "
                    f"-> {Path(config.FINUP_THEME_REGISTRY).name}")


# ---------------------------------------------------------------------------
# 2) 테마별 구성종목 (relation-stocks API)
#    주의: 종목명은 'keyword' 필드, 코드는 'stockCode', 설명은 'description'
# ---------------------------------------------------------------------------
def get_relation_stocks(session: requests.Session, keyword_idx: int,
                        retries: int = 2, timeout: int = 12) -> List[dict]:
    url = RELATION_URL.format(kid=keyword_idx)
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                j = r.json()
                if str(j.get("resultCode")) == "1000":
                    return j.get("resultData") or []
                return []
        except (requests.RequestException, ValueError):
            time.sleep(0.4 * attempt)
    return []


# ---------------------------------------------------------------------------
# 메인 크롤
# ---------------------------------------------------------------------------
def crawl_finup(crawl_date=None, search_terms: Optional[List[str]] = None, limit: int = 100,
                max_themes: Optional[int] = None, sleep_sec: float = 0.4,
                update_reg: bool = True, logger=None) -> pd.DataFrame:
    """
    Finup 테마-종목 raw data를 크롤링한다(자동완성 열거 방식).
    반환 컬럼(원본 양식 유지): keyword(테마명), short_code, stock_name, Description

    Parameters
    ----------
    search_terms : 자동완성 검색어 목록(기본: 한글음절+숫자+영문). 테스트 시 일부만.
    limit        : 자동완성 1회 결과 수 제한
    max_themes   : 종목 수집할 테마 수 제한(테스트용)
    update_reg   : 발견 테마를 레지스트리에 기록할지 여부
    """
    if logger is None:
        logger = get_logger("crawler")
    crawl_date = normalize_date_str(crawl_date)
    session = requests.Session()

    themes = collect_themes(session, search_terms, limit=limit, sleep_sec=sleep_sec, logger=logger)
    if not themes:
        logger.info("[finup] 열거된 테마가 없습니다. (네트워크/차단 확인)")
        return pd.DataFrame(columns=["keyword", "short_code", "stock_name", "Description"])

    if update_reg:
        try:
            update_registry(themes, crawl_date, logger=logger)
        except Exception as e:
            logger.info(f"   [경고] 레지스트리 갱신 실패(무시): {e}")

    items = list(themes.items())
    if max_themes is not None:
        items = items[:max_themes]

    rows = []
    for i, (kid, kw) in enumerate(items, start=1):
        for s in get_relation_stocks(session, kid):
            code = str(s.get("stockCode", "") or "").strip()
            name = str(s.get("keyword", "") or "").strip()   # relation-stocks에선 keyword=종목명
            desc = str(s.get("description", "") or "").strip()
            if not code and not name:
                continue
            rows.append({"keyword": kw, "short_code": code,
                         "stock_name": name, "Description": desc})
        if i % 30 == 0:
            logger.info(f"   [finup] 종목수집 {i}/{len(items)} 테마, 누적 {len(rows)}행")
        time.sleep(sleep_sec)

    df = pd.DataFrame(rows, columns=["keyword", "short_code", "stock_name", "Description"])
    df = df.drop_duplicates(subset=["keyword", "short_code"]).reset_index(drop=True)
    logger.info(f"[finup] 크롤 완료: 테마 {df['keyword'].nunique()}개, 행 {len(df)}, "
                f"종목 {df['short_code'].nunique()}개")
    return df


def main(crawl_date=None, limit=100, max_themes=None) -> Optional[Path]:
    logger = get_logger("crawler")
    df = crawl_finup(crawl_date, limit=limit, max_themes=max_themes, logger=logger)
    if df.empty:
        logger.info("[finup] 결과가 비어 저장을 건너뜁니다.")
        return None
    path = save_raw_data(df, SOURCE, crawl_date)
    print(f"[crawl_finup] raw 저장: {path} (rows={len(df)})")
    return path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Finup 테마 크롤러(자동완성 열거 방식)")
    p.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    p.add_argument("--limit", type=int, default=100, help="자동완성 1회 결과 수")
    p.add_argument("--max-themes", type=int, default=None, help="테마 수 제한(테스트)")
    a = p.parse_args()
    main(a.date, limit=a.limit, max_themes=a.max_themes)
