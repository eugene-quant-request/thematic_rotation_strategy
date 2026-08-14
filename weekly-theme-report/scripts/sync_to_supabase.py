# -*- coding: utf-8 -*-
"""
scripts/sync_to_supabase.py
============================
DuckDB(stock_daily / stock_master / market_index_daily) 를
Supabase Postgres 의 quantiwise_* 테이블로 동기화.

전제:
  - .env 에 SUPABASE_DB_URL 환경변수 설정.
    예: SUPABASE_DB_URL=postgresql://postgres:PWD@db.xxx.supabase.co:5432/postgres
  - Supabase 쪽 quantiwise_* 테이블은 이미 생성된 상태 (apply_migration 으로 완료).
  - psycopg2-binary 설치.

동작:
  1) DuckDB 에서 모든 행 SELECT
  2) Supabase 에 batch INSERT (… ON CONFLICT DO UPDATE — UPSERT)
  3) 각 테이블별 적재 결과 로깅

CLI:
  python scripts\sync_to_supabase.py           # 전체 (3 테이블)
  python scripts\sync_to_supabase.py --tables stock_master market_index_daily
  python scripts\sync_to_supabase.py --batch 20000    # batch 사이즈 조정
  python scripts\sync_to_supabase.py --since 2026-05-01  # 그 이후 데이터만
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = _THIS_DIR.parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# .env 로드 (config 가 자동 로드하지만 명시적으로 안전)
try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
except Exception:
    pass

from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn as get_duck_conn  # noqa: E402


# 테이블별 (DuckDB 소스 테이블, Supabase 대상 테이블, 컬럼들, PK 컬럼들)
TABLES = {
    "stock_master": dict(
        src="stock_master",
        dst="quantiwise_stock_master",
        cols=["stock_code", "stock_name", "first_seen", "last_seen"],
        pk=["stock_code"],
    ),
    "market_index_daily": dict(
        src="market_index_daily",
        dst="quantiwise_market_index_daily",
        cols=["date", "index_code", "index_name", "close"],
        pk=["date", "index_code"],
    ),
    "stock_daily": dict(
        src="stock_daily",
        dst="quantiwise_stock_daily",
        cols=["date", "stock_code", "close", "value_traded", "market_cap",
               "flow_foreign", "flow_institution", "flow_individual",
               "short_balance_ratio"],
        pk=["date", "stock_code"],
    ),
}


def get_pg_conn():
    """Supabase 연결 — SUPABASE_DB_URL 우선, 없으면 DATABASE_URL, DIRECT_URL 순서."""
    import psycopg2
    candidates = [
        ("SUPABASE_DB_URL", os.environ.get("SUPABASE_DB_URL")),
        ("DATABASE_URL",    os.environ.get("DATABASE_URL")),
        ("DIRECT_URL",      os.environ.get("DIRECT_URL")),
    ]
    chosen = next(((k, v) for k, v in candidates if v), (None, None))
    if not chosen[1]:
        raise RuntimeError(
            "SUPABASE_DB_URL / DATABASE_URL / DIRECT_URL 중 하나가 .env 에 있어야 합니다.")
    name, url = chosen
    # 인용 부호 제거 (Supabase Prisma 가이드는 따옴표 포함 형식)
    url = url.strip().strip('"').strip("'")
    # Prisma 전용 쿼리 파라미터 (?pgbouncer=true&connection_limit=1) 제거
    # — psycopg2 는 이걸 못 알아봄. pgbouncer 자체는 hostname/port 로 이미 적용됨.
    if "?" in url:
        url = url.split("?", 1)[0]
    print(f"[get_pg_conn] using {name}", file=sys.stderr)
    conn = psycopg2.connect(url, application_name="quantiwise-sync",
                            connect_timeout=15)
    conn.autocommit = False
    return conn


def upload_one(duck_conn, pg_conn, key: str, spec: dict,
               since: str | None, batch_size: int, logger) -> dict:
    from psycopg2.extras import execute_values

    src = spec["src"]; dst = spec["dst"]
    cols = spec["cols"]; pk = spec["pk"]
    cols_str = ", ".join(cols)

    # SELECT (옵션: since 필터)
    where = ""
    if since and "date" in cols:
        where = f" WHERE date >= '{since}'"
    rows = duck_conn.execute(f"SELECT {cols_str} FROM {src}{where}").fetchall()
    n = len(rows)
    if n == 0:
        logger.info(f"[{key}] 적재 대상 0행 — 스킵")
        return {"table": key, "rows": 0, "elapsed": 0.0}

    # UPSERT 쿼리 — VALUES 자리에 execute_values 가 batch 끼움
    non_pk = [c for c in cols if c not in pk]
    update_set = ", ".join(f"{c} = EXCLUDED.{c}" for c in non_pk) \
                 if non_pk else None
    on_conflict = f"({', '.join(pk)}) DO " + (
        f"UPDATE SET {update_set}, updated_at = now()"
        if update_set else "NOTHING"
    )
    sql = (f"INSERT INTO public.{dst} ({cols_str}) VALUES %s "
           f"ON CONFLICT {on_conflict}")

    logger.info(f"[{key}] {n:,} 행 적재 시작 (batch={batch_size:,}, dst={dst})")
    t0 = time.time()
    cur = pg_conn.cursor()
    try:
        n_batches = (n + batch_size - 1) // batch_size
        for bi in range(n_batches):
            s = bi * batch_size
            e = min(s + batch_size, n)
            execute_values(cur, sql, rows[s:e], page_size=len(rows[s:e]))
            elapsed = time.time() - t0
            logger.info(f"   batch {bi+1}/{n_batches}: {e:,}/{n:,} "
                        f"({e/n*100:.1f}%) — {elapsed:.1f}s")
        pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        raise
    finally:
        cur.close()

    total = time.time() - t0
    logger.info(f"[{key}] 완료: {n:,} 행 / {total:.1f}s "
                f"({n/total:,.0f} 행/초)")
    return {"table": key, "rows": n, "elapsed": total}


def verify(pg_conn, spec: dict, logger):
    cur = pg_conn.cursor()
    try:
        cur.execute(f"SELECT COUNT(*) FROM public.{spec['dst']}")
        n = cur.fetchone()[0]
        if "date" in spec["cols"]:
            cur.execute(f"SELECT MIN(date), MAX(date) FROM public.{spec['dst']}")
            d_min, d_max = cur.fetchone()
            logger.info(f"  검증: {spec['dst']} = {n:,} 행, {d_min} ~ {d_max}")
        else:
            logger.info(f"  검증: {spec['dst']} = {n:,} 행")
    finally:
        cur.close()


def main() -> int:
    p = argparse.ArgumentParser(
        description="DuckDB → Supabase quantiwise_* 동기화")
    p.add_argument("--tables", nargs="+", default=list(TABLES.keys()),
                   choices=list(TABLES.keys()),
                   help="동기화할 테이블 (기본: 전부)")
    p.add_argument("--since", default=None,
                   help="이 날짜 이후만 적재 (date 컬럼 있는 테이블) 예: 2026-05-01")
    p.add_argument("--batch", type=int, default=10000,
                   help="batch 사이즈 (기본 10000)")
    args = p.parse_args()

    logger = get_logger("supabase_sync")
    logger.info("=" * 60)
    logger.info("DuckDB → Supabase quantiwise_* sync 시작")
    logger.info(f"  대상     : {args.tables}")
    logger.info(f"  since    : {args.since or '(전체)'}")
    logger.info(f"  batch    : {args.batch:,}")
    logger.info("=" * 60)

    try:
        pg = get_pg_conn()
        logger.info("[Supabase] 접속 OK")
    except Exception as e:
        logger.error(f"Supabase 접속 실패: {e}")
        return 1

    results = []
    try:
        with get_duck_conn(read_only=True) as duck:
            for key in args.tables:
                spec = TABLES[key]
                try:
                    r = upload_one(duck, pg, key, spec,
                                    since=args.since, batch_size=args.batch,
                                    logger=logger)
                    results.append(r)
                except Exception as e:
                    logger.error(f"[{key}] 실패: {type(e).__name__}: {e}")
                    results.append({"table": key, "rows": 0, "elapsed": 0.0,
                                     "error": str(e)})

        logger.info("-" * 60)
        logger.info("검증 (Supabase 테이블 현황):")
        for key in args.tables:
            try:
                verify(pg, TABLES[key], logger)
            except Exception as e:
                logger.error(f"  검증 실패 {key}: {e}")
    finally:
        pg.close()

    logger.info("-" * 60)
    logger.info("결과 요약:")
    total_rows = sum(r["rows"] for r in results)
    total_time = sum(r["elapsed"] for r in results)
    for r in results:
        mark = "[FAIL]" if r.get("error") else "[OK]  "
        logger.info(f"  {mark} {r['table']:25s} {r['rows']:>10,} 행  "
                    f"{r['elapsed']:>6.1f}s")
        if r.get("error"):
            logger.info(f"         ← {r['error']}")
    logger.info(f"  총 {total_rows:,} 행 / {total_time:.1f}s")
    logger.info("=" * 60)
    return 0 if all(not r.get("error") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
