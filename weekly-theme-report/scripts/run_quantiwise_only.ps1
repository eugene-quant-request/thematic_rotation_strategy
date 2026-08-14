# -----------------------------------------------------------------------------
# run_quantiwise_only.ps1
# -----------------------------------------------------------------------------
# Quantiwise 매크로(RefreshQuantiwise)만 호출하는 wrapper.
# 운영: 매주 금요일 17:00 자동 실행 → Excel COM 으로 매크로 trigger → ~1시간 소요.
#       19:00 에 별도 작업스케줄러가 run_weekly.ps1 -SkipDownload 호출하여
#       ingest + 리포트 산출 단계 실행.
#
# 매크로 자체가 1시간 정도 걸리므로 이 스크립트도 거의 1시간 블록됨.
# 끝나면 ../rawdata/quantiwise_update.xlsm 의 데이터가 갱신된 상태.
#
# 수동 실행 (테스트):
#   powershell -NoProfile -ExecutionPolicy Bypass `
#     -File "C:\...\weekly-theme-report\scripts\run_quantiwise_only.ps1"
# -----------------------------------------------------------------------------
$ErrorActionPreference = "Continue"
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 프로젝트 루트
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $ProjectRoot) {
    $ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}
Set-Location $ProjectRoot

$LogDir = Join-Path $ProjectRoot "output\logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
}
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "quantiwise_$Timestamp.log"

# Python 실행 파일
$PythonExe = "C:\Python314\python.exe"
if (-not (Test-Path $PythonExe)) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $PythonExe = $cmd.Source }
}

$Header = @"
========================================================================
Quantiwise 자동 다운로드 (매크로 RefreshQuantiwise 호출만)
  시각        : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
  프로젝트     : $ProjectRoot
  Python      : $PythonExe
  로그 파일    : $LogFile
  예상 소요    : ~1시간 (Quantiwise add-in 응답 시간 의존)
========================================================================

"@
$Header | Tee-Object -FilePath $LogFile -Append | Out-Null

# scripts\download_quantiwise.py 호출
& $PythonExe "scripts\download_quantiwise.py" 2>&1 | Tee-Object -FilePath $LogFile -Append
$ExitCode = $LASTEXITCODE

$Footer = @"

========================================================================
종료 : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')   exit code : $ExitCode
========================================================================
"@
$Footer | Tee-Object -FilePath $LogFile -Append | Out-Null

exit $ExitCode
