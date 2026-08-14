# -*- coding: utf-8 -*-
"""
run_theme_master_pipeline.py
============================
Theme Master 전체 파이프라인 실행 엔트리.

실행 예)
  # 기존 raw 파일만으로 normalized/master 생성
  python src/run_theme_master_pipeline.py --date 2026-05-20 --use-existing-raw

  # 기존(legacy) 파일을 ingest 하고 + 없는 소스는 샘플로 채워 전체 생성(기본)
  python src/run_theme_master_pipeline.py --date 2026-05-20

  # 크롤러(현재 샘플) 실행 후 raw 저장 -> 전체 생성
  python src/run_theme_master_pipeline.py --date 2026-05-20 --crawl

  # 특정 소스만
  python src/run_theme_master_pipeline.py --date 2026-05-20 --sources finup naver

옵션:
  --date              크롤링 기준일(YYYY-MM-DD). 없으면 오늘
  --use-existing-raw  기존 raw 파일만 사용(크롤/ingest/샘플채움 없음)
  --crawl             크롤러 실행 후 raw 저장
  --sources           finup alpha fnguide naver etf 중 선택(없으면 전체)
  --ingest            기존(legacy) 파일을 raw 폴더로 정리(기본 모드에선 자동)
  --no-fill-sample    raw 없는 소스를 샘플로 채우지 않음
  --no-validate       검증 리포트 생략

실행 순서:
  1) crawl_date 결정
  2) 폴더/매핑 파일 준비
  3) source별 raw 확보(크롤 / ingest / 샘플 채움)
  4) source별 normalize + 저장
  5) merge -> theme_master_normalized 생성/저장
  6) coverage 저장
  7) validation report 생성
  8) 최종 파일 경로 출력
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path
from typing import List

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                                  # noqa: E402
from utils_date import normalize_date_str, make_dated_filename  # noqa: E402
from utils_io import get_logger                                # noqa: E402
from ingest_existing_files import ingest_existing_files        # noqa: E402
from classify_fnguide import classify_fnguide, find_fnguide_source  # noqa: E402
from update_theme_master import (find_raw_file,                # noqa: E402
                                 normalize_sources,
                                 build_and_save_master)
from validate_theme_master import run_validation               # noqa: E402
from validate_crawl import run_crawl_validation                # noqa: E402
from build_theme_total import build_theme_total                # noqa: E402
import build_mapping_files                                     # noqa: E402

# 크롤러(현재 샘플) 함수 등록 -- crawler 폴더를 path에 추가
_CRAWLER_DIR = config.CRAWLER_DIR
if str(_CRAWLER_DIR) not in sys.path:
    sys.path.insert(0, str(_CRAWLER_DIR))


def _get_crawl_fn(source: str):
    """crawler/crawl_{source}.py 의 crawl_{source} 함수를 반환(없으면 None)."""
    try:
        mod = __import__(f"crawl_{source}")
        return getattr(mod, f"crawl_{source}", None)
    except Exception:
        return None


def acquire_raw(crawl_date: str, sources: List[str], mode: str,
                fill_sample: bool, logger) -> None:
    """
    소스별 raw 파일을 확보한다.
    mode: 'crawl' | 'use_existing' | 'default'
    """
    from crawl_base import crawl_and_save  # 지연 import

    # 1) 기본 모드: 기존 legacy 파일 ingest
    if mode == "default":
        logger.info("[raw] 기존(legacy) 파일 ingest 시도")
        try:
            ingest_existing_files(date=crawl_date, logger=logger)
        except Exception as e:
            logger.info(f"   [경고] ingest 중 오류(무시하고 진행): {e}")

    # 2) crawl 모드: 크롤러 실행 (alpha/finup/naver 만 대상, fnguide/etf 는 수동)
    if mode == "crawl":
        for s in sources:
            if s not in config.CRAWL_SOURCES:
                if s in config.MANUAL_SOURCES:
                    logger.info(f"[raw] '{s}' 는 수동 업데이트 대상 -> 기존 raw 재사용(크롤 생략)")
                continue
            logger.info(f"[raw] 크롤 실행: {s}")
            try:
                crawl_fn = _get_crawl_fn(s)
                crawl_and_save(s, crawl_date, crawl_fn=crawl_fn)
            except Exception as e:
                logger.info(f"   [경고] '{s}' 크롤 실패: {e}")

    # 2-2) fnguide 전용 분류: 실제 export가 있으면 주요제품->테마 분류 raw 생성
    #      (use_existing 모드에서 이미 분류 raw가 있으면 재사용)
    if "fnguide" in sources:
        try:
            need = (mode != "use_existing") or (find_raw_file("fnguide", crawl_date) is None)
            if need and find_fnguide_source(crawl_date) is not None:
                logger.info("[raw] fnguide 전용 분류(classify_fnguide) 실행")
                classify_fnguide(crawl_date, reuse_existing_mapping=True, logger=logger)
        except Exception as e:
            logger.info(f"   [경고] fnguide 분류 실패: {e}")

    # 3) 샘플 채움: raw 없는 '크롤 대상' 소스만 보강 (수동 소스 fnguide/etf 는 가짜 생성 안 함)
    if mode != "use_existing" and fill_sample:
        for s in sources:
            if s not in config.CRAWL_SOURCES:
                continue
            if find_raw_file(s, crawl_date) is None:
                logger.info(f"[raw] '{s}' raw 없음 -> 샘플 raw 생성(테스트용 폴백)")
                try:
                    crawl_and_save(s, crawl_date, crawl_fn=None)
                except Exception as e:
                    logger.info(f"   [경고] '{s}' 샘플 생성 실패: {e}")


def run_pipeline(args) -> dict:
    logger = get_logger("pipeline")
    crawl_date = normalize_date_str(args.date)
    sources = args.sources if args.sources else list(config.SOURCES)
    # 유효 소스만
    sources = [s for s in sources if s in config.SOURCES]
    if not sources:
        sources = list(config.SOURCES)

    logger.info("=" * 60)
    logger.info(f"[pipeline] 시작 | crawl_date={crawl_date} | sources={sources}")
    logger.info("=" * 60)

    # 2) 폴더 + 매핑 파일 준비
    config.ensure_dirs()
    try:
        build_mapping_files.main(force=False)  # 없으면 생성, 있으면 유지
    except Exception as e:
        logger.info(f"[경고] 매핑 파일 준비 중 오류(무시): {e}")

    # 모드 결정
    if args.crawl:
        mode = "crawl"
    elif args.use_existing_raw:
        mode = "use_existing"
    else:
        mode = "default"
    if args.ingest and mode != "default":
        # 명시적 ingest 요청은 어떤 모드든 먼저 수행
        try:
            ingest_existing_files(date=crawl_date, logger=logger)
        except Exception as e:
            logger.info(f"[경고] ingest 오류(무시): {e}")

    # 3) raw 확보
    acquire_raw(crawl_date, sources, mode, fill_sample=not args.no_fill_sample, logger=logger)

    # 3-2) 크롤 결과 자동검증 (alpha/finup/naver 대상: 품질 + 전회 대비 diff + 이상탐지)
    crawl_report_path = None
    if not args.no_crawl_validate:
        logger.info("-" * 60)
        logger.info("[pipeline] 크롤 결과 자동검증 단계")
        try:
            cv_sources = [s for s in sources if s in config.CRAWL_SOURCES]
            if cv_sources:
                cv = run_crawl_validation(crawl_date, cv_sources, logger=logger)
                crawl_report_path = cv.get("report_path")
        except Exception as e:
            logger.info(f"[경고] 크롤 검증 실패: {e}")
            logger.info(traceback.format_exc())

    # 4) normalize
    logger.info("-" * 60)
    logger.info("[pipeline] normalize 단계")
    normalized = normalize_sources(crawl_date, sources, logger=logger)

    # 5)6) merge + master + coverage
    logger.info("-" * 60)
    logger.info("[pipeline] merge / master 단계")
    master, coverage, paths = build_and_save_master(crawl_date, normalized, logger=logger)

    # 6-2) theme_list_total 형태 통합본(테마명 표준화 없음) -> output/ 에 저장
    logger.info("-" * 60)
    logger.info("[pipeline] theme_list_total 형태 통합본 생성 단계")
    total_path = None
    try:
        total_sources = [s for s in sources if s in ("alpha", "naver", "finup", "etf", "fnguide")]
        build_theme_total(crawl_date, sources=total_sources or None, save=True, logger=logger)
        total_path = config.OUTPUT_DIR / make_dated_filename(
            "theme_list_total", crawl_date, suffix=None, ext="xlsx")
    except Exception as e:
        logger.info(f"[경고] theme_list_total 생성 실패: {e}")
        logger.info(traceback.format_exc())

    # 7) validation
    report_path = None
    if not args.no_validate:
        logger.info("-" * 60)
        logger.info("[pipeline] validation 단계")
        try:
            report_path = run_validation(crawl_date, master, normalized, coverage, sources, logger=logger)
        except Exception as e:
            logger.info(f"[경고] 검증 리포트 생성 실패: {e}")
            logger.info(traceback.format_exc())

    # 8) 최종 출력
    logger.info("=" * 60)
    logger.info("[pipeline] 완료. 생성된 파일:")
    out_lines = []

    def _rel(p):
        try:
            return str(Path(p).relative_to(config.PROJECT_ROOT))
        except Exception:
            return str(p)

    for s in sources:
        rawf = find_raw_file(s, crawl_date)
        if rawf:
            out_lines.append(f"  [raw]        {_rel(rawf)}")
    for s in sources:
        nf = config.normalized_dir_for(s) / make_dated_filename(f"theme_{s}_normalized", crawl_date, suffix=None, ext="csv")
        if nf.exists():
            out_lines.append(f"  [normalized] {_rel(nf)}")
    out_lines.append(f"  [master]     {_rel(paths['master_csv'])}")
    out_lines.append(f"  [master]     {_rel(paths['master_xlsx'])}")
    out_lines.append(f"  [coverage]   {_rel(paths['coverage_xlsx'])}")
    if total_path and Path(total_path).exists():
        out_lines.append(f"  [OUTPUT]     {_rel(total_path)}  <- theme_list_total 형태(테마명 원본 보존)")
    if crawl_report_path:
        out_lines.append(f"  [crawl검증]  {_rel(crawl_report_path)}")
    if report_path:
        out_lines.append(f"  [validation] {_rel(report_path)}")
    for line in out_lines:
        logger.info(line)

    logger.info("-" * 60)
    logger.info(f"[pipeline] master 행수={len(master)}, sub={master['sub_theme_id'].nunique() if not master.empty else 0}, "
                f"macro={master['macro_theme_id'].nunique() if not master.empty else 0}, "
                f"다중소스={(master['source_count']>=2).sum() if not master.empty else 0}")
    logger.info("=" * 60)

    return {
        "crawl_date": crawl_date,
        "sources": sources,
        "master": master,
        "coverage": coverage,
        "paths": paths,
        "validation_report": report_path,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Weekly Theme Rotation - Theme Master 파이프라인")
    p.add_argument("--date", default=None, help="크롤링 기준일(YYYY-MM-DD). 없으면 오늘")
    p.add_argument("--use-existing-raw", action="store_true",
                   help="기존 raw 파일만 사용(크롤/ingest/샘플채움 없음)")
    p.add_argument("--crawl", action="store_true", help="크롤러 실행 후 raw 저장")
    p.add_argument("--sources", nargs="*", default=None,
                   help="finup alpha fnguide naver etf 중 선택(없으면 전체)")
    p.add_argument("--ingest", action="store_true", help="기존(legacy) 파일을 raw로 정리")
    p.add_argument("--no-fill-sample", action="store_true",
                   help="raw 없는 소스를 샘플로 채우지 않음")
    p.add_argument("--no-validate", action="store_true", help="master 검증 리포트 생략")
    p.add_argument("--no-crawl-validate", action="store_true", help="크롤 결과 자동검증 생략")
    return p


if __name__ == "__main__":
    parser = build_arg_parser()
    args = parser.parse_args()
    try:
        run_pipeline(args)
    except Exception as e:
        log = get_logger("pipeline")
        log.info(f"[치명적 오류] 파이프라인이 중단되었습니다: {e}")
        log.info(traceback.format_exc())
        sys.exit(1)
