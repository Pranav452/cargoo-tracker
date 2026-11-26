# Registers the "CargooTracker" scheduled task: runs start-tracker.ps1 at logon of the current user,
# restarts on failure, never times out. Run once (normal user PowerShell is fine):
#   powershell -ExecutionPolicy Bypass -File C:\development-manilal\cargoo-tracker\register-tracker-task.ps1
# Runs in the interactive session (needed: Playwright opens a visible Chromium window).
$script = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'start-tracker.ps1'
$user   = "$env:USERDOMAIN\$env:USERNAME"

$action   = New-ScheduledTaskAction -Execute 'powershell.exe' `
              -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
              -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
              -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName 'CargooTracker' -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description 'cargoo-tracker live carrier tracking (uvicorn :8000 + ngrok)' -Force
Write-Host "Registered. Start now with: Start-ScheduledTask -TaskName CargooTracker"
