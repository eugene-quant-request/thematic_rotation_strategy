# -*- coding: utf-8 -*-
"""
build_theme_total.py
====================
테마명 표준화(임의 매핑) 없이, 원본 테마명(keyword)을 그대로 보존한 채
여러 소스의 테마-종목을 합쳐서 `theme_list_total` 형태로 출력한다.

출력 형태(= assets/theme_list_total.xlsx 와 동일):
    keyword | short_code | stock_name | Description | ALP | NAVER | FINUP | ETF

  - keyword     : 원본 소스의 테마명 (표준화/통합하지 않음 → 테마 합치기는 사용자가 직접)
  - short_code  : 'A' + 6자리 종목코드 (예: A000660)
  - stock_name  : 종목명
  - Description : 종목 설명 (소스 중 가장 풍부한 것 1개 선택)
  - ALP/NAVER/FINUP/ETF : 각 소스에서 (keyword, short_code) 가 등장한 횟수(count)

중복 기준: (keyword, short_code) 완전일치. 같은 원본 테마명이 여러 소스에 있으면
한 행으로 합쳐지고 해당 소스 컬럼 카운트가 올라간다.

결과 저장: weekly-theme-report/output/theme_list_total_{YYYY-MM-DD}.xlsx
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                                  # noqa: E402
from utils_date import normalize_date_str, make_dated_filename  # noqa: E402
from utils_io import read_table, find_column, get_logger, latest_file  # noqa: E402
from normalize_theme_source import load_column_mapping, standardize_stock_code  # noqa: E402

# 소스 키 -> theme_list_total 의 소스 컬럼명, 그리고 출력 컬럼 순서
# (assets/theme_list_total.xlsx 의 ALP, NAVER, FINUP, ETF + FNGUIDE 추가)
SOURCE_TO_COLUMN: Dict[str, str] = {
    "alpha": "ALP",
    "naver": "NAVER",
    "finup": "FINUP",
    "etf": "ETF",
    "fnguide": "FNGUIDE",
}
TOTAL_SOURCES_DEFAULT: List[str] = ["alpha", "naver", "finup", "etf", "fnguide"]
SOURCE_COLUMN_ORDER: List[str] = ["ALP", "NAVER", "FINUP", "ETF", "FNGUIDE"]

OUTPUT_COLUMNS = ["keyword", "short_code", "stock_name", "Description"] + SOURCE_COLUMN_ORDER


def _to_short_code_a(value: object) -> str:
    """종목코드를 'A' + 6자리 형태로 변환. 코드 없으면 빈 문자열."""
    code, _note = standardize_stock_code(value)
    if not code:
        return ""
    return "A" + code


def _is_blank(v: object) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and pd.isna(v):
        return True
    return str(v).strip() == "" or str(v).strip().lower() in ("nan", "none")


def _find_raw(source: str, crawl_date: str) -> Optional[Path]:
    """해당 소스 raw 파일(정확 날짜 우선, 없으면 최신)을 찾는다."""
    folder = config.raw_dir_for(source)
    exact = folder / make_dated_filename(f"theme_list_{source}", crawl_date, suffix="raw", ext="xlsx")
    if exact.exists():
        return exact
    return latest_file(folder, f"theme_list_{source}_*_raw.xlsx")


def _load_source_long(source: str, crawl_date: str, col_map: dict, logger) -> pd.DataFrame:
    """
    한 소스 raw를 [keyword, short_code, stock_name, Description, __source] long 포맷으로 로드.
    테마명 표준화는 하지 않는다(원본 keyword 보존).
    """
    raw_path = _find_raw(source, crawl_date)
    if raw_path is None or not raw_path.exists():
        logger.info(f"   [건너뜀] '{source}' raw 파일 없음")
        return pd.DataFrame(columns=["keyword", "short_code", "stock_name", "Description", "__source"])

    df = read_table(raw_path, logger=logger)
    smap = col_map.get(source, {})
    kcol = find_column(df, smap.get("theme_name", []))
    ccol = find_column(df, smap.get("stock_code", []))
    ncol = find_column(df, smap.get("stock_name", []))
    dcol = find_column(df, smap.get("description", []))

    if kcol is None:
        logger.info(f"   [경고] '{source}' theme_name(keyword) 컬럼을 찾지 못해 건너뜀")
        return pd.DataFrame(columns=["keyword", "short_code", "stock_name", "Description", "__source"])

    out = pd.DataFrame()
    out["keyword"] = df[kcol].apply(lambda v: "" if _is_blank(v) else str(v).strip())
    out["short_code"] = df[ccol].apply(_to_short_code_a) if ccol else ""
    out["stock_name"] = df[ncol].apply(lambda v: "" if _is_blank(v) else str(v).strip()) if ncol else ""
    out["Description"] = df[dcol].apply(lambda v: "" if _is_blank(v) else str(v).strip()) if dcol else ""
    out["__source"] = source

    # 테마명 비어있는 행 제거
    out = out[out["keyword"] != ""].reset_index(drop=True)
    logger.info(f"   {source}: rows={len(out)} (keyword={kcol}, code={ccol}, name={ncol}, desc={dcol})")
    return out


def _pick_longest(series: pd.Series) -> str:
    best = ""
    for v in series:
        s = "" if v is None else str(v).strip()
        if s and s.lower() not in ("nan", "none") and len(s) > len(best):
            best = s
    return best


def _first_nonempty(series: pd.Series) -> str:
    for v in series:
        s = "" if v is None else str(v).strip()
        if s and s.lower() not in ("nan", "none"):
            return s
    return ""


def build_theme_total(
    crawl_date: Optional[str] = None,
    sources: Optional[List[str]] = None,
    save: bool = True,
    logger=None,
) -> pd.DataFrame:
    """
    원본 테마명 보존 + (keyword, short_code) 기준 통합 -> theme_list_total 형태 DataFrame 생성.
    save=True 이면 output/theme_list_total_{date}.xlsx 로 저장.
    """
    if logger is None:
        logger = get_logger("theme_total")
    crawl_date = normalize_date_str(crawl_date)
    sources = sources or TOTAL_SOURCES_DEFAULT
    config.ensure_dirs()

    col_map = load_column_mapping()

    logger.info(f"[theme_total] 소스 로드 (테마명 표준화 없음) | sources={sources}")
    frames = [_load_source_long(s, crawl_date, col_map, logger) for s in sources]
    frames = [f for f in frames if not f.empty]

    if not frames:
        logger.info("[theme_total] 사용할 데이터가 없습니다. 빈 결과 반환.")
        empty = pd.DataFrame(columns=OUTPUT_COLUMNS)
        if save:
            _save(empty, crawl_date, logger)
        return empty

    long = pd.concat(frames, ignore_index=True)

    # 소스별 카운트 피벗: (keyword, short_code) x source
    counts = (
        long.groupby(["keyword", "short_code", "__source"]).size()
        .unstack(fill_value=0)
    )
    # 소스 컬럼 -> total 컬럼명으로 변경 + 순서/누락 보정
    rename = {s: SOURCE_TO_COLUMN[s] for s in SOURCE_TO_COLUMN if s in counts.columns}
    counts = counts.rename(columns=rename)
    for col in SOURCE_COLUMN_ORDER:
        if col not in counts.columns:
            counts[col] = 0
    counts = counts[SOURCE_COLUMN_ORDER].astype(int)

    # 종목명/설명 대표값
    meta = (
        long.groupby(["keyword", "short_code"])
        .agg(stock_name=("stock_name", _first_nonempty),
             Description=("Description", _pick_longest))
    )

    total = meta.join(counts, how="left").reset_index()
    total = total[OUTPUT_COLUMNS]

    # 정렬: keyword -> short_code
    total = total.sort_values(["keyword", "short_code"]).reset_index(drop=True)

    n_multi = int((total[SOURCE_COLUMN_ORDER].gt(0).sum(axis=1) >= 2).sum())
    logger.info(f"[theme_total] 완료: rows={len(total)}, unique_keyword={total['keyword'].nunique()}, "
                f"다중소스(2개 이상)={n_multi}")

    if save:
        _save(total, crawl_date, logger)
    return total


def _save(df: pd.DataFrame, crawl_date: str, logger) -> Path:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    fname = make_dated_filename("theme_list_total", crawl_date, suffix=None, ext="xlsx")
    out_path = config.OUTPUT_DIR / fname
    df.to_excel(out_path, index=False, engine="openpyxl")
    logger.info(f"[theme_total] 저장: {out_path}")
    return out_path


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="theme_list_total 형태 통합본 생성(테마명 표준화 없음)")
    p.add_argument("--date", default=None, help="기준일(YYYY-MM-DD). 없으면 오늘")
    p.add_argument("--sources", nargs="*", default=None,
                   help="대상 소스(기본: alpha naver finup etf)")
    args = p.parse_args()

    log = get_logger("theme_total")
    df = build_theme_total(crawl_date=args.date, sources=args.sources, save=True, logger=log)
    print("\n=== 미리보기(상위 10행) ===")
    with pd.option_context("display.width", 240, "display.max_columns", 20, "display.max_colwidth", 30):
        print(df.head(10).to_string(index=False))
