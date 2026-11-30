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

' The Startup shortcut is opened at every login. Only continue on Monday.
If Weekday(Date, vbMonday) <> 1 Then
    WScript.Quit 0
End If

' Record the Monday that was launched so later logins on the same day are skipped.
todayStamp = Year(Date) & "-" & Right("0" & Month(Date), 2) & "-" & Right("0" & Day(Date), 2)
reportsDirectory = fileSystem.BuildPath(projectDirectory, "reports")
markerPath = fileSystem.BuildPath(reportsDirectory, ".last_monday_run")
lastRunStamp = ""

If fileSystem.FileExists(markerPath) Then
    Set markerFile = fileSystem.OpenTextFile(markerPath, 1, False)
    lastRunStamp = Trim(markerFile.ReadAll)
    markerFile.Close
End If

If lastRunStamp = todayStamp Then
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
command = "py.exe -3 " & Chr(34) & fileSystem.BuildPath(projectDirectory, "run.py") & Chr(34)
shell.Run command, 0, True

