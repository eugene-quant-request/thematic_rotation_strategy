# -----------------------------------------------------------------------------
# run_weekly.ps1
# -----------------------------------------------------------------------------
# Weekly Theme Rotation Report — 작업 스케줄러용 wrapper.
# 운영 구조: 17:00 에 run_quantiwise_only.ps1 (Quantiwise 매크로 호출, ~1시간)
#            19:00 에 이 스크립트 -SkipDownload (ingest + 리포트 산출)
#
# 동작:
#   1) 프로젝트 루트로 이동
#   2) python -m src.run_weekly_update [--skip-download] 실행
#   3) stdout/stderr 를 output/logs/weekly_auto_YYYYMMDD_HHMMSS.log 에 저장
#   4) 종료 코드를 작업 스케줄러로 반환 (실패 시 history 에 빨간색)
#
# 파라미터:
#   -SkipDownload : Step 0 download_quantiwise 건너뜀. 작업스케줄러에서
#                   Quantiwise 다운로드를 별도 작업으로 분리한 경우에 사용.
#
# 수동 실행 (테스트):
#   powershell -NoProfile -ExecutionPolicy Bypass `
#     -File "C:\...\weekly-theme-report\scripts\run_weekly.ps1"
#   # 또는 다운로드 건너뛰고:
#   #   ... -File "..\run_weekly.ps1" -SkipDownload
# -----------------------------------------------------------------------------
param(
    [switch]$SkipDownload
)

$ErrorActionPreference = "Continue"
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 프로젝트 루트 (이 스크립트의 부모 폴더)
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $ProjectRoot) {
    $ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}
Set-Location $ProjectRoot

# 로그 경로
$LogDir = Join-Path $ProjectRoot "output\logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
}
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "weekly_auto_$Timestamp.log"

# Python 실행 (전체 경로 — 작업 스케줄러는 PATH 가 일반 셸과 다를 수 있음)
$PythonExe = "C:\Python314\python.exe"
if (-not (Test-Path $PythonExe)) {
    # 폴백: PATH 에서 찾기
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $PythonExe = $cmd.Source }
}

$SkipDlText = if ($SkipDownload) { "YES" } else { "NO" }
$Header = @"
========================================================================
Weekly Theme Report 자동 실행
  시각          : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
  프로젝트       : $ProjectRoot
  Python        : $PythonExe
  SkipDownload  : $SkipDlText
  로그 파일      : $LogFile
========================================================================

"@
$Header | Tee-Object -FilePath $LogFile -Append | Out-Null

# Python 인자 구성
$PyArgs = @("-m", "src.run_weekly_update")
if ($SkipDownload) {
    $PyArgs += "--skip-download"
}

# 실행 — Tee-Object 로 콘솔·파일 동시 출력
& $PythonExe @PyArgs 2>&1 | Tee-Object -FilePath $LogFile -Append
$ExitCode = $LASTEXITCODE

$Footer = @"

========================================================================
종료 : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')   exit code : $ExitCode
========================================================================
"@
$Footer | Tee-Object -FilePath $LogFile -Append | Out-Null

exit $ExitCode
