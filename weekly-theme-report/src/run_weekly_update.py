# -*- coding: utf-8 -*-
"""
run_weekly_update.py
====================
Weekly Theme Rotation Report — 마스터 orchestrator.

한 줄 실행으로 적재 → 재계산 → 리포트 산출까지 일괄 수행.

    python -m src.run_weekly_update                   # week_end 자동 (DB 최신 종가)
    python -m src.run_weekly_update --week-end 2026-05-29
    python -m src.run_weekly_update --skip-ingest     # 재계산·리포트만
    python -m src.run_weekly_update --skip-news      # 뉴스 적재 건너뜀

week_end 우선순위:
  1) --week-end CLI 인자
  2) config.WEEKLY_REPORT_WEEK_END (config.py 에서 고정 가능)
  3) 자동 = stock_daily.close 최신 거래일
   ※ 요일 제약 없음. 토/일이면 가장 최신 종가(보통 직전 금) 자동 채택.

실행 단계 (단계별 try/except + 요약 로그):
  ── 적재 ──
  1) ingest_quantiwise            stock_daily, market_index_daily
  2) ingest_news                  news_articles, theme_news
  ── 재계산 ──
  3) build_theme_index            theme_index_daily
  4) build_theme_etf_mapping      theme_etf_mapping
  5) score_catalyst               theme_catalyst_daily
  ── 리포트 산출 ──
  6) build_weekly_charts          10 PNG + 통합 Excel
                                  (lifecycle/news_flow/signals 자동 호출)
  7) export_constituent_returns   종목별 1W/1M 수익률 Excel
  8) export_deepdive_data         Deep Dive 데이터 Excel
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback
from datetime import date, datetime
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config
from utils_io import get_logger
from db.db_utils import get_conn


# ---------------------------------------------------------------------------
# 단계 실행 헬퍼
# ---------------------------------------------------------------------------
def _run_step(name: str, fn, *, logger, fatal: bool = True,
              steps_status: list = None) -> tuple[bool, float]:
    """단계 실행 + 시간측정 + 예외 캡처. 결과는 steps_status 리스트에 누적."""
    t0 = time.time()
    logger.info("")
    logger.info("█" * 70)
    logger.info(f"█  STEP: {name}")
    logger.info("█" * 70)
    try:
        fn()
        elapsed = time.time() - t0
        logger.info(f"[OK]   STEP DONE: {name}  ({elapsed:.1f}s)")
        if steps_status is not None:
            steps_status.append((name, "OK", elapsed, None))
        return True, elapsed
    except Exception as e:
        elapsed = time.time() - t0
        logger.error(f"[FAIL] STEP FAIL: {name}  ({elapsed:.1f}s) -- {type(e).__name__}: {e}")
        logger.error(traceback.format_exc())
        if steps_status is not None:
            steps_status.append((name, "FAIL", elapsed, f"{type(e).__name__}: {e}"))
        if fatal:
            logger.error(f"FATAL: '{name}' 실패 — 파이프라인 중단")
            raise
        return False, elapsed


# ---------------------------------------------------------------------------
# week_end 해석
# ---------------------------------------------------------------------------
def resolve_week_end(cli_value: str | None, logger) -> date:
    """우선순위: CLI > config.WEEKLY_REPORT_WEEK_END > 자동(DB 최신 close 날짜)."""
    if cli_value:
        we = datetime.strptime(cli_value, "%Y-%m-%d").date()
        logger.info(f"[orchestrator] week_end = {we} (CLI 지정)")
        return we
    if config.WEEKLY_REPORT_WEEK_END:
        we = datetime.strptime(config.WEEKLY_REPORT_WEEK_END, "%Y-%m-%d").date()
        logger.info(f"[orchestrator] week_end = {we} (config.WEEKLY_REPORT_WEEK_END)")
        return we
    with get_conn(read_only=True) as conn:
        we = config.resolve_week_end(conn=conn)
    logger.info(f"[orchestrator] week_end = {we} (자동 — DB 최신 close)")
    return we


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description="Weekly Theme Rotation Report — 한 줄 일괄 실행")
    parser.add_argument("--week-end", default=None,
                        help="기준일 YYYY-MM-DD (생략 시 자동 = DB 최신 close)")
    parser.add_argument("--quantiwise-file", default=None,
                        help="Quantiwise .xlsm 경로 override "
                             "(기본: ../rawdata/quantiwise_update.xlsm)")
    parser.add_argument("--skip-download", action="store_true",
                        help="Step 0 Quantiwise 자동 다운로드 건너뜀 (수동 다운 사용)")
    parser.add_argument("--skip-ingest", action="store_true",
                        help="적재 단계 건너뜀 (재계산·리포트만)")
    parser.add_argument("--skip-news", action="store_true",
                        help="뉴스 적재 건너뜀")
    parser.add_argument("--skip-reports", action="store_true",
                        help="리포트 산출 건너뜀 (DB 만 업데이트)")
    parser.add_argument("--full-ingest", action="store_true",
                        help="Quantiwise 전체 기간 재적재 (기본은 증분)")
    args = parser.parse_args()

    logger = get_logger("weekly_orchestrator")
    t_total_start = time.time()
    logger.info("=" * 70)
    logger.info("Weekly Theme Rotation Report — 마스터 파이프라인 시작")
    logger.info(f"  실행 시각 : {datetime.now():%Y-%m-%d %H:%M:%S}")
    logger.info(f"  옵션      : skip_ingest={args.skip_ingest} | "
                f"skip_news={args.skip_news} | skip_reports={args.skip_reports} | "
                f"full_ingest={args.full_ingest}")
    logger.info("=" * 70)

    steps_status: list[tuple[str, str, float, str | None]] = []

    # ── Step 0: Quantiwise 자동 다운로드 (Excel COM + VBA) ────────
    # quantiwise_update.xlsm 안의 RefreshQuantiwise 매크로 호출.
    # 매크로가 각 시트의 Refresh 하이퍼링크 Follow → 데이터 갱신 → ThisWorkbook.Save.
    # 같은 .xlsm 을 ingest_quantiwise 가 바로 읽음.
    if not args.skip_download and not args.skip_ingest:
        from db.ingest_quantiwise import DEFAULT_SOURCE  # type: ignore
        xlsm_path = (Path(args.quantiwise_file)
                     if args.quantiwise_file else DEFAULT_SOURCE)
        if xlsm_path.exists():
            scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
            if str(scripts_dir) not in sys.path:
                sys.path.insert(0, str(scripts_dir))
            from download_quantiwise import run_download as run_qw_download
            # fatal=False: 다운로드 실패해도 ingest 단계는 기존 .xlsm 으로 진행.
            # (작업스케줄러 환경의 Excel 매크로 보안 차단 등 일시적 이슈 대응)
            _run_step("0) download_quantiwise (Excel COM + VBA RefreshQuantiwise)",
                      lambda: run_qw_download(xlsm_path, visible=False,
                                              logger=logger),
                      logger=logger, fatal=False, steps_status=steps_status)
        else:
            logger.info(f"── 0) download_quantiwise SKIPPED "
                        f"(파일 없음: {xlsm_path})")
            steps_status.append(("0) download_quantiwise", "SKIP", 0.0,
                                  "파일 없음 — 수동 다운로드 모드"))
    else:
        reason = "--skip-download" if args.skip_download else "--skip-ingest"
        logger.info(f"── 0) download_quantiwise SKIPPED ({reason})")
        steps_status.append(("0) download_quantiwise", "SKIP", 0.0, reason))

    # ── 적재 단계 ──────────────────────────────────────────────
    if not args.skip_ingest:
        from db.ingest_quantiwise import ingest as ingest_qw, DEFAULT_SOURCE
        src_path = Path(args.quantiwise_file) if args.quantiwise_file else DEFAULT_SOURCE
        _run_step("1) ingest_quantiwise (stock_daily + market_index_daily)",
                  lambda: ingest_qw(src_path, full=args.full_ingest, logger=logger),
                  logger=logger, fatal=True, steps_status=steps_status)

        if not args.skip_news:
            from db.ingest_news import ingest_news
            _run_step("2) ingest_news (news_articles + theme_news)",
                      lambda: ingest_news(logger=logger),
                      logger=logger, fatal=False, steps_status=steps_status)
        else:
            logger.info("── 2) ingest_news SKIPPED (--skip-news)")
            steps_status.append(("2) ingest_news", "SKIP", 0.0, None))
    else:
        logger.info("── 적재 단계 SKIPPED (--skip-ingest) ──")
        steps_status.append(("1) ingest_quantiwise", "SKIP", 0.0, None))
        steps_status.append(("2) ingest_news",       "SKIP", 0.0, None))

    # ── week_end 해석 (적재 끝난 뒤 DB 기준) ────────────────────
    week_end = resolve_week_end(args.week_end, logger)

    # ── 재계산 단계 ───────────────────────────────────────────
    from db.build_theme_index import build_and_save as build_theme_idx
    _run_step("3) build_theme_index (theme_index_daily)",
              lambda: build_theme_idx(logger=logger),
              logger=logger, fatal=True, steps_status=steps_status)

    from db.build_theme_etf_mapping import run as run_etf_mapping
    _run_step("4) build_theme_etf_mapping (theme_etf_mapping)",
              lambda: run_etf_mapping(logger=logger),
              logger=logger, fatal=False, steps_status=steps_status)

    from db.score_catalyst import run as run_catalyst
    _run_step("5) score_catalyst (theme_catalyst_daily)",
              lambda: run_catalyst(asof_date=week_end, logger=logger),
              logger=logger, fatal=False, steps_status=steps_status)

    # ── 리포트 산출 단계 ──────────────────────────────────────
    if not args.skip_reports:
        from report.build_weekly_charts import run as run_weekly
        _run_step("6) build_weekly_charts (10 PNG + 통합 Excel; lifecycle/news_flow/signals 포함)",
                  lambda: run_weekly(week_end=week_end, logger=logger),
                  logger=logger, fatal=True, steps_status=steps_status)

        from report.export_constituent_returns import run as run_constit
        _run_step("7) export_constituent_returns (종목별 1W/1M 수익률 Excel)",
                  lambda: run_constit(week_end=week_end, logger=logger),
                  logger=logger, fatal=False, steps_status=steps_status)

        from report.export_deepdive_data import run as run_deepdive
        _run_step("8) export_deepdive_data (Deep Dive 데이터 Excel)",
                  lambda: run_deepdive(week_end=week_end, logger=logger),
                  logger=logger, fatal=False, steps_status=steps_status)
    else:
        logger.info("── 리포트 산출 단계 SKIPPED (--skip-reports) ──")
        for name in ("6) build_weekly_charts",
                     "7) export_constituent_returns",
                     "8) export_deepdive_data"):
            steps_status.append((name, "SKIP", 0.0, None))

    # ── 최종 요약 ─────────────────────────────────────────────
    total_elapsed = time.time() - t_total_start
    out_dir = config.OUTPUT_DIR / "weekly_report" / week_end.isoformat()
    logger.info("")
    logger.info("=" * 70)
    logger.info(f"Weekly Pipeline 완료  | week_end={week_end} | "
                f"총 소요 {total_elapsed:.1f}s")
    logger.info(f"산출 폴더: {out_dir}")
    logger.info("-" * 70)
    logger.info("단계별 결과:")
    n_ok = n_fail = n_skip = 0
    for name, status, elapsed, err in steps_status:
        marker = {"OK": "[OK]", "FAIL": "[FL]", "SKIP": "[--]"}[status]
        if status == "OK":
            n_ok += 1
        elif status == "FAIL":
            n_fail += 1
        else:
            n_skip += 1
        line = f"  {marker} {status:<4} {elapsed:6.1f}s  {name}"
        if err:
            line += f"   <- {err}"
        logger.info(line)
    logger.info("-" * 70)
    logger.info(f"OK={n_ok}  FAIL={n_fail}  SKIP={n_skip}")
    logger.info("=" * 70)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
