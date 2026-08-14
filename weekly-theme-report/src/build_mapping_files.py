# -*- coding: utf-8 -*-
"""
build_mapping_files.py
======================
매핑용 엑셀 파일 초기 버전을 생성한다.

  - data/mapping/theme_name_mapping.xlsx   (sheet: theme_name_mapping)
  - data/mapping/stock_code_mapping.xlsx   (sheet: stock_code_mapping)

이미 파일이 있으면 기본적으로 덮어쓰지 않는다(--force 로 강제 재생성).
사용자는 생성된 엑셀을 직접 열어 매핑 행을 계속 추가/수정하면 된다.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config            # noqa: E402
from utils_date import now_iso  # noqa: E402

THEME_NAME_MAPPING_COLUMNS = [
    "source",
    "source_theme_name",
    "sub_theme_id",
    "sub_theme_name_kr",
    "macro_theme_id",
    "macro_theme_name_kr",
    "mapping_confidence",
    "mapping_rule",
    "note",
]

STOCK_CODE_MAPPING_COLUMNS = [
    "stock_name",
    "stock_code",
    "market",
    "updated_at",
    "note",
]


def build_theme_name_mapping_seed() -> pd.DataFrame:
    """
    config.SUB_THEMES 를 기반으로 theme_name_mapping 시드 행을 만든다.
    각 키워드를 source_theme_name 예시로 등록(mapping_rule=keyword, source=ALL).
    실제 운영에서는 여기에 소스별 exact/manual 행을 계속 추가한다.
    """
    rows = []
    for sub_id, meta in config.SUB_THEMES.items():
        macro_id = meta["macro"]
        for kw in meta["keywords"]:
            rows.append({
                "source": "ALL",
                "source_theme_name": kw,
                "sub_theme_id": sub_id,
                "sub_theme_name_kr": meta["name_kr"],
                "macro_theme_id": macro_id,
                "macro_theme_name_kr": config.macro_name_kr(macro_id),
                "mapping_confidence": "Medium",
                "mapping_rule": "keyword",
                "note": "",
            })
    df = pd.DataFrame(rows, columns=THEME_NAME_MAPPING_COLUMNS)
    # 동일 source_theme_name 중복 제거(첫 규칙 우선)
    df = df.drop_duplicates(subset=["source", "source_theme_name"], keep="first").reset_index(drop=True)
    return df


def build_stock_code_mapping_seed() -> pd.DataFrame:
    """
    stock_name -> stock_code 보정용 시드. 리포트에 등장하는 대표 종목 위주.
    종목코드가 raw에 없을 때 stock_name으로 보정 시도하는 데 사용된다.
    """
    seed = [
        ("SK하이닉스", "000660", "KOSPI"),
        ("삼성전자", "005930", "KOSPI"),
        ("한미반도체", "042700", "KOSPI"),
        ("리노공업", "058470", "KOSDAQ"),
        ("이오테크닉스", "039030", "KOSDAQ"),
        ("두산에너빌리티", "034020", "KOSPI"),
        ("한화에어로스페이스", "012450", "KOSPI"),
        ("HD한국조선해양", "009540", "KOSPI"),
        ("LG에너지솔루션", "373220", "KOSPI"),
        ("에코프로비엠", "247540", "KOSDAQ"),
        ("포스코퓨처엠", "003670", "KOSPI"),
        ("한미약품", "128940", "KOSPI"),
        ("아모레퍼시픽", "090430", "KOSPI"),
        ("하이브", "352820", "KOSPI"),
        ("LS ELECTRIC", "010120", "KOSPI"),
    ]
    now = now_iso()
    rows = [
        {"stock_name": n, "stock_code": c, "market": m, "updated_at": now, "note": "seed"}
        for (n, c, m) in seed
    ]
    return pd.DataFrame(rows, columns=STOCK_CODE_MAPPING_COLUMNS)


def write_mapping_xlsx(df: pd.DataFrame, path: Path, sheet_name: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)


def main(force: bool = False) -> None:
    config.ensure_dirs()

    # theme_name_mapping.xlsx
    if config.THEME_NAME_MAPPING_XLSX.exists() and not force:
        print(f"[skip] 이미 존재: {config.THEME_NAME_MAPPING_XLSX.name} (덮어쓰려면 --force)")
    else:
        df_theme = build_theme_name_mapping_seed()
        write_mapping_xlsx(df_theme, config.THEME_NAME_MAPPING_XLSX, "theme_name_mapping")
        print(f"[ok] 생성: {config.THEME_NAME_MAPPING_XLSX.name} (rows={len(df_theme)})")

    # stock_code_mapping.xlsx
    if config.STOCK_CODE_MAPPING_XLSX.exists() and not force:
        print(f"[skip] 이미 존재: {config.STOCK_CODE_MAPPING_XLSX.name} (덮어쓰려면 --force)")
    else:
        df_code = build_stock_code_mapping_seed()
        write_mapping_xlsx(df_code, config.STOCK_CODE_MAPPING_XLSX, "stock_code_mapping")
        print(f"[ok] 생성: {config.STOCK_CODE_MAPPING_XLSX.name} (rows={len(df_code)})")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="매핑 엑셀 파일 초기 생성")
    parser.add_argument("--force", action="store_true", help="이미 있어도 덮어쓰기")
    args = parser.parse_args()
    main(force=args.force)
