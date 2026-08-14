Attribute VB_Name = "QuantiwiseAutomation"
'==============================================================================
' QuantiwiseAutomation
' -----------------------------------------------------------------------------
' Weekly Theme Rotation Report - Quantiwise 데이터 자동 갱신 매크로.
'
' 사용법:
'   1) ..\rawdata\quantiwise_update.xlsm 을 Excel 에서 연다
'   2) Alt + F11 (VBA Editor) → 파일 > 파일 가져오기 → 이 .bas 선택
'      (또는: 표준 모듈 추가 후 이 파일 내용 통째로 복사·붙여넣기)
'   3) Ctrl + S 로 .xlsm 저장 (매크로 보존)
'   4) F5 로 RefreshQuantiwise 수동 실행해 작동 검증
'   5) 이후 Python (download_quantiwise.py) 이 같은 매크로를 호출
'
' 동작:
'   각 시트의 A1 셀에 있는 "Refresh" 하이퍼링크를 차례로 Follow →
'   Quantiwise add-in 이 비동기로 데이터 갱신 → 응답 대기 → 다음 시트.
'   마지막에 ThisWorkbook.Save 로 갱신 내용을 .xlsm 에 영구 저장.
'
' Python 호출:
'   excel.Application.Run "'quantiwise_update.xlsm'!RefreshQuantiwise"
'==============================================================================
Option Explicit

' Quantiwise add-in 응답 대기 시간(초). 시트당 적용.
' 너무 짧으면 데이터가 다 안 받아진 채로 다음 시트로 넘어감.
' 시트 영역이 크거나 망 상태에 따라 30~60 권장.
Private Const REFRESH_WAIT_SEC As Long = 30

' 매크로 진입점. Python 이 이 이름으로 Run.
Public Sub RefreshQuantiwise()
    Dim t0 As Double: t0 = Timer

    Dim oldScreen As Boolean: oldScreen = Application.ScreenUpdating
    Dim oldAlerts As Boolean: oldAlerts = Application.DisplayAlerts
    Application.ScreenUpdating = False
    Application.DisplayAlerts = False

    ' 처리할 시트(ingest_quantiwise.SHEET_TO_COL 과 일치)
    Dim shts As Variant
    shts = Array("종가", "거래대금", "시가총액", _
                  "외국인순매수", "기관순매수", "개인순매수", _
                  "공매도잔고", "KOSPI_KOSDAQ")

    Dim s As Variant
    Dim refreshedAt As Date
    For Each s In shts
        Application.StatusBar = "Quantiwise refresh: " & s & "  (" & Format(Now, "hh:mm:ss") & ")"
        Debug.Print Format(Now, "hh:mm:ss") & " refresh start: " & s

        ' === 핵심: 사용자 예시 패턴 — A1 의 Refresh 하이퍼링크 Follow ===
        On Error GoTo SheetError
        Sheets(CStr(s)).Range("A1").Hyperlinks(1).Follow _
            NewWindow:=False, AddHistory:=True
        On Error GoTo 0

        ' add-in 비동기 응답 대기
        refreshedAt = Now + TimeSerial(0, 0, REFRESH_WAIT_SEC)
        Application.Wait refreshedAt

        ' 동기 재계산 마저 끝낼 시간
        Do While Application.CalculationState <> xlDone
            DoEvents
        Loop

        Debug.Print Format(Now, "hh:mm:ss") & " refresh done: " & s
    Next s

    Application.StatusBar = "Quantiwise refresh: saving..."
    ThisWorkbook.Save

    Application.StatusBar = False
    Application.DisplayAlerts = oldAlerts
    Application.ScreenUpdating = oldScreen

    Debug.Print "[QuantiwiseAutomation] RefreshQuantiwise 완료 " & _
                "(" & Format(Timer - t0, "0.0") & "s, saved at " & Format(Now, "yyyy-mm-dd hh:nn:ss") & ")"
    Exit Sub

SheetError:
    Application.StatusBar = False
    Application.DisplayAlerts = oldAlerts
    Application.ScreenUpdating = oldScreen
    Err.Raise vbObjectError + 513, "RefreshQuantiwise", _
        "시트 '" & s & "' 의 A1 하이퍼링크 Follow 실패 — " & _
        "Quantiwise add-in 로그인 또는 시트 구조 확인 필요. 원인: " & Err.Description
End Sub


' (참고용) 단일 시트만 refresh 하고 싶을 때 — 디버깅용
Public Sub RefreshOne(sheetName As String)
    Sheets(sheetName).Range("A1").Hyperlinks(1).Follow _
        NewWindow:=False, AddHistory:=True
    Application.Wait Now + TimeSerial(0, 0, REFRESH_WAIT_SEC)
    Do While Application.CalculationState <> xlDone
        DoEvents
    Loop
    Debug.Print "[RefreshOne] " & sheetName & " 완료"
End Sub
