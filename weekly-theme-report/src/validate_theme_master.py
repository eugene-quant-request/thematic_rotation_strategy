# -*- coding: utf-8 -*-
"""
validate_theme_master.py
========================
raw / normalized / master 단계 검증을 수행하고,
결과를 멀티시트 엑셀 리포트로 저장한다.

  data/processed/validation/theme_master_validation_report_{YYYY-MM-DD}.xlsx
  시트: summary, raw_file_check, normalized_check, master_check,
        theme_coverage, review_required_rows
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                              # noqa: E402
from utils_date import normalize_date_str, make_dated_filename, now_iso  # noqa: E402
from utils_io import (read_table, find_column, load_yaml,  # noqa: E402
                      write_excel_sheets, get_logger)
from normalize_theme_source import load_column_mapping     # noqa: E402


# ---------------------------------------------------------------------------
# Raw validation
# ---------------------------------------------------------------------------
def raw_file_check(crawl_date: str, sources: Optional[List[str]] = None, logger=None) -> pd.DataFrame:
    """
    각 소스 raw 파일에 대해:
      파일 존재 / 빈 파일 / 필수 컬럼 매핑 가능 / theme_name·stock_name·stock_code 누락 수
    """
    if logger is None:
        logger = get_logger("validate")
    sources = sources or config.SOURCES
    col_mapping = load_column_mapping()
    rows = []

    for src in sources:
        rec = {
            "source": src, "raw_file": "", "exists": False, "empty": True,
            "rows": 0, "theme_name_col": "", "stock_name_col": "", "stock_code_col": "",
            "theme_name_missing": "", "stock_name_missing": "", "stock_code_missing": "",
            "status": "", "note": "",
        }
        folder = config.raw_dir_for(src)
        pattern = make_dated_filename(f"theme_list_{src}", crawl_date, suffix="raw", ext="xlsx")
        f = folder / pattern
        if not f.exists():
            # 날짜 무관 최신 raw 로 폴백 탐색
            cands = sorted(folder.glob(f"theme_list_{src}_*_raw.xlsx"),
                           key=lambda x: x.stat().st_mtime, reverse=True)
            f = cands[0] if cands else f
        rec["raw_file"] = f.name if f.exists() else pattern

        if not f.exists():
            rec["status"] = "MISSING"
            rec["note"] = "raw 파일 없음"
            rows.append(rec)
            continue
        rec["exists"] = True

        try:
            df = read_table(f, logger=logger)
        except Exception as e:
            rec["status"] = "READ_ERROR"
            rec["note"] = f"읽기 실패: {e}"
            rows.append(rec)
            continue

        rec["rows"] = len(df)
        rec["empty"] = df.empty
        if df.empty:
            rec["status"] = "EMPTY"
            rec["note"] = "빈 파일"
            rows.append(rec)
            continue

        smap = col_mapping.get(src, {})
        tcol = find_column(df, smap.get("theme_name", []))
        ncol = find_column(df, smap.get("stock_name", []))
        ccol = find_column(df, smap.get("stock_code", []))
        rec["theme_name_col"] = tcol or ""
        rec["stock_name_col"] = ncol or ""
        rec["stock_code_col"] = ccol or ""

        rec["theme_name_missing"] = int(df[tcol].isna().sum()) if tcol else "컬럼없음"
        rec["stock_name_missing"] = int(df[ncol].isna().sum()) if ncol else "컬럼없음"
        rec["stock_code_missing"] = int(df[ccol].isna().sum()) if ccol else "컬럼없음"

        problems = []
        if not tcol:
            problems.append("theme_name 매핑불가")
        if not ncol:
            problems.append("stock_name 매핑불가")
        if not ccol:
            problems.append("stock_code 매핑불가")
        rec["status"] = "OK" if not problems else "WARN"
        rec["note"] = "; ".join(problems)
        rows.append(rec)

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Normalized validation
# ---------------------------------------------------------------------------
def normalized_check(normalized_by_source: Dict[str, pd.DataFrame], logger=None) -> pd.DataFrame:
    """
    소스별 normalized 데이터 검증:
      UNKNOWN 테마수 / 코드 6자리 오류수 / 종목명 누락수 /
      (theme_id+code) 중복수 / source 누락수 / is_active 유효성
    """
    rows = []
    for src, df in normalized_by_source.items():
        if df is None or df.empty:
            rows.append({"source": src, "rows": 0, "status": "EMPTY", "note": "normalized 비어있음"})
            continue
        code = df["stock_code"].astype(str)
        code_len_err = int(((code != "") & (code.str.len() != 6)).sum())
        dup = int(df.duplicated(subset=["sub_theme_id", "stock_code"]).sum())
        is_active_ok = df["is_active"].astype(str).str.upper().isin(["TRUE", "FALSE"]).all()
        rows.append({
            "source": src,
            "rows": len(df),
            "unknown_theme": int((df["sub_theme_id"] == config.UNKNOWN_SUB_ID).sum()),
            "stock_code_len_error": code_len_err,
            "stock_code_missing": int((code == "").sum()),
            "stock_name_missing": int((df["stock_name"].astype(str).str.strip() == "").sum()),
            "dup_theme_code": dup,
            "source_missing": int((df["source"].astype(str).str.strip() == "").sum()),
            "is_active_valid": bool(is_active_ok),
            "status": "OK",
            "note": "",
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Master validation
# ---------------------------------------------------------------------------
def master_check(master: pd.DataFrame, logger=None) -> pd.DataFrame:
    """
    master 전체 지표:
      총 행수 / 테마수 / source_count==1 비중 / UNKNOWN 비중 /
      stock_code 누락 비중 / need_review 비중 / 평균 테마당 종목수
    """
    rows = []
    n = len(master)

    def pct(x):
        return round(100.0 * x / n, 2) if n else 0.0

    if n == 0:
        return pd.DataFrame([{"metric": "총 행수", "value": 0, "note": "master 비어있음"}])

    single = int((master["source_count"] == 1).sum())
    unknown = int((master["sub_theme_id"] == config.UNKNOWN_SUB_ID).sum())
    code_missing = int((master["stock_code"].astype(str).str.strip() == "").sum())
    need_review = int((master["need_review"].astype(str).str.upper() == "TRUE").sum())
    n_themes = master["sub_theme_id"].nunique()
    avg_stocks = round(n / n_themes, 2) if n_themes else 0

    rows = [
        {"metric": "총 행수(theme-stock)", "value": n, "note": ""},
        {"metric": "테마 수(고유)", "value": n_themes, "note": ""},
        {"metric": "테마당 평균 종목수", "value": avg_stocks, "note": ""},
        {"metric": "단일소스(source_count=1) 수", "value": single, "note": f"{pct(single)}%"},
        {"metric": "다중소스(source_count>=2) 수", "value": n - single, "note": f"{pct(n-single)}%"},
        {"metric": "UNKNOWN 테마 행수", "value": unknown, "note": f"{pct(unknown)}%"},
        {"metric": "stock_code 누락 행수", "value": code_missing, "note": f"{pct(code_missing)}%"},
        {"metric": "need_review=TRUE 행수", "value": need_review, "note": f"{pct(need_review)}%"},
    ]
    return pd.DataFrame(rows)


def theme_coverage_check(master: pd.DataFrame) -> pd.DataFrame:
    """테마별 구성종목 수 / 다중소스 종목 수 / 평균 source_count."""
    if master.empty:
        return pd.DataFrame()
    g = master.groupby(["macro_theme_id", "macro_theme_name_kr",
                        "sub_theme_id", "sub_theme_name_kr"])
    cov = g.agg(
        n_stocks=("stock_code", "size"),
        n_multi_source=("source_count", lambda s: int((s >= 2).sum())),
        avg_source_count=("source_count", lambda s: round(float(s.mean()), 2)),
        n_need_review=("need_review", lambda s: int((s.astype(str).str.upper() == "TRUE").sum())),
    ).reset_index().sort_values("n_stocks", ascending=False)
    return cov


def review_required_rows(master: pd.DataFrame, limit: int = 5000) -> pd.DataFrame:
    """need_review=TRUE 인 행을 추출(상한 limit)."""
    if master.empty:
        return pd.DataFrame(columns=config.MASTER_COLUMNS)
    rev = master[master["need_review"].astype(str).str.upper() == "TRUE"].copy()
    return rev.head(limit)


# ---------------------------------------------------------------------------
# 종합 리포트
# ---------------------------------------------------------------------------
def run_validation(
    crawl_date: str,
    master: pd.DataFrame,
    normalized_by_source: Dict[str, pd.DataFrame],
    coverage: Optional[pd.DataFrame] = None,
    sources: Optional[List[str]] = None,
    logger=None,
) -> Path:
    """전체 검증을 수행하고 리포트 엑셀을 저장한 뒤 경로를 반환한다."""
    if logger is None:
        logger = get_logger("validate")
    crawl_date = normalize_date_str(crawl_date)
    sources = sources or config.SOURCES

    logger.info("[validate] 검증 시작")
    raw_df = raw_file_check(crawl_date, sources, logger=logger)
    norm_df = normalized_check(normalized_by_source, logger=logger)
    mas_df = master_check(master, logger=logger)
    cov_df = coverage if (coverage is not None and not coverage.empty) else theme_coverage_check(master)
    rev_df = review_required_rows(master)

    summary = pd.DataFrame([
        {"항목": "검증일시", "값": now_iso()},
        {"항목": "crawl_date", "값": crawl_date},
        {"항목": "대상 소스", "값": ", ".join(sources)},
        {"항목": "raw 파일 OK 수", "값": int((raw_df["status"] == "OK").sum()) if not raw_df.empty else 0},
        {"항목": "raw 파일 문제 수", "값": int((raw_df["status"] != "OK").sum()) if not raw_df.empty else 0},
        {"항목": "master 행수", "값": len(master)},
        {"항목": "master 테마수", "값": int(master["sub_theme_id"].nunique()) if not master.empty else 0},
        {"항목": "need_review 행수", "값": int((master["need_review"].astype(str).str.upper() == "TRUE").sum()) if not master.empty else 0},
    ])

    sheets = {
        "summary": summary,
        "raw_file_check": raw_df,
        "normalized_check": norm_df,
        "master_check": mas_df,
        "theme_coverage": cov_df if cov_df is not None else pd.DataFrame(),
        "review_required_rows": rev_df,
    }

    out_name = make_dated_filename("theme_master_validation_report", crawl_date, suffix=None, ext="xlsx")
    out_path = config.VALIDATION_DIR / out_name
    write_excel_sheets(sheets, out_path)
    logger.info(f"[validate] 리포트 저장: {out_path.relative_to(config.PROJECT_ROOT)}")
    return out_path


if __name__ == "__main__":
    # 최신 master 파일을 읽어 단독 검증 실행
    import argparse
    from utils_io import latest_file

    parser = argparse.ArgumentParser(description="Theme Master 검증 리포트 생성")
    parser.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    args = parser.parse_args()
    log = get_logger("validate")
    date = normalize_date_str(args.date)

    mfile = config.MASTER_DIR / make_dated_filename("theme_master_normalized", date, suffix=None, ext="xlsx")
    if not mfile.exists():
        mfile = latest_file(config.MASTER_DIR, "theme_master_normalized_*.xlsx")
    if not mfile or not mfile.exists():
        print("[오류] master 파일을 찾을 수 없습니다. 먼저 파이프라인을 실행하세요.")
        sys.exit(1)

    master = read_table(mfile)
    # normalized 재로딩
    normalized_by_source = {}
    for s in config.SOURCES:
        nf = config.normalized_dir_for(s) / make_dated_filename(f"theme_{s}_normalized", date, suffix=None, ext="csv")
        if nf.exists():
            normalized_by_source[s] = read_table(nf)
    run_validation(date, master, normalized_by_source, logger=log)
