# -*- coding: utf-8 -*-
"""
db/ingest_news.py
=================
Theme Master의 표준테마(UNKNOWN 제외) × 네이버 뉴스 검색 API → DB(news_articles, theme_news) 적재.

흐름:
  1) 최신 Theme Master에서 표준테마 목록 추출 (theme_id, theme_name_kr)
  2) (theme_id, query=theme_name_kr) 페어 생성 — 향후 별칭 추가 가능
  3) NaverNewsClient 로 테마별 최신 뉴스 수집 (sort=date)
  4) news_articles UPSERT (url_hash PK) → 중복 자연 제거
  5) theme_news UPSERT (theme_id, url_hash) — 한 기사가 여러 테마에 걸칠 수 있음
  6) ingest_log 기록

증분: 'since' 지정 시 그 날짜 이후 게재된 기사만 적재. 미지정 시 API 결과 전체 적재.
재실행 안전: 같은 url_hash/theme_id 들어오면 UPSERT로 덮어쓰기.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
PROJECT_ROOT = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(PROJECT_ROOT / "crawler") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "crawler"))

import config  # noqa: E402
from utils_io import get_logger, latest_file  # noqa: E402
from db.db_utils import get_conn, upsert_df, log_ingest  # noqa: E402
from crawl_naver_news import NaverNewsClient, crawl_themes  # noqa: E402


# ---------------------------------------------------------------------------
# 테마 쿼리 목록
# ---------------------------------------------------------------------------
def load_theme_queries(master_path: Optional[Path] = None, logger=None
                       ) -> List[Tuple[str, str]]:
    """
    최신 Theme Master에서 (theme_id, theme_name_kr) 페어 추출.
    UNKNOWN 제외. theme_name_kr 비어있으면 theme_id로 폴백.
    """
    if logger is None:
        logger = get_logger("ingest_news")
    if master_path is None:
        master_path = latest_file(config.MASTER_DIR, "theme_master_normalized_*.csv") \
                      or latest_file(config.MASTER_DIR, "theme_master_normalized_*.xlsx")
    if master_path is None:
        raise FileNotFoundError("Theme Master 파일을 찾을 수 없습니다.")
    logger.info(f"[ingest_news] Theme Master: {master_path.name}")
    if master_path.suffix.lower() == ".csv":
        m = pd.read_csv(master_path, dtype=str, keep_default_na=False)
    else:
        m = pd.read_excel(master_path, dtype=str)

    # 신 스키마(sub_theme_id) 우선, 구 스키마(standard_theme_id) fallback
    sub_col  = "sub_theme_id"  if "sub_theme_id" in m.columns  else "standard_theme_id"
    name_col = "sub_theme_name_kr" if "sub_theme_name_kr" in m.columns else "standard_theme_name_kr"
    m = m[m[sub_col].astype(str) != config.UNKNOWN_SUB_ID]
    pairs = (m[[sub_col, name_col]]
             .drop_duplicates()
             .rename(columns={sub_col: "theme_id", name_col: "theme_name_kr"}))
    pairs["query"] = pairs["theme_name_kr"].where(
        pairs["theme_name_kr"].str.strip() != "", pairs["theme_id"])
    out = [(r["theme_id"], r["query"]) for _, r in pairs.iterrows()]
    logger.info(f"[ingest_news] 대상 sub-theme {len(out)}개")
    return out


# ---------------------------------------------------------------------------
# 적재
# ---------------------------------------------------------------------------
def ingest_news(master_path: Optional[Path] = None,
                themes: Optional[List[str]] = None,
                display: int = config.NAVER_NEWS_DISPLAY,
                max_pages: int = config.NAVER_NEWS_MAX_PAGES,
                since: Optional[str] = None,
                logger=None) -> dict:
    """
    Parameters
    ----------
    themes     : 특정 theme_id만 처리(테스트용). None이면 전체.
    display    : API 1회 호출 결과 수(1~100)
    max_pages  : 테마당 페이지 수 (display×pages 만큼 수집)
    since      : ISO date 'YYYY-MM-DD'. 이전 게재 기사 제외.
    """
    if logger is None:
        logger = get_logger("ingest_news")

    queries = load_theme_queries(master_path, logger=logger)
    if themes:
        queries = [(t, q) for (t, q) in queries if t in set(themes)]
        logger.info(f"[ingest_news] 필터된 테마: {len(queries)}개")

    if not queries:
        logger.info("[ingest_news] 처리할 테마가 없습니다.")
        return {"news_added": 0, "theme_news_added": 0}

    # 크롤러 호출(자격증명은 .env에서 자동 로드)
    client = NaverNewsClient(logger=logger)
    result = crawl_themes(queries, client=client, display=display,
                          max_pages=max_pages, sort="date", logger=logger)
    by_theme = result["articles"]
    by_meta = result["meta"]

    # 1) news_articles: 모든 테마 결과를 url_hash 기준으로 unique 합치기
    all_items = {}
    for theme_id, items in by_theme.items():
        for it in items:
            all_items.setdefault(it.url_hash, it)
    if since:
        cutoff = pd.to_datetime(since).date()
        all_items = {k: v for k, v in all_items.items()
                     if v.pub_date and pd.to_datetime(v.pub_date).date() >= cutoff}

    if not all_items:
        logger.info("[ingest_news] 적재할 기사가 없습니다.")
        return {"news_added": 0, "theme_news_added": 0}

    df_news = pd.DataFrame([it.as_dict() for it in all_items.values()])
    df_news["pub_date"] = pd.to_datetime(df_news["pub_date"], errors="coerce").dt.date
    df_news["pub_datetime"] = pd.to_datetime(df_news["pub_datetime"], errors="coerce", utc=True)

    # 2) theme_news: (theme_id, url_hash, query, rank)
    tn_rows = []
    valid_hashes = set(all_items.keys())
    for theme_id, metas in by_meta.items():
        for url_hash, query, rank in metas:
            if url_hash in valid_hashes:
                tn_rows.append({"theme_id": theme_id, "url_hash": url_hash,
                                "query_keyword": query, "rank_in_query": int(rank)})
    df_tn = pd.DataFrame(tn_rows).drop_duplicates(subset=["theme_id", "url_hash"])

    with get_conn() as conn:
        s1 = upsert_df(conn, "news_articles", df_news, pk=["url_hash"])
        s2 = upsert_df(conn, "theme_news", df_tn, pk=["theme_id", "url_hash"])
        log_ingest(conn, "news_articles", "naver_news_api", s1,
                   note=f"themes={len(queries)} calls={result['calls']}")
        log_ingest(conn, "theme_news", "naver_news_api", s2,
                   note=f"themes={len(queries)}")

    logger.info(f"[ingest_news] 완료: 기사 신규 {s1['rows_added']:,} / 갱신 {s1['rows_replaced']:,} | "
                f"테마매핑 신규 {s2['rows_added']:,} / 갱신 {s2['rows_replaced']:,} | "
                f"API 호출 {result['calls']}회")
    return {"news_added": s1["rows_added"], "theme_news_added": s2["rows_added"],
            "api_calls": result["calls"]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Theme Master × Naver News → DB 적재")
    p.add_argument("--master", default=None, help="Theme Master 파일(미지정 시 최신)")
    p.add_argument("--themes", nargs="*", default=None, help="특정 theme_id만 (예: HBM OBESITY)")
    p.add_argument("--display", type=int, default=config.NAVER_NEWS_DISPLAY, help="1~100")
    p.add_argument("--pages", type=int, default=config.NAVER_NEWS_MAX_PAGES,
                   help="테마당 페이지 수(최대 10)")
    p.add_argument("--days", type=int, default=None, help="오늘로부터 N일 이내 기사만 적재")
    args = p.parse_args()

    log = get_logger("ingest_news")
    since = (date.today() - timedelta(days=args.days)).isoformat() if args.days else None
    ingest_news(master_path=Path(args.master) if args.master else None,
                themes=args.themes, display=args.display, max_pages=args.pages,
                since=since, logger=log)
