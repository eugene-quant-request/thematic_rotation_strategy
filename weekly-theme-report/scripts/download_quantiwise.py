# -*- coding: utf-8 -*-
"""
scripts/download_quantiwise.py
==============================
Quantiwise Excel add-in 데이터 자동 갱신.

전제:
  - ../rawdata/quantiwise_update.xlsm 파일이 있고 그 안에:
      * 시트 8 개 (종가/거래대금/시가총액/외인·기관·개인 순매수/공매도잔고/
        KOSPI_KOSDAQ) 각 시트 A1 에 Quantiwise add-in 의 Refresh 하이퍼링크
      * QuantiwiseAutomation.RefreshQuantiwise 매크로
        (scripts/quantiwise_macro.bas 를 VBA Editor 에서 import)
  - Excel 설치 + Quantiwise add-in 자동 로그인 상태

동작:
  1) Excel 백그라운드로 띄움 (Visible=False)
  2) quantiwise_update.xlsm 열기
  3) RefreshQuantiwise 매크로 호출
       → 각 시트의 Refresh 하이퍼링크 Follow → add-in 응답 대기
       → 끝나면 매크로가 ThisWorkbook.Save 로 .xlsm 갱신
  4) Excel 안전하게 종료

CLI:
  python scripts\download_quantiwise.py
  python scripts\download_quantiwise.py --visible       # 디버깅용 — Excel 창 보이게
  python scripts\download_quantiwise.py --file <path>   # 다른 .xlsm 경로
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = _THIS_DIR.parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from utils_io import get_logger
except Exception:
    import logging
    def get_logger(name="quantiwise_dl"):
        logging.basicConfig(level=logging.INFO,
                            format="%(asctime)s [%(levelname)s] %(message)s",
                            datefmt="%H:%M:%S")
        return logging.getLogger(name)

DEFAULT_XLSM = PROJECT_ROOT.parent / "rawdata" / "quantiwise_update.xlsm"
MACRO_NAME   = "RefreshQuantiwise"


def _import_com():
    try:
        import pythoncom
        import win32com.client as win32
        return pythoncom, win32
    except ImportError as e:
        raise RuntimeError(
            "pywin32 필요:  pip install pywin32\n"
            f"(원인: {e})") from e


def _orphan_excel_check(logger) -> int:
    try:
        import subprocess
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq EXCEL.EXE", "/FO", "CSV"],
            capture_output=True, text=True, timeout=10, encoding="cp949"
        )
        lines = [l for l in r.stdout.splitlines() if "EXCEL.EXE" in l]
        if lines:
            logger.warning(f"[pre-check] 기존 EXCEL.EXE {len(lines)}개:")
            for l in lines:
                logger.warning(f"   {l.strip()}")
        return len(lines)
    except Exception:
        return -1


def run_download(xlsm_path: Path,
                 visible: bool = False,
                 logger=None) -> dict:
    if logger is None:
        logger = get_logger("quantiwise_dl")
    pythoncom, win32 = _import_com()

    if not xlsm_path.exists():
        raise FileNotFoundError(f"파일 없음: {xlsm_path}")
    if xlsm_path.suffix.lower() != ".xlsm":
        logger.warning(f"확장자가 .xlsm 이 아닙니다: {xlsm_path} — 매크로 실행 안 될 수 있음")

    pre_mtime = xlsm_path.stat().st_mtime
    pre_str = datetime.fromtimestamp(pre_mtime).strftime("%Y-%m-%d %H:%M:%S")
    logger.info(f"[download_quantiwise] 시작")
    logger.info(f"   파일       : {xlsm_path}")
    logger.info(f"   기존 mtime : {pre_str}")
    logger.info(f"   매크로     : {MACRO_NAME}")

    _orphan_excel_check(logger)

    pythoncom.CoInitialize()
    excel = None
    wb = None
    t0 = time.time()
    try:
        excel = win32.DispatchEx("Excel.Application")
        excel.Visible = bool(visible)
        excel.DisplayAlerts = False
        excel.AskToUpdateLinks = False
        excel.EnableEvents = True
        try:
            excel.AutomationSecurity = 1   # msoAutomationSecurityLow
        except Exception:
            pass

        logger.info("[download_quantiwise] Excel 시작 (DispatchEx)")
        wb = excel.Workbooks.Open(
            str(xlsm_path),
            UpdateLinks=0,
            ReadOnly=False,
            IgnoreReadOnlyRecommended=True,
        )
        logger.info(f"   파일 열림: {wb.Name}")

        macro_qualified = f"'{wb.Name}'!{MACRO_NAME}"
        logger.info(f"[download_quantiwise] 매크로 호출: {macro_qualified}")
        excel.Application.Run(macro_qualified)
        elapsed = time.time() - t0
        logger.info(f"   매크로 완료 ({elapsed:.1f}s)")

        # 매크로가 이미 ThisWorkbook.Save 호출했지만, 보험으로 한번 더
        try:
            wb.Save()
        except Exception:
            pass

        wb.Close(SaveChanges=False)
        wb = None
        logger.info("[download_quantiwise] 파일 닫음")

    except Exception as e:
        logger.error(f"[download_quantiwise] 실패: {type(e).__name__}: {e}")
        logger.error(traceback.format_exc())
        raise
    finally:
        if wb is not None:
            try: wb.Close(SaveChanges=False)
            except Exception: pass
        if excel is not None:
            try:
                excel.DisplayAlerts = False
                excel.Quit()
            except Exception: pass
            try: del excel
            except Exception: pass
        pythoncom.CoUninitialize()

    # 성공 판정: mtime 갱신 + 파일 사이즈 합리적
    post_mtime = xlsm_path.stat().st_mtime
    if post_mtime <= pre_mtime:
        raise RuntimeError(
            f"파일 mtime 이 갱신되지 않았습니다 — 매크로가 Save 까지 끝내지 못한 듯.\n"
            f"   기존: {datetime.fromtimestamp(pre_mtime)}\n"
            f"   현재: {datetime.fromtimestamp(post_mtime)}")
    size_mb = xlsm_path.stat().st_size / 1024 / 1024
    logger.info(f"[download_quantiwise] 완료 ({time.time() - t0:.1f}s)")
    logger.info(f"   갱신 mtime  : "
                f"{datetime.fromtimestamp(post_mtime).strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"   파일 크기   : {size_mb:.2f} MB")

    return {
        "xlsm_path":  xlsm_path,
        "size_mb":    round(size_mb, 2),
        "mtime":      post_mtime,
        "elapsed_sec": round(time.time() - t0, 1),
    }


def main() -> int:
    p = argparse.ArgumentParser(description="Quantiwise Excel add-in 자동 다운로드")
    p.add_argument("--file", default=str(DEFAULT_XLSM),
                   help=f"대상 .xlsm 경로 (기본: {DEFAULT_XLSM})")
    p.add_argument("--visible", action="store_true",
                   help="Excel 창 보이게 (디버깅용)")
    args = p.parse_args()

    logger = get_logger("quantiwise_dl")
    try:
        run_download(xlsm_path=Path(args.file),
                      visible=args.visible, logger=logger)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
