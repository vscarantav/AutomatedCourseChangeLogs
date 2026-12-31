Option Explicit

Dim fileSystem, shell, scriptsDirectory, projectDirectory, reportsDirectory
Dim markerPath, markerFile, todayStamp, lastRunStamp, command

Set fileSystem = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

' Resolve the project from this file so the launcher keeps working if the
' repository is moved or the Windows shortcut uses a different working folder.
scriptsDirectory = fileSystem.GetParentFolderName(WScript.ScriptFullName)
projectDirectory = fileSystem.GetParentFolderName(scriptsDirectory)

shell.CurrentDirectory = projectDirectory
reportsDirectory = fileSystem.BuildPath(projectDirectory, "reports")
command = "py.exe -3 " & Chr(34) & fileSystem.BuildPath(projectDirectory, "run.py") & Chr(34)

' Run the Term Master-vs-Master report on the first login during Week 1 of any block
' (even if Monday was missed). Outside Week 1 or once generated, this exits immediately.
' Skip Week 1 of 2027 Block 1 (2027-01-04..2027-01-10) since it was generated early;
' resume automatically as planned for 2027 Block 2 onward.
Sub RunTermReportIfDue()
    If Date >= DateSerial(2027, 1, 4) And Date <= DateSerial(2027, 1, 10) Then
        Exit Sub
    End If
    shell.Run command & " --term-report-if-due", 0, True
End Sub

' Only two automated triggers are allowed:
'   1. Weekly: first login/unlock of the day on Monday.
'   2. By term: first login/unlock during Week 1 of each scheduled term.
If Weekday(Date, vbMonday) <> 1 Then
    RunTermReportIfDue
    WScript.Quit 0
End If

' Record the Monday that was launched so later logins/unlocks on the same day are skipped.
todayStamp = Year(Date) & "-" & Right("0" & Month(Date), 2) & "-" & Right("0" & Day(Date), 2)
markerPath = fileSystem.BuildPath(reportsDirectory, ".last_monday_run")
lastRunStamp = ""

If fileSystem.FileExists(markerPath) Then
    Set markerFile = fileSystem.OpenTextFile(markerPath, 1, False)
    lastRunStamp = Trim(markerFile.ReadAll)
    markerFile.Close
End If

If lastRunStamp = todayStamp Then
    RunTermReportIfDue
    WScript.Quit 0
End If

If Not fileSystem.FolderExists(reportsDirectory) Then
    fileSystem.CreateFolder reportsDirectory
End If

' Write the marker before starting to prevent two login events from launching it twice.
Set markerFile = fileSystem.OpenTextFile(markerPath, 2, True)
markerFile.WriteLine todayStamp
markerFile.Close

' run.py fetches the current Canvas exports before generating the reports.
' Wait for completion (True) so Task Scheduler keeps the task in 'Running' state,
' ensuring MultipleInstances: IgnoreNew drops any unlock events while it is running.
shell.Run command, 0, True

