# -*- coding: utf-8 -*-
"""
validate_crawl.py
=================
크롤 결과 자동검증.

크롤러(alpha/finup/naver)가 생성한 raw 파일을 대상으로:
  1) 품질 체크 : 파일 존재/비어있음, 스키마(keyword/short_code/stock_name),
                 행수·테마수·종목수, 종목명 누락, 종목코드 형식오류, (테마,종목) 중복
  2) 전회 대비 diff : 직전(이전 날짜) raw와 비교해 테마/종목 증감, 신규/이탈 목록,
                 행수 변화율
  3) 이상 탐지 : 빈 결과/스키마 누락 -> FAIL, 급감(임계값 초과)·누락과다 -> WARN

결과 리포트:
  data/processed/validation/crawl_validation_report_{YYYY-MM-DD}.xlsx
  시트: summary, quality_check, diff_summary, diff_detail, anomalies
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                                       # noqa: E402
from utils_date import normalize_date_str, make_dated_filename, now_iso  # noqa: E402
from utils_io import (read_table, find_column, load_yaml,           # noqa: E402
                      write_excel_sheets, get_logger)
from normalize_theme_source import load_column_mapping, standardize_stock_code  # noqa: E402

_DATE_RE = re.compile(r"_(\d{4}-\d{2}-\d{2})_raw\.xlsx$")


# ---------------------------------------------------------------------------
# raw 파일 탐색 (현재 / 직전)
# ---------------------------------------------------------------------------
def list_dated_raws(source: str) -> List[Tuple[str, Path]]:
    """해당 소스의 (날짜, 경로) 리스트를 날짜 오름차순으로 반환."""
    folder = config.raw_dir_for(source)
    out = []
    if folder.exists():
        for p in folder.glob(f"theme_list_{source}_*_raw.xlsx"):
            m = _DATE_RE.search(p.name)
            if m:
                out.append((m.group(1), p))
    return sorted(out, key=lambda x: x[0])


def find_current_previous(source: str, crawl_date: str) -> Tuple[Optional[Path], Optional[str], Optional[Path], Optional[str]]:
    """
    (current_path, current_date, prev_path, prev_date) 반환.
    current = crawl_date 정확 일치(없으면 crawl_date 이하 최신).
    prev    = current 날짜보다 이전 중 최신.
    """
    raws = list_dated_raws(source)
    if not raws:
        return None, None, None, None
    cur = None
    for d, p in raws:
        if d == crawl_date:
            cur = (d, p)
            break
    if cur is None:
        le = [(d, p) for d, p in raws if d <= crawl_date]
        cur = le[-1] if le else raws[-1]
    cur_date, cur_path = cur
    prev = [(d, p) for d, p in raws if d < cur_date]
    if prev:
        prev_date, prev_path = prev[-1]
    else:
        prev_date, prev_path = None, None
    return cur_path, cur_date, prev_path, prev_date


# ---------------------------------------------------------------------------
# raw 로드 + 핵심 컬럼 추출
# ---------------------------------------------------------------------------
def _load_keyed(source: str, path: Path, col_map: dict) -> Optional[pd.DataFrame]:
    """raw를 읽어 [theme, code, name] 표준 3컬럼으로 정리. 스키마 불충족 시 None."""
    df = read_table(path)
    if df is None or df.empty:
        return pd.DataFrame(columns=["theme", "code", "name"])
    smap = col_map.get(source, {})
    tcol = find_column(df, smap.get("theme_name", []))
    ccol = find_column(df, smap.get("stock_code", []))
    ncol = find_column(df, smap.get("stock_name", []))
    if tcol is None:
        return None  # 필수 스키마(theme) 없음
    out = pd.DataFrame()
    out["theme"] = df[tcol].astype(str).str.strip()
    out["code"] = df[ccol].apply(lambda v: standardize_stock_code(v)[0]) if ccol else ""
    out["name"] = df[ncol].astype(str).str.strip() if ncol else ""
    out = out[out["theme"] != ""].reset_index(drop=True)
    return out


# ---------------------------------------------------------------------------
# 품질 체크
# ---------------------------------------------------------------------------
def quality_check_one(source: str, crawl_date: str, col_map: dict) -> dict:
    cur_path, cur_date, prev_path, prev_date = find_current_previous(source, crawl_date)
    rec = {
        "source": source, "crawl_date": crawl_date, "raw_date": cur_date or "",
        "raw_file": cur_path.name if cur_path else "", "exists": bool(cur_path),
        "rows": 0, "n_themes": 0, "n_stocks": 0,
        "missing_name": 0, "missing_code": 0, "bad_code": 0, "dup_theme_stock": 0,
        "status": "", "note": "",
    }
    if cur_path is None:
        rec["status"] = "FAIL"
        rec["note"] = "raw 파일 없음(크롤 실패 가능)"
        return rec

    keyed = _load_keyed(source, cur_path, col_map)
    if keyed is None:
        rec["status"] = "FAIL"
        rec["note"] = "필수 스키마(theme) 매핑 불가"
        return rec

    n = len(keyed)
    rec["rows"] = n
    rec["n_themes"] = int(keyed["theme"].nunique())
    rec["n_stocks"] = int(keyed.loc[keyed["code"] != "", "code"].nunique())
    rec["missing_name"] = int((keyed["name"].astype(str).str.strip() == "").sum())
    rec["missing_code"] = int((keyed["code"].astype(str).str.strip() == "").sum())
    rec["bad_code"] = int(((keyed["code"] != "") & (keyed["code"].str.len() != 6)).sum())
    rec["dup_theme_stock"] = int(keyed.duplicated(subset=["theme", "code"]).sum())

    problems = []
    if n < config.CRAWL_MIN_ROWS:
        rec["status"] = "FAIL"
        rec["note"] = "빈 결과"
        return rec
    if n and rec["missing_name"] / n > config.CRAWL_MISSING_NAME_WARN_RATIO:
        problems.append(f"종목명 누락 과다({rec['missing_name']}/{n})")
    if n and rec["bad_code"] / n > config.CRAWL_BADCODE_WARN_RATIO:
        problems.append(f"코드 형식오류 과다({rec['bad_code']}/{n})")
    rec["status"] = "OK" if not problems else "WARN"
    rec["note"] = "; ".join(problems)
    return rec


# ---------------------------------------------------------------------------
# 전회 대비 diff
# ---------------------------------------------------------------------------
def diff_one(source: str, crawl_date: str, col_map: dict) -> Tuple[dict, dict]:
    """(diff_summary_row, diff_detail_row) 반환."""
    cur_path, cur_date, prev_path, prev_date = find_current_previous(source, crawl_date)
    summ = {
        "source": source, "curr_date": cur_date or "", "prev_date": prev_date or "",
        "themes_prev": 0, "themes_curr": 0, "themes_added": 0, "themes_removed": 0,
        "stocks_prev": 0, "stocks_curr": 0, "stocks_added": 0, "stocks_removed": 0,
        "rows_prev": 0, "rows_curr": 0, "rows_change_pct": "",
        "note": "",
    }
    detail = {"source": source, "themes_added_list": "", "themes_removed_list": ""}

    if cur_path is None:
        summ["note"] = "현재 raw 없음"
        return summ, detail
    cur = _load_keyed(source, cur_path, col_map)
    if cur is None:
        summ["note"] = "현재 raw 스키마 불가"
        return summ, detail

    cur_themes = set(cur["theme"].unique())
    cur_stocks = set(cur.loc[cur["code"] != "", "code"].unique())
    summ["themes_curr"] = len(cur_themes)
    summ["stocks_curr"] = len(cur_stocks)
    summ["rows_curr"] = len(cur)

    if prev_path is None:
        summ["note"] = "이전 raw 없음(최초 수집) - 비교 생략"
        return summ, detail

    prev = _load_keyed(source, prev_path, col_map)
    if prev is None:
        summ["note"] = "이전 raw 스키마 불가"
        return summ, detail

    prev_themes = set(prev["theme"].unique())
    prev_stocks = set(prev.loc[prev["code"] != "", "code"].unique())
    summ["themes_prev"] = len(prev_themes)
    summ["stocks_prev"] = len(prev_stocks)
    summ["rows_prev"] = len(prev)

    added_t = sorted(cur_themes - prev_themes)
    removed_t = sorted(prev_themes - cur_themes)
    summ["themes_added"] = len(added_t)
    summ["themes_removed"] = len(removed_t)
    summ["stocks_added"] = len(cur_stocks - prev_stocks)
    summ["stocks_removed"] = len(prev_stocks - cur_stocks)
    if summ["rows_prev"]:
        summ["rows_change_pct"] = round(100.0 * (summ["rows_curr"] - summ["rows_prev"]) / summ["rows_prev"], 1)

    detail["themes_added_list"] = ", ".join(added_t[:200])
    detail["themes_removed_list"] = ", ".join(removed_t[:200])
    return summ, detail


# ---------------------------------------------------------------------------
# 이상 탐지
# ---------------------------------------------------------------------------
def detect_anomalies(quality_rows: List[dict], diff_rows: List[dict]) -> List[dict]:
    anomalies = []
    diff_by_src = {d["source"]: d for d in diff_rows}

    for q in quality_rows:
        src = q["source"]
        if q["status"] == "FAIL":
            anomalies.append({"source": src, "severity": "FAIL",
                              "metric": "quality", "message": q["note"] or "치명적 품질 문제"})
            continue
        if q["status"] == "WARN" and q["note"]:
            anomalies.append({"source": src, "severity": "WARN",
                              "metric": "quality", "message": q["note"]})
        # 전회 대비 급감
        d = diff_by_src.get(src, {})
        tp, tc = d.get("themes_prev", 0), d.get("themes_curr", 0)
        if tp and tc < tp * (1 - config.CRAWL_DROP_WARN_RATIO):
            anomalies.append({"source": src, "severity": "WARN", "metric": "theme_drop",
                              "message": f"테마수 급감 {tp}->{tc} ({round(100*(tc-tp)/tp,1)}%)"})
        rp, rc = d.get("rows_prev", 0), d.get("rows_curr", 0)
        if rp and rc < rp * (1 - config.CRAWL_DROP_WARN_RATIO):
            anomalies.append({"source": src, "severity": "WARN", "metric": "row_drop",
                              "message": f"행수 급감 {rp}->{rc} ({round(100*(rc-rp)/rp,1)}%)"})
        if not d.get("prev_date"):
            anomalies.append({"source": src, "severity": "INFO", "metric": "no_baseline",
                              "message": "이전 수집본 없음(비교 불가)"})
    return anomalies


# ---------------------------------------------------------------------------
# 종합 실행
# ---------------------------------------------------------------------------
def run_crawl_validation(crawl_date: Optional[str] = None,
                         sources: Optional[List[str]] = None,
                         logger=None) -> dict:
    if logger is None:
        logger = get_logger("validate_crawl")
    crawl_date = normalize_date_str(crawl_date)
    sources = sources or list(config.CRAWL_SOURCES)
    config.ensure_dirs()
    col_map = load_column_mapping()

    logger.info(f"[crawl_validate] 시작 | date={crawl_date} | sources={sources}")
    quality_rows = [quality_check_one(s, crawl_date, col_map) for s in sources]
    diff_pairs = [diff_one(s, crawl_date, col_map) for s in sources]
    diff_summary = [a for a, _ in diff_pairs]
    diff_detail = [b for _, b in diff_pairs]
    anomalies = detect_anomalies(quality_rows, diff_summary)

    n_fail = sum(1 for q in quality_rows if q["status"] == "FAIL")
    n_warn = sum(1 for q in quality_rows if q["status"] == "WARN")
    overall = "FAIL" if n_fail else ("WARN" if (n_warn or any(a["severity"] == "WARN" for a in anomalies)) else "OK")

    summary = pd.DataFrame([{
        "source": q["source"], "status": q["status"], "raw_date": q["raw_date"],
        "rows": q["rows"], "n_themes": q["n_themes"], "n_stocks": q["n_stocks"],
        "themes_added": next((d["themes_added"] for d in diff_summary if d["source"] == q["source"]), 0),
        "themes_removed": next((d["themes_removed"] for d in diff_summary if d["source"] == q["source"]), 0),
        "rows_change_pct": next((d["rows_change_pct"] for d in diff_summary if d["source"] == q["source"]), ""),
        "note": q["note"],
    } for q in quality_rows])
    # 맨 위에 전체 상태 헤더 행
    header = pd.DataFrame([{"source": "== OVERALL ==", "status": overall, "raw_date": crawl_date,
                            "rows": "", "n_themes": "", "n_stocks": "", "themes_added": "",
                            "themes_removed": "", "rows_change_pct": "",
                            "note": f"검증일시 {now_iso()} / FAIL {n_fail} WARN {n_warn}"}])
    summary = pd.concat([header, summary], ignore_index=True)

    sheets = {
        "summary": summary,
        "quality_check": pd.DataFrame(quality_rows),
        "diff_summary": pd.DataFrame(diff_summary),
        "diff_detail": pd.DataFrame(diff_detail),
        "anomalies": pd.DataFrame(anomalies) if anomalies else pd.DataFrame(
            columns=["source", "severity", "metric", "message"]),
    }
    out_name = make_dated_filename("crawl_validation_report", crawl_date, suffix=None, ext="xlsx")
    out_path = config.VALIDATION_DIR / out_name
    write_excel_sheets(sheets, out_path)

    logger.info(f"[crawl_validate] 완료: 전체={overall} (FAIL {n_fail}, WARN {n_warn}) "
                f"-> {out_path.relative_to(config.PROJECT_ROOT)}")
    for a in anomalies:
        logger.info(f"   [{a['severity']}] {a['source']}: {a['message']}")
    return {"overall": overall, "report_path": out_path,
            "n_fail": n_fail, "n_warn": n_warn, "anomalies": anomalies}


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="크롤 결과 자동검증")
    p.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    p.add_argument("--sources", nargs="*", default=None, help="대상 소스(기본 alpha finup naver)")
    a = p.parse_args()
    log = get_logger("validate_crawl")
    res = run_crawl_validation(a.date, a.sources, logger=log)
    print("\n=== 크롤 검증 결과 ===")
    print("overall:", res["overall"], "| report:", res["report_path"])
