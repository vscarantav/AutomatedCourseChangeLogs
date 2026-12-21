# Registers the Windows Scheduled Task to run Canvas Course Change Log Automator
# Triggers on both user logon and workstation unlock.
# run_hidden.vbs enforces only two automated schedules:
#   1. Weekly: first login/unlock on Mondays.
#   2. By term: first login/unlock during Week 1 of each scheduled term.

$taskName = "CanvasCourseChangeLogAutomator"
$projectDir = (Resolve-Path (Join-Path -Path $PSScriptRoot -ChildPath "..")).Path
$vbsScriptPath = Join-Path -Path $PSScriptRoot -ChildPath "run_hidden.vbs"

$taskService = New-Object -ComObject Schedule.Service
$taskService.Connect()
$rootFolder = $taskService.GetFolder("\")
$taskDef = $taskService.NewTask(0)
$taskDef.RegistrationInfo.Description = "Runs Canvas Course Change Log Automator weekly (Monday first login/unlock) and by term (Week 1 first login/unlock)."
$taskDef.Principal.UserId = "$env:USERDOMAIN\$env:USERNAME"
$taskDef.Principal.LogonType = 3 # TASK_LOGON_INTERACTIVE_TOKEN

# Trigger 1: User Logon
$logonTrigger = $taskDef.Triggers.Create(9) # TASK_TRIGGER_LOGON
$logonTrigger.UserId = "$env:USERDOMAIN\$env:USERNAME"

# Trigger 2: Workstation Unlock
$unlockTrigger = $taskDef.Triggers.Create(11) # TASK_TRIGGER_SESSION_STATE_CHANGE
$unlockTrigger.StateChange = 8 # TASK_SESSION_UNLOCK
$unlockTrigger.UserId = "$env:USERDOMAIN\$env:USERNAME"

# Settings: Allow running on battery, max execution limit 2 hours
$taskDef.Settings.DisallowStartIfOnBatteries = $false
$taskDef.Settings.StopIfGoingOnBatteries = $false
$taskDef.Settings.ExecutionTimeLimit = "PT2H"

# Action: Launch run_hidden.vbs via wscript.exe
$action = $taskDef.Actions.Create(0) # TASK_ACTION_EXEC
$action.Path = "wscript.exe"
$action.Arguments = "`"$vbsScriptPath`""
$action.WorkingDirectory = $projectDir

# Register or update task
# TASK_CREATE_OR_UPDATE = 6, TASK_LOGON_INTERACTIVE_TOKEN = 3
$task = $rootFolder.RegisterTaskDefinition($taskName, $taskDef, 6, $null, $null, 3)

# Remove legacy startup shortcut if present to prevent double launches
$startupShortcut = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\CanvasCourseChangeLogAutomator.lnk"
if (Test-Path $startupShortcut) {
    Remove-Item $startupShortcut -Force
    Write-Host "Removed legacy Startup folder shortcut."
}

Write-Host "Task '$taskName' registered successfully with Logon and Workstation Unlock triggers."
Write-Host "Triggers: User Logon + Workstation Unlock"
Write-Host "Target: $vbsScriptPath"

