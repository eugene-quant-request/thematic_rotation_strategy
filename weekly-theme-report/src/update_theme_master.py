# -*- coding: utf-8 -*-
"""
update_theme_master.py
======================
raw -> normalized -> master 빌드의 재사용 가능한 핵심 함수 모음.

run_theme_master_pipeline.py 가 이 모듈의 함수들을 조합해 전체 파이프라인을
실행한다. 또한 이 파일 자체를 실행하면 "기존 raw 파일 기준으로 master를
갱신(update)"하는 동작을 수행한다.

소스별 try/except 로 한 소스가 실패해도 전체가 멈추지 않게 한다.
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                                       # noqa: E402
from utils_date import normalize_date_str, make_dated_filename     # noqa: E402
from utils_io import (read_table, write_table, get_logger,         # noqa: E402
                      latest_file, write_excel_sheets)
from normalize_theme_source import (normalize_source,              # noqa: E402
                                    load_column_mapping,
                                    load_theme_mapping,
                                    load_stock_code_mapping)
from merge_theme_sources import merge_normalized                   # noqa: E402
from validate_theme_master import run_validation                   # noqa: E402


# ---------------------------------------------------------------------------
# raw 파일 찾기
# ---------------------------------------------------------------------------
def find_raw_file(source: str, crawl_date: str) -> Optional[Path]:
    """
    해당 소스의 raw 파일을 찾는다.
    1순위: 정확한 날짜 파일, 2순위: 가장 최근 raw 파일.
    """
    folder = config.raw_dir_for(source)
    exact = folder / make_dated_filename(f"theme_list_{source}", crawl_date, suffix="raw", ext="xlsx")
    if exact.exists():
        return exact
    return latest_file(folder, f"theme_list_{source}_*_raw.xlsx")


# ---------------------------------------------------------------------------
# normalized 저장 (소스별 폴더 + 동일 날짜 병합)
# ---------------------------------------------------------------------------
def save_normalized(df: pd.DataFrame, source: str, crawl_date: str, logger=None) -> Dict[str, Path]:
    """
    normalized 결과를 data/processed/normalized/{source}/ 에 CSV로 저장한다.
    (처리 편의를 위해 단일 포맷 CSV만 사용. utf-8-sig 인코딩.)
    같은 source·같은 날짜 파일이 이미 있으면 읽어서 병합 후 중복 제거(같은 행은 하나로)한다.
    """
    crawl_date = normalize_date_str(crawl_date)
    out_dir = config.normalized_dir_for(source)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = f"theme_{source}_normalized"
    csv_path = out_dir / make_dated_filename(base, crawl_date, suffix=None, ext="csv")

    merged = df.fillna("").astype(str)
    if csv_path.exists():
        try:
            old = pd.read_csv(csv_path, dtype=str, keep_default_na=False)
            before = len(old)
            merged = pd.concat([old, merged], ignore_index=True)
            if logger:
                logger.info(f"   기존 동일날짜 normalized 병합: {csv_path.name} (기존 {before}행 + 신규 {len(df)}행)")
        except Exception as e:
            if logger:
                logger.info(f"   [경고] 기존 normalized 읽기 실패(덮어씀): {e}")

    # 식별 키 기준 중복 제거(최신 우선) + 표준 컬럼 정렬
    keys = [k for k in config.NORMALIZED_DEDUP_KEYS if k in merged.columns]
    if keys:
        merged = merged.drop_duplicates(subset=keys, keep="last")
    merged = merged.reindex(columns=config.STANDARD_COLUMNS).reset_index(drop=True)

    write_table(merged, csv_path)  # CSV 단일 포맷
    if logger:
        logger.info(f"   normalized 저장: {source}/{csv_path.name} (총 {len(merged)}행)")
    return {"csv": csv_path, "rows": len(merged), "df": merged}


# ---------------------------------------------------------------------------
# 소스별 normalize + 저장
# ---------------------------------------------------------------------------
def normalize_sources(
    crawl_date: str,
    sources: Optional[List[str]] = None,
    logger=None,
) -> Dict[str, pd.DataFrame]:
    """
    각 소스 raw 파일을 normalize 하고 normalized csv/xlsx 로 저장한다.
    소스별 try/except 적용. 결과 dict 반환(빈 소스는 빈 df).
    """
    if logger is None:
        logger = get_logger("update")
    crawl_date = normalize_date_str(crawl_date)
    sources = sources or config.SOURCES

    # 매핑 리소스 1회 로딩(성능)
    col_mapping = load_column_mapping()
    theme_lookup = load_theme_mapping()
    code_lookup = load_stock_code_mapping()

    result: Dict[str, pd.DataFrame] = {}

    for src in sources:
        logger.info(f"[normalize] 소스 처리: {src}")
        try:
            raw_path = find_raw_file(src, crawl_date)
            if raw_path is None or not raw_path.exists():
                logger.info(f"   [건너뜀] '{src}' raw 파일이 없습니다. (크롤링 또는 ingest 필요)")
                result[src] = pd.DataFrame(columns=config.STANDARD_COLUMNS)
                continue

            df_raw = read_table(raw_path, logger=logger)
            df_norm = normalize_source(
                df_raw, src, crawl_date,
                column_mapping=col_mapping,
                theme_lookup=theme_lookup,
                code_lookup=code_lookup,
                logger=logger,
            )

            # 저장 (소스별 폴더 + 동일 날짜 병합) -> 병합 결과를 master 입력으로 사용
            saved = save_normalized(df_norm, src, crawl_date, logger=logger)
            result[src] = saved["df"]
        except Exception as e:
            logger.info(f"   [오류] '{src}' normalize 실패: {e}")
            logger.info(traceback.format_exc())
            result[src] = pd.DataFrame(columns=config.STANDARD_COLUMNS)

    return result


# ---------------------------------------------------------------------------
# master 빌드 + 저장
# ---------------------------------------------------------------------------
def build_and_save_master(
    crawl_date: str,
    normalized_by_source: Dict[str, pd.DataFrame],
    logger=None,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Path]]:
    """
    normalized dict 를 merge 하여 master / coverage 를 만들고 저장한다.
    반환: (master_df, coverage_df, {paths})
    """
    if logger is None:
        logger = get_logger("update")
    crawl_date = normalize_date_str(crawl_date)

    frames = list(normalized_by_source.values())
    master, coverage = merge_normalized(frames, crawl_date, logger=logger)

    paths: Dict[str, Path] = {}
    # master csv / xlsx
    m_csv = config.MASTER_DIR / make_dated_filename("theme_master_normalized", crawl_date, suffix=None, ext="csv")
    m_xlsx = config.MASTER_DIR / make_dated_filename("theme_master_normalized", crawl_date, suffix=None, ext="xlsx")
    write_table(master, m_csv)
    write_table(master, m_xlsx)
    paths["master_csv"] = m_csv
    paths["master_xlsx"] = m_xlsx

    # coverage xlsx
    cov_path = config.MASTER_DIR / make_dated_filename("theme_source_coverage", crawl_date, suffix=None, ext="xlsx")
    write_excel_sheets({"theme_source_coverage": coverage if coverage is not None else pd.DataFrame()}, cov_path)
    paths["coverage_xlsx"] = cov_path

    logger.info(f"[master] 저장 완료: {m_csv.name}, {m_xlsx.name}, {cov_path.name}")
    return master, coverage, paths


# ---------------------------------------------------------------------------
# update 엔트리: 기존 raw -> normalized -> master -> validation
# ---------------------------------------------------------------------------
def update_theme_master(
    crawl_date: Optional[str] = None,
    sources: Optional[List[str]] = None,
    run_validation_step: bool = True,
    logger=None,
) -> dict:
    """
    이미 존재하는 raw 파일을 기준으로 normalized/master/validation 를 재생성한다.
    (= --use-existing-raw 와 동일 동작)
    """
    if logger is None:
        logger = get_logger("update")
    crawl_date = normalize_date_str(crawl_date)
    sources = sources or config.SOURCES
    config.ensure_dirs()

    logger.info(f"[update] 시작 (crawl_date={crawl_date}, sources={sources})")
    normalized = normalize_sources(crawl_date, sources, logger=logger)
    master, coverage, paths = build_and_save_master(crawl_date, normalized, logger=logger)

    report_path = None
    if run_validation_step:
        report_path = run_validation(crawl_date, master, normalized, coverage, sources, logger=logger)

    return {
        "crawl_date": crawl_date,
        "master": master,
        "coverage": coverage,
        "paths": paths,
        "validation_report": report_path,
        "normalized_counts": {s: len(df) for s, df in normalized.items()},
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="기존 raw 기준 Theme Master 갱신")
    parser.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    parser.add_argument("--sources", nargs="*", default=None, help="대상 소스(기본 전체)")
    parser.add_argument("--no-validate", action="store_true", help="검증 단계 생략")
    args = parser.parse_args()

    log = get_logger("update")
    out = update_theme_master(
        crawl_date=args.date,
        sources=args.sources,
        run_validation_step=not args.no_validate,
        logger=log,
    )
    print("\n=== update 완료 ===")
    print("master rows:", len(out["master"]))
    for k, v in out["paths"].items():
        print(f"  {k}: {v}")
    if out["validation_report"]:
        print(f"  validation_report: {out['validation_report']}")
