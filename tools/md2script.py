# -*- coding: utf-8 -*-
"""
발표 스크립트 md -> 인쇄용 HTML 변환기.
이 문서에서 실제로 쓰인 마크다운 구성요소만 처리한다:
  헤딩 / 수평선 / 인용(지문·대사) / 표 / 코드펜스 / 목록 / 체크박스 / 굵게 / 인라인코드
"""
from __future__ import annotations
import html as H
import re
import sys
from pathlib import Path

SRC = Path(sys.argv[1])
DST = Path(sys.argv[2])

CSS = """
@page { size: A4 portrait; margin: 17mm 16mm 16mm 16mm; }
*{ box-sizing:border-box; }
html{ -webkit-print-color-adjust:exact; print-color-adjust:exact; }
body{
  margin:0; background:#fff; color:#1F2937;
  font-family:"Malgun Gothic","맑은 고딕",system-ui,sans-serif;
  font-size:10.8pt; line-height:1.72; letter-spacing:-.01em;
  word-break:keep-all; overflow-wrap:break-word;
}
.mono,code,pre{ font-family:Consolas,"D2Coding",ui-monospace,monospace; font-variant-numeric:tabular-nums; }

/* ---- 표지 ---- */
.cover{ page-break-after:always; padding-top:52mm; }
.cover .eyebrow{ font-size:9pt; letter-spacing:.22em; color:#1F4D8A; font-weight:700; }
.cover h1{ font-size:27pt; line-height:1.24; margin:9mm 0 6mm; letter-spacing:-.03em; }
.cover .lede{ font-size:11.5pt; color:#40506A; line-height:1.75; max-width:62ch; }
.cover .meta{ margin-top:13mm; border-top:1.6px solid #1F4D8A; padding-top:5mm;
  display:flex; gap:11mm; flex-wrap:wrap; font-size:10pt; }
.cover .meta b{ display:block; font-size:8.6pt; letter-spacing:.14em; color:#8894A6;
  font-weight:700; margin-bottom:1.6mm; }

/* ---- 헤딩 ---- */
h1.part{ font-size:16.5pt; letter-spacing:-.02em; margin:0 0 6mm;
  padding:4mm 0 3mm; border-top:2.4px solid #1F4D8A; border-bottom:1px solid #D5DCE6;
  color:#1F4D8A; page-break-before:always; page-break-after:avoid; }
h2.slide{ font-size:13pt; letter-spacing:-.02em; margin:9mm 0 3.5mm; padding-bottom:2mm;
  border-bottom:1.6px solid #1F4D8A; page-break-after:avoid;
  display:flex; justify-content:space-between; align-items:baseline; gap:6mm; }
h2.slide .t{ font-size:9.4pt; color:#fff; background:#1F4D8A; padding:.9mm 2.6mm;
  border-radius:1.5px; white-space:nowrap; font-variant-numeric:tabular-nums; }
h2.plain{ font-size:13pt; margin:9mm 0 3.5mm; padding-bottom:2mm;
  border-bottom:1.6px solid #1F4D8A; page-break-after:avoid; }
h3{ font-size:11.4pt; margin:6mm 0 2.5mm; color:#1F4D8A; page-break-after:avoid; }
h3.qa{ background:#EDF2F8; border-left:3px solid #1F4D8A; padding:2.4mm 3.4mm;
  margin:6mm 0 3mm; color:#1F2937; font-size:11.2pt; }

p{ margin:0 0 3.2mm; }
strong{ font-weight:700; color:#111827; }
code{ font-size:9.4pt; background:#F1F4F9; padding:.3mm 1.2mm; border-radius:1.5px; color:#1F4D8A; }
hr{ border:none; border-top:1px solid #E2E7EF; margin:7mm 0; }

/* ---- 지문 / 대사 ---- */
.cue{ border-left:3px solid #C9622B; background:#FCF6F1; color:#8A4A22;
  padding:2.2mm 3.4mm; margin:0 0 3.2mm; font-size:9.8pt; line-height:1.62; }
.cue b{ color:#8A4A22; }
.note{ border-left:3px solid #1F4D8A; background:#EEF3FA; color:#2C3E5C;
  padding:2.6mm 3.6mm; margin:0 0 3.6mm; font-size:9.9pt; line-height:1.68; }
.quote{ border-left:3px solid #9CA3AF; background:#F7F8FA; color:#374151;
  padding:2.8mm 3.6mm; margin:0 0 3.4mm; font-size:10.2pt; line-height:1.72; }

ul,ol{ margin:0 0 3.4mm; padding-left:5.4mm; }
li{ margin-bottom:1.5mm; }
ul.task{ list-style:none; padding-left:0; }
ul.task li{ padding-left:7mm; position:relative; }
ul.task li::before{ content:""; position:absolute; left:0; top:1.2mm;
  width:3.6mm; height:3.6mm; border:1.2px solid #94A0B2; border-radius:1px; }

table{ border-collapse:collapse; width:100%; margin:0 0 4mm; font-size:9.7pt;
  page-break-inside:avoid; }
th,td{ border-bottom:1px solid #E2E7EF; padding:1.9mm 2.4mm; text-align:left; vertical-align:top; }
th{ border-bottom:1.4px solid #1F4D8A; color:#1F4D8A; font-size:8.8pt;
  letter-spacing:.06em; font-weight:700; }
td.n,th.n{ text-align:right; font-variant-numeric:tabular-nums; }

pre{ background:#F5F7FA; border:1px solid #E2E7EF; border-left:3px solid #94A0B2;
  padding:3mm 3.6mm; margin:0 0 4mm; font-size:9pt; line-height:1.62;
  white-space:pre-wrap; page-break-inside:avoid; color:#374151; }
"""

# ---------------------------------------------------------------- inline
def inline(s: str) -> str:
    s = H.escape(s)
    s = re.sub(r'`([^`]+)`', r'<code>\1</code>', s)
    s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
    s = re.sub(r'(?<!\*)\*(?!\*)([^*]+?)(?<!\*)\*(?!\*)', r'<em>\1</em>', s)
    s = s.replace('--&gt;', '→').replace('-&gt;', '→')
    return s


def cells(row: str):
    return [c.strip() for c in row.strip().strip('|').split('|')]


def main():
    lines = SRC.read_text(encoding='utf-8').split('\n')
    out, i, n = [], 0, len(lines)
    in_code = False
    buf_code = []

    while i < n:
        raw = lines[i]
        s = raw.rstrip()

        # 코드펜스
        if s.startswith('```'):
            if in_code:
                out.append('<pre>' + H.escape('\n'.join(buf_code)) + '</pre>')
                buf_code, in_code = [], False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            buf_code.append(raw)
            i += 1
            continue

        t = s.strip()

        if not t:
            i += 1
            continue

        # 수평선
        if re.fullmatch(r'-{3,}', t):
            out.append('<hr>')
            i += 1
            continue

        # 표
        if t.startswith('|') and i + 1 < n and re.match(r'^\|[\s:|-]+\|$', lines[i + 1].strip()):
            head = cells(t)
            aligns = ['n' if c.strip().endswith(':') and '-' in c else ''
                      for c in cells(lines[i + 1].strip())]
            i += 2
            body = []
            while i < n and lines[i].strip().startswith('|'):
                body.append(cells(lines[i].strip()))
                i += 1
            th = ''.join(f'<th class="{a}">{inline(c)}</th>' for c, a in zip(head, aligns + [''] * 9))
            trs = ''
            for r in body:
                tds = ''.join(f'<td class="{a}">{inline(c)}</td>'
                              for c, a in zip(r, aligns + [''] * 9))
                trs += f'<tr>{tds}</tr>'
            out.append(f'<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>')
            continue

        # 헤딩
        m = re.match(r'^(#{1,4})\s+(.*)$', t)
        if m:
            lvl, txt = len(m.group(1)), m.group(2).strip()
            if lvl == 1:
                out.append(f'<h1 class="part">{inline(txt)}</h1>')
            elif lvl == 2:
                ms = re.match(r'^슬라이드\s*(\d+)\s*·\s*(.*?)\s*—\s*(.*)$', txt)
                if ms:
                    out.append(f'<h2 class="slide"><span>{ms.group(1)}. '
                               f'{inline(ms.group(2))}</span>'
                               f'<span class="t">{inline(ms.group(3))}</span></h2>')
                else:
                    out.append(f'<h2 class="plain">{inline(txt)}</h2>')
            else:
                cls = ' class="qa"' if re.match(r'^Q\d+\.', txt) else ''
                out.append(f'<h3{cls}>{inline(txt)}</h3>')
            i += 1
            continue

        # 인용 — 지문 / 유의사항 / 대사
        if t.startswith('>'):
            blk = []
            while i < n and lines[i].strip().startswith('>'):
                blk.append(lines[i].strip()[1:].strip())
                i += 1
            txt = ' '.join(x for x in blk if x)
            plain = re.sub(r'\*\*|\s', '', txt)
            if plain.startswith('[') or plain.startswith('발표자'):
                cls = 'note' if plain.startswith('발표자') else 'cue'
            elif txt.lstrip().startswith('"'):
                cls = 'quote'
            else:
                cls = 'quote'
            out.append(f'<div class="{cls}">{inline(txt)}</div>')
            continue

        # 목록
        if re.match(r'^([-*]|\d+\.)\s', t):
            items, task = [], t.startswith('- [ ]') or t.startswith('- [x]')
            ordered = bool(re.match(r'^\d+\.\s', t))
            while i < n:
                u = lines[i].strip()
                mm = re.match(r'^(?:[-*]|\d+\.)\s+(.*)$', u)
                if not mm:
                    break
                it = mm.group(1)
                it = re.sub(r'^\[[ x]\]\s*', '', it)
                items.append(f'<li>{inline(it)}</li>')
                i += 1
            tag = 'ol' if ordered else 'ul'
            cls = ' class="task"' if task else ''
            out.append(f'<{tag}{cls}>' + ''.join(items) + f'</{tag}>')
            continue

        # 본문 문단
        out.append(f'<p>{inline(t)}</p>')
        i += 1

    cover = """<div class="cover">
  <div class="eyebrow">PRESENTER SCRIPT · CONFIDENTIAL</div>
  <h1>테마 로테이션 전략<br>발표 스크립트</h1>
  <div class="lede">
    <code>Theme_Rotation_Deck_2026-08-14.html</code> 32장 전체의 축어 스크립트입니다.
    슬라이드별 배정 시간, 전환 문장, 강조 지점, 발표 지문, 그리고 Q&amp;A 대비 12문항을 담았습니다.
    본편 18,256자 — 330자/분 기준 약 55분 분량입니다.
  </div>
  <div class="meta">
    <div><b>대상</b>연기금 CIO · 운용역 · 자산배분위원회</div>
    <div><b>구성</b>본편 55분 + Q&amp;A 10~15분</div>
    <div><b>슬라이드</b>32장 / 6개 파트</div>
    <div><b>작성</b>2026-08-14</div>
  </div>
  <div class="cue" style="margin-top:14mm">
    <b>[읽는 법]</b> 굵은 글씨는 <strong>반드시 강조할 문장</strong>입니다.
    주황 박스는 손동작·멈춤·시선 처리 등 발표 지문이고, 회색 박스는 Q&amp;A 답변 예시입니다.
    파란 박스는 발표자만 알고 있어야 하는 유의사항입니다.
  </div>
</div>"""

    doc = ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
           '<title>테마 로테이션 전략 — 발표 스크립트</title>'
           f'<style>{CSS}</style></head><body>{cover}'
           + '\n'.join(out) + '</body></html>')
    DST.write_text(doc, encoding='utf-8')
    print(f'HTML 생성: {DST}  ({len(doc)/1024:.0f}KB)')


main()
