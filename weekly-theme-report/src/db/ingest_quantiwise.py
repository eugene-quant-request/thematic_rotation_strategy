# -*- coding: utf-8 -*-
"""
db/ingest_quantiwise.py
=======================
Quantiwise export(quantiwise_update.xlsx)를 DuckDB(`stock_daily`)로 증분 적재.

원본 포맷(시트별 동일 구조):
  - 행  7: Code      (A000020, A000040, ...)
  - 행  8: Name      (동화약품, KR모터스, ...)
  - 행  9: Item Code
  - 행 10: Unit
  - 행 13: DATE 헤더
  - 행 14+: 첫 컬럼 날짜, 나머지 컬럼들이 종목별 값

시트 → 컬럼 매핑:
  종가             → close                 (원/주, 그대로)
  거래대금         → value_traded          (십억원)
  시가총액         → market_cap            (십억원)
  외국인순매수     → flow_foreign          (십억원)
  기관순매수       → flow_institution      (십억원)
  개인순매수       → flow_individual       (십억원)
  공매도잔고       → short_balance_ratio   (%)

증분 정책:
  - --since 옵션 미지정 시: 기본은 'DB의 max(date) 초과'만 적재(증분)
  - 처음 적재거나 강제 재로딩 시: --full 로 전체 기간 적재(같은 키 덮어쓰기)
  - UPSERT(PK=(date, stock_code))라 같은 날짜 재실행은 안전(idempotent)
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn, upsert_df, log_ingest, existing_max_date  # noqa: E402

# 시트 이름 -> 표준 컬럼명
SHEET_TO_COL: Dict[str, str] = {
    "종가": "close",
    "거래대금": "value_traded",
    "시가총액": "market_cap",
    "외국인순매수": "flow_foreign",
    "기관순매수": "flow_institution",
    "개인순매수": "flow_individual",
    "공매도잔고": "short_balance_ratio",
}

# 시장지수 시트
INDEX_SHEET = "KOSPI_KOSDAQ"
INDEX_CODE_MAP = {
    # Quantiwise Code -> 표준 코드 / 한글명
    "IKS900": ("KOSPI", "코스피"),
    "IKQ001": ("KOSDAQ", "코스닥"),
}

DEFAULT_SOURCE = config.PROJECT_ROOT.parent / "rawdata" / "quantiwise_update.xlsm"


# ---------------------------------------------------------------------------
# 파싱
# ---------------------------------------------------------------------------
def _normalize_code(code: object) -> str:
    """'A000020' 형태에서 'A' 제거 후 6자리 zero-pad."""
    s = str(code).strip()
    if s.startswith(("A", "a")):
        s = s[1:]
    s = "".join(ch for ch in s if ch.isdigit())
    return s.zfill(6) if s else ""


def parse_sheet_long(path: Path, sheet: str, value_col: str,
                     since: Optional[str] = None) -> pd.DataFrame:
    """
    시트 한 장을 long 포맷 DataFrame [date, stock_code, <value_col>] 으로 변환.
    since(포함 X, 초과)가 주어지면 그 날짜 이전은 제외(증분).
    """
    # header=None 으로 통째로 읽고 행 인덱스 기반으로 자른다
    raw = pd.read_excel(path, sheet_name=sheet, header=None)
    codes_row = raw.iloc[7].tolist()    # 8번째 행: Code
    names_row = raw.iloc[8].tolist()    # 9번째 행: Name

    # 코드/이름 추출 (첫 열은 라벨이므로 1번 인덱스부터)
    code_map = {}   # 컬럼 인덱스 -> (code, name)
    for i in range(1, len(codes_row)):
        c = _normalize_code(codes_row[i])
        n = "" if pd.isna(names_row[i]) else str(names_row[i]).strip()
        if c:
            code_map[i] = (c, n)
    if not code_map:
        raise ValueError(f"[{sheet}] 종목 코드를 찾지 못했습니다(행 7 점검).")

    # 데이터 영역: 14번째 행부터, 0번 컬럼=date, 나머지=값
    data = raw.iloc[14:].reset_index(drop=True)
    dates = pd.to_datetime(data.iloc[:, 0], errors="coerce")
    data = data.loc[dates.notna()].copy()
    data["__date__"] = pd.to_datetime(data.iloc[:, 0]).dt.date

    if since is not None:
        cutoff = pd.to_datetime(since).date()
        data = data[data["__date__"] > cutoff]
        if data.empty:
            return pd.DataFrame(columns=["date", "stock_code", value_col, "stock_name"])

    # melt: 종목 컬럼들만 long으로
    keep_cols = list(code_map.keys())
    long = data[["__date__"] + keep_cols].melt(
        id_vars="__date__", value_vars=keep_cols,
        var_name="__col__", value_name=value_col)
    long["stock_code"] = long["__col__"].map(lambda i: code_map[i][0])
    long["stock_name"] = long["__col__"].map(lambda i: code_map[i][1])
    long = long.rename(columns={"__date__": "date"}).drop(columns="__col__")

    # 숫자형 변환(공란/문자 → NaN), 모든 값 NaN 행은 제거
    long[value_col] = pd.to_numeric(long[value_col], errors="coerce")
    long = long.dropna(subset=[value_col])
    # 동일 (date, stock_code) 중복 방어(원본의 트레일링/보정 행 대응) — 최신 값 우선
    long = long.drop_duplicates(subset=["date", "stock_code"], keep="last")
    return long[["date", "stock_code", value_col, "stock_name"]]


def parse_all_to_wide(path: Path, since: Optional[str] = None,
                      logger=None) -> pd.DataFrame:
    """모든 시트를 파싱하여 wide 포맷 DataFrame을 만든다."""
    if logger is None:
        logger = get_logger("ingest_qw")
    pieces = []
    name_records = []
    for sheet, col in SHEET_TO_COL.items():
        logger.info(f"   [parse] {sheet} -> {col}")
        df_long = parse_sheet_long(path, sheet, col, since=since)
        if df_long.empty:
            logger.info(f"     (증분 대상 행 없음)")
            continue
        name_records.append(df_long[["stock_code", "stock_name", "date"]])
        pieces.append(df_long[["date", "stock_code", col]])

    if not pieces:
        return pd.DataFrame(columns=["date", "stock_code"] + list(SHEET_TO_COL.values()))

    # 시트 7개를 (date, stock_code)로 outer join → wide
    wide = pieces[0]
    for p in pieces[1:]:
        wide = wide.merge(p, on=["date", "stock_code"], how="outer")

    # 컬럼 순서 정규화
    wide = wide.reindex(columns=["date", "stock_code"] + list(SHEET_TO_COL.values()))
    # date를 date 타입으로
    wide["date"] = pd.to_datetime(wide["date"]).dt.date
    # 최종 방어선: outer-merge 중 발생 가능한 (date, stock_code) 중복 제거(최신 행 우선)
    wide = wide.drop_duplicates(subset=["date", "stock_code"], keep="last")
    wide = wide.sort_values(["date", "stock_code"]).reset_index(drop=True)

    # 종목 마스터(코드->이름) - 가장 최근 등장 이름 채택
    names = pd.concat(name_records, ignore_index=True)
    names["date"] = pd.to_datetime(names["date"]).dt.date
    master = (names.sort_values("date")
                   .dropna(subset=["stock_name"])
                   .groupby("stock_code", as_index=False)
                   .agg(stock_name=("stock_name", "last"),
                        first_seen=("date", "min"),
                        last_seen=("date", "max")))
    wide.attrs["stock_master"] = master
    return wide


# ---------------------------------------------------------------------------
# 시장지수 시트 파싱 (KOSPI_KOSDAQ)
# ---------------------------------------------------------------------------
def parse_index_sheet(path: Path, since: Optional[str] = None,
                      logger=None) -> pd.DataFrame:
    """
    KOSPI_KOSDAQ 시트 → [date, index_code, index_name, close] long DataFrame.
    `since` 초과 날짜만 반환(증분).
    """
    if logger is None:
        logger = get_logger("ingest_qw")
    try:
        raw = pd.read_excel(path, sheet_name=INDEX_SHEET, header=None)
    except Exception as e:
        logger.info(f"   [경고] {INDEX_SHEET} 시트 없음/읽기 실패(스킵): {e}")
        return pd.DataFrame(columns=["date", "index_code", "index_name", "close"])

    codes_row = raw.iloc[7].tolist()
    names_row = raw.iloc[8].tolist()
    col_map = {}   # 컬럼 인덱스 -> (표준코드, 표준명)
    for i in range(1, len(codes_row)):
        c = "" if pd.isna(codes_row[i]) else str(codes_row[i]).strip().upper()
        n = "" if pd.isna(names_row[i]) else str(names_row[i]).strip()
        if not c:
            continue
        std = INDEX_CODE_MAP.get(c, (c, n))
        col_map[i] = std
    if not col_map:
        logger.info(f"   [경고] {INDEX_SHEET}에서 인덱스 컬럼을 찾지 못했습니다.")
        return pd.DataFrame(columns=["date", "index_code", "index_name", "close"])

    data = raw.iloc[14:].reset_index(drop=True)
    dates = pd.to_datetime(data.iloc[:, 0], errors="coerce")
    data = data.loc[dates.notna()].copy()
    data["__date__"] = pd.to_datetime(data.iloc[:, 0]).dt.date

    if since is not None:
        cutoff = pd.to_datetime(since).date()
        data = data[data["__date__"] > cutoff]
        if data.empty:
            return pd.DataFrame(columns=["date", "index_code", "index_name", "close"])

    keep_cols = list(col_map.keys())
    long = data[["__date__"] + keep_cols].melt(
        id_vars="__date__", value_vars=keep_cols,
        var_name="__col__", value_name="close")
    long["index_code"] = long["__col__"].map(lambda i: col_map[i][0])
    long["index_name"] = long["__col__"].map(lambda i: col_map[i][1])
    long = long.rename(columns={"__date__": "date"}).drop(columns="__col__")
    long["close"] = pd.to_numeric(long["close"], errors="coerce")
    long = long.dropna(subset=["close"])
    long = long.drop_duplicates(subset=["date", "index_code"], keep="last")
    return long[["date", "index_code", "index_name", "close"]].sort_values(
        ["date", "index_code"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 적재 (증분)
# ---------------------------------------------------------------------------
def ingest(source_path: Path, full: bool = False, logger=None) -> dict:
    if logger is None:
        logger = get_logger("ingest_qw")
    source_path = Path(source_path)
    if not source_path.exists():
        raise FileNotFoundError(f"원본 파일 없음: {source_path}")

    with get_conn() as conn:
        since = None if full else existing_max_date(conn, "stock_daily")
        logger.info(f"[ingest] 파일: {source_path.name}")
        logger.info(f"[ingest] 모드: {'전체 적재' if full else f'증분(>{since or 'EMPTY'})'}")

        wide = parse_all_to_wide(source_path, since=since, logger=logger)
        if wide.empty:
            logger.info("[ingest] (stock_daily) 적재할 신규 행 없음 — 인덱스 시트만 처리")
            stats = {"rows_added": 0, "rows_replaced": 0,
                     "min_date": None, "max_date": None}
        else:
            logger.info(f"[ingest] 적재 대상 wide rows: {len(wide):,} | "
                        f"날짜 {wide['date'].min()} ~ {wide['date'].max()} | "
                        f"종목 {wide['stock_code'].nunique()}")
            # stock_daily UPSERT
            stats = upsert_df(conn, "stock_daily", wide, pk=["date", "stock_code"])
            log_ingest(conn, "stock_daily", source_path.name, stats,
                       note=f"mode={'full' if full else 'incremental'}")

            # stock_master UPSERT (이름 변경/신규 추가)
            master = wide.attrs.get("stock_master")
            if master is not None and not master.empty:
                m_stats = upsert_df(conn, "stock_master", master, pk=["stock_code"])
                log_ingest(conn, "stock_master", source_path.name, m_stats)

        # 시장지수(KOSPI/KOSDAQ) UPSERT — 같은 파일의 별도 시트
        idx_since = None if full else existing_max_date(conn, "market_index_daily")
        idx_df = parse_index_sheet(source_path, since=idx_since, logger=logger)
        if not idx_df.empty:
            i_stats = upsert_df(conn, "market_index_daily", idx_df,
                                pk=["date", "index_code"])
            log_ingest(conn, "market_index_daily", source_path.name, i_stats,
                       note=f"mode={'full' if full else 'incremental'}")
            logger.info(f"[ingest] market_index 적재: 신규 {i_stats['rows_added']:,} / "
                        f"갱신 {i_stats['rows_replaced']:,} / "
                        f"범위 {i_stats.get('min_date')} ~ {i_stats.get('max_date')}")
        else:
            logger.info(f"[ingest] market_index 적재 대상 없음 (already up to date)")

        logger.info(f"[ingest] 완료: 신규 {stats['rows_added']:,}행 / "
                    f"갱신 {stats['rows_replaced']:,}행 / "
                    f"범위 {stats['min_date']} ~ {stats['max_date']}")
        return stats


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Quantiwise Excel → DuckDB 증분 적재")
    p.add_argument("--file", default=str(DEFAULT_SOURCE),
                   help="원본 xlsx 경로 (기본: ../rawdata/quantiwise_update.xlsx)")
    p.add_argument("--full", action="store_true",
                   help="전체 기간 적재(같은 키 덮어쓰기). 미지정 시 증분.")
    args = p.parse_args()
    log = get_logger("ingest_qw")
    ingest(Path(args.file), full=args.full, logger=log)
