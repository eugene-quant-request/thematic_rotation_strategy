# -*- coding: utf-8 -*-
"""
crawl_alpha.py
==============
AlphaSquare 테마-종목 크롤러 (실제 구현).

대상: https://alphasquare.co.kr/home/stock-information?code=...&theme-id=...  (React SPA)
내부 API(역추적, 공개/익명 호출 가능):
  - 전체 테마:   GET https://api.alphasquare.co.kr/theme/v2/all-themes
        → 27개 대분류 × 테마(id, name, description, stock_count ...)  (총 ~451 테마)
  - 테마 종목:   GET https://api.alphasquare.co.kr/theme/v2/themes/{theme_id}/stocks
        → [{code, ko_name, market(kospi/kosdaq), ...}]

업데이트 주기: monthly
출력(raw) 컬럼: keyword(테마명), short_code(6자리), stock_name, Description(테마 설명)
robots/이용약관: 개인 분석용 저빈도 수집. 요청 간 sleep, 과도한 트래픽 금지.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd
import requests

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from crawl_base import save_raw_data  # noqa: E402
sys.path.insert(0, str(_HERE.parent / "src"))
from utils_io import get_logger  # noqa: E402

SOURCE = "alpha"
API = "https://api.alphasquare.co.kr"
ALL_THEMES_URL = API + "/theme/v2/all-themes"
THEME_STOCKS_URL = API + "/theme/v2/themes/{tid}/stocks"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Origin": "https://alphasquare.co.kr",
    "Referer": "https://alphasquare.co.kr/",
    "Accept": "application/json",
}


def _clean_desc(desc: str) -> str:
    """테마 설명 정리: 리터럴 '\\n'/개행/마크다운 기호를 공백으로, 다중공백 축소."""
    if not desc:
        return ""
    s = desc.replace("\\n", " ").replace("\n", " ")
    s = s.replace("💡", " ").replace("**", "").replace("*", "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _get_json(session: requests.Session, url: str, retries: int = 3, sleep_sec: float = 0.4,
              timeout: int = 15):
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        time.sleep(sleep_sec * attempt)
    return None


# ---------------------------------------------------------------------------
# 1) 전체 테마 목록
# ---------------------------------------------------------------------------
def get_all_themes(session: requests.Session, logger=None) -> List[Tuple[int, str, str]]:
    """
    전체 테마를 (theme_id, theme_name, description) 리스트로 반환.
    대분류(big theme) 아래 테마들을 평탄화한다.
    """
    data = _get_json(session, ALL_THEMES_URL)
    if not data or "data" not in data:
        raise RuntimeError("AlphaSquare all-themes 로드 실패(네트워크/차단 확인)")
    themes = []
    seen = set()
    for cat in data["data"]:
        for th in cat.get("themes", []):
            tid = th.get("id")
            name = (th.get("name") or "").strip()
            if tid is None or not name:
                continue
            tid = int(tid)
            if tid in seen:
                continue
            seen.add(tid)
            desc = _clean_desc(th.get("description") or "")
            themes.append((tid, name, desc))
    if logger:
        logger.info(f"[alpha] 전체 테마 {len(themes)}개 수집")
    return themes


# ---------------------------------------------------------------------------
# 2) 테마별 구성종목
# ---------------------------------------------------------------------------
def get_theme_stocks(session: requests.Session, theme_id: int) -> List[dict]:
    data = _get_json(session, THEME_STOCKS_URL.format(tid=theme_id))
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("data") or []
    return []


# ---------------------------------------------------------------------------
# 메인 크롤
# ---------------------------------------------------------------------------
def crawl_alpha(crawl_date=None, max_themes: Optional[int] = None,
                sleep_sec: float = 0.25, logger=None) -> pd.DataFrame:
    """
    AlphaSquare 테마-종목 raw data를 크롤링한다.
    반환 컬럼(원본 양식 유지): keyword, short_code, stock_name, Description
    Description 에는 테마 설명을 넣는다(테마 단위 설명).
    """
    if logger is None:
        logger = get_logger("crawler")
    session = requests.Session()

    themes = get_all_themes(session, logger=logger)
    if max_themes is not None:
        themes = themes[:max_themes]

    rows = []
    for i, (tid, name, desc) in enumerate(themes, start=1):
        stocks = get_theme_stocks(session, tid)
        for s in stocks:
            code = str(s.get("code", "")).strip()
            sname = str(s.get("ko_name") or s.get("cname") or "").strip()
            if not code and not sname:
                continue
            rows.append({
                "keyword": name,
                "short_code": code,
                "stock_name": sname,
                "Description": desc,
            })
        if i % 50 == 0:
            logger.info(f"   [alpha] 진행 {i}/{len(themes)} 테마, 누적 {len(rows)}행")
        time.sleep(sleep_sec)

    df = pd.DataFrame(rows, columns=["keyword", "short_code", "stock_name", "Description"])
    df = df.drop_duplicates(subset=["keyword", "short_code"]).reset_index(drop=True)
    logger.info(f"[alpha] 크롤 완료: 테마 {df['keyword'].nunique()}개, 행 {len(df)}, "
                f"종목 {df['short_code'].nunique()}개")
    return df


def main(crawl_date=None, max_themes=None) -> Path:
    logger = get_logger("crawler")
    df = crawl_alpha(crawl_date, max_themes=max_themes, logger=logger)
    if df.empty:
        logger.info("[alpha] 결과가 비어 저장을 건너뜁니다.")
        return None
    path = save_raw_data(df, SOURCE, crawl_date)
    print(f"[crawl_alpha] raw 저장: {path} (rows={len(df)})")
    return path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="AlphaSquare 테마 크롤러")
    p.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    p.add_argument("--max-themes", type=int, default=None, help="테마 수 제한(테스트)")
    a = p.parse_args()
    main(a.date, max_themes=a.max_themes)
