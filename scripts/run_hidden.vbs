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

' A later logon or unlock can reopen a dismissed review without running exports.
Sub ReopenPendingReview()
    Dim queuePath
    queuePath = fileSystem.BuildPath(reportsDirectory, "course_link_reviews.json")
    If fileSystem.FileExists(queuePath) Then
        shell.Run command & " --review-links", 0, False
    End If
End Sub

' Run the Term Master-vs-Master report on the first login during Week 1 of any block
' (even if Monday was missed). Outside Week 1 or once generated, this exits immediately.
Sub RunTermReportIfDue()
    shell.Run command & " --term-report-if-due", 0, True
End Sub

' The Startup shortcut is opened at every login. Only run the weekly job on Monday.
If Weekday(Date, vbMonday) <> 1 Then
    ReopenPendingReview
    RunTermReportIfDue
    WScript.Quit 0
End If

' Record the Monday that was launched so later logins on the same day are skipped.
todayStamp = Year(Date) & "-" & Right("0" & Month(Date), 2) & "-" & Right("0" & Day(Date), 2)
markerPath = fileSystem.BuildPath(reportsDirectory, ".last_monday_run")
lastRunStamp = ""

If fileSystem.FileExists(markerPath) Then
    Set markerFile = fileSystem.OpenTextFile(markerPath, 1, False)
    lastRunStamp = Trim(markerFile.ReadAll)
    markerFile.Close
End If

If lastRunStamp = todayStamp Then
    ReopenPendingReview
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

