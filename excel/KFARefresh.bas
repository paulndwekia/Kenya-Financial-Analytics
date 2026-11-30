Attribute VB_Name = "KFARefresh"
Option Explicit

' Refreshes only the workbook's declared Power Query connection.
' This macro does not run shell commands, access files, or transmit workbook contents.
Public Sub RefreshLiveMarketData()
    Dim startSheet As Worksheet

    On Error GoTo RefreshFailed
    Set startSheet = ThisWorkbook.Worksheets("Start Here")
    startSheet.Range("D5").Value = "Refreshing live market data..."
    Application.StatusBar = "Kenya Financial Analytics: refreshing market data..."
    ThisWorkbook.RefreshAll
    Application.CalculateUntilAsyncQueriesDone
    Application.CalculateFullRebuild
    startSheet.Range("D5").Value = "Last refreshed: " & Format(Now(), "dd-mmm-yyyy hh:mm:ss")
    Application.StatusBar = False
    Exit Sub

RefreshFailed:
    startSheet.Range("D5").Value = "Refresh failed - check internet and Power Query permissions."
    Application.StatusBar = False
    MsgBox "Market data could not be refreshed. Check your internet connection and the Power Query Anonymous permission, then try again." & vbCrLf & vbCrLf & Err.Description, vbExclamation, "Kenya Financial Analytics"
End Sub
