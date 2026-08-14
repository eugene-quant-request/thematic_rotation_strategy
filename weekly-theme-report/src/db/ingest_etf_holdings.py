# -*- coding: utf-8 -*-
"""
db/ingest_etf_holdings.py
=========================
ETF 구성종목 PDF (etf_pdf.xlsb) → DB(etf_master + etf_holdings) 적재.

원본 시트 구조 (시트 1개 = ETF 1종):
  r07 col0 : ETF code (예: 'A192720')
  r08 col0 : ETF name (예: '파워 고배당저변동성')
  r09      : 헤더 [코드, 구성종목, 주식수(계약수), 금액, 금액기준 구성비중(%)]
  r10+     : 구성종목 데이터 (A 접두 종목코드)
  r03 col1 : 기준일 표시 (예: 'CPD-1TD [20260529]')

증분:
  - PK = (asof_date, etf_code, stock_code) 기준 UPSERT
  - asof_date 가 같으면 같은 키로 덮어쓰기(idempotent)
  - 기준일이 다르면 새 행으로 추가 (시계열 누적)
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn, upsert_df, log_ingest  # noqa: E402

DEFAULT_SOURCE = config.PROJECT_ROOT.parent / "rawdata" / "etf_pdf.xlsb"
_DATE_RE = re.compile(r"\[(\d{8})\]")


# ---------------------------------------------------------------------------
# 파싱
# ---------------------------------------------------------------------------
def _strip_a(code: object) -> str:
    s = str(code).strip()
    s = re.sub(r"^[Aa]", "", s)
    s = "".join(ch for ch in s if ch.isdigit())
    return s.zfill(6) if s else ""


def _parse_asof(raw: pd.DataFrame) -> Optional[date]:
    """헤더 영역에서 'CPD-1TD [YYYYMMDD]' 패턴을 찾아 기준일 추출."""
    for i in range(min(8, len(raw))):
        for j in range(min(5, raw.shape[1])):
            v = raw.iat[i, j]
            if v is None or pd.isna(v):
                continue
            m = _DATE_RE.search(str(v))
            if m:
                try:
                    return datetime.strptime(m.group(1), "%Y%m%d").date()
                except ValueError:
                    pass
    return None


def parse_one_sheet(raw: pd.DataFrame, sheet_name: str
                    ) -> Tuple[Optional[dict], Optional[pd.DataFrame]]:
    """ETF 시트 1장 → (meta dict, holdings DataFrame)."""
    if raw.empty or raw.shape[0] < 11:
        return None, None

    # ETF 코드(r07) / 이름(r08)
    etf_code_raw = "" if pd.isna(raw.iat[7, 0]) else str(raw.iat[7, 0]).strip()
    etf_name_raw = "" if pd.isna(raw.iat[8, 0]) else str(raw.iat[8, 0]).strip()
    if not etf_code_raw:
        # 시트명을 폴백으로 사용
        etf_code_raw = sheet_name
    etf_code = _strip_a(etf_code_raw)
    if not etf_code:
        return None, None

    asof = _parse_asof(raw)

    # 데이터(r10+) — 첫 5컬럼: 코드, 종목명, 주식수, 금액, 비중
    body = raw.iloc[10:, :5].copy()
    body.columns = ["stock_code", "stock_name", "shares", "amount", "weight_pct"]
    body = body.dropna(subset=["stock_code"])
    if body.empty:
        return None, None

    body["stock_code"] = body["stock_code"].apply(_strip_a)
    body = body[body["stock_code"].str.len() == 6].copy()
    body["stock_name"] = body["stock_name"].astype(str).str.strip()
    for c in ("shares", "amount", "weight_pct"):
        body[c] = pd.to_numeric(body[c], errors="coerce")
    body = body.dropna(subset=["weight_pct"])
    if body.empty:
        return None, None

    # 같은 ETF 내 동일 종목 중복 방어(원본 트레일링 행 등)
    body = body.drop_duplicates(subset=["stock_code"], keep="first")

    body.insert(0, "etf_code", etf_code)
    body.insert(0, "asof_date", asof)

    meta = {
        "etf_code": etf_code,
        "etf_name": etf_name_raw or sheet_name,
        "asof_date": asof,
        "n_constituents": int(len(body)),
    }
    return meta, body[["asof_date", "etf_code", "stock_code", "stock_name",
                       "shares", "amount", "weight_pct"]]


def parse_workbook(path: Path, logger=None) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """전체 워크북 파싱 → (etf_master_df, etf_holdings_df)."""
    if logger is None:
        logger = get_logger("ingest_etf")
    metas: List[dict] = []
    holdings_chunks: List[pd.DataFrame] = []

    with pd.ExcelFile(path, engine="pyxlsb") as xl:
        sheets = xl.sheet_names
        logger.info(f"[etf] xlsb 시트 수: {len(sheets)}")
        for i, sh in enumerate(sheets, 1):
            try:
                raw = pd.read_excel(xl, sheet_name=sh, header=None)
                meta, body = parse_one_sheet(raw, sh)
                if meta is None:
                    continue
                metas.append(meta)
                holdings_chunks.append(body)
            except Exception as e:
                logger.info(f"   [경고] '{sh}' 파싱 실패(스킵): {e}")
            if i % 50 == 0:
                logger.info(f"   파싱 진행 {i}/{len(sheets)}")

    if not metas:
        return pd.DataFrame(), pd.DataFrame()
    master = pd.DataFrame(metas).drop_duplicates(subset=["etf_code"], keep="last")
    holdings = pd.concat(holdings_chunks, ignore_index=True)
    # 안전 dedup (혹시 다른 시트가 같은 ETF면 최신 우선)
    holdings = holdings.drop_duplicates(
        subset=["asof_date", "etf_code", "stock_code"], keep="last")
    return master, holdings


# ---------------------------------------------------------------------------
# 적재
# ---------------------------------------------------------------------------
def ingest(source: Path = DEFAULT_SOURCE, logger=None) -> dict:
    if logger is None:
        logger = get_logger("ingest_etf")
    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(f"원본 파일 없음: {source}")
    logger.info(f"[etf] 원본: {source.name}")

    master, holdings = parse_workbook(source, logger=logger)
    if master.empty or holdings.empty:
        logger.info("[etf] 적재 대상 없음.")
        return {"etfs": 0, "holdings": 0}

    logger.info(f"[etf] 파싱 완료: ETF {len(master):,} | 구성종목 행 {len(holdings):,} | "
                f"asof {master['asof_date'].min()} ~ {master['asof_date'].max()}")

    with get_conn() as conn:
        m_stats = upsert_df(conn, "etf_master", master, pk=["etf_code"])
        h_stats = upsert_df(conn, "etf_holdings", holdings,
                            pk=["asof_date", "etf_code", "stock_code"])
        log_ingest(conn, "etf_master", source.name, m_stats,
                   note=f"etfs={len(master)}")
        log_ingest(conn, "etf_holdings", source.name, h_stats,
                   note=f"asof_n={master['asof_date'].nunique()}")

    logger.info(f"[etf] 적재: master {m_stats['rows_added']}/{m_stats['rows_replaced']} | "
                f"holdings {h_stats['rows_added']}/{h_stats['rows_replaced']}")
    return {"etfs": len(master), "holdings": len(holdings),
            "master_stats": m_stats, "holdings_stats": h_stats}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="ETF PDF(xlsb) → DB 적재")
    p.add_argument("--file", default=str(DEFAULT_SOURCE),
                   help="원본 xlsb 경로(기본: ../rawdata/etf_pdf.xlsb)")
    args = p.parse_args()
    log = get_logger("ingest_etf")
    ingest(Path(args.file), logger=log)
