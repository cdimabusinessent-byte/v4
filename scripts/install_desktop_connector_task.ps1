# Register a scheduled task that starts the Beacon desktop connector at logon.
param(
    [string]$ProjectPath = "C:\Users\21\.config\freebuff-desktop\local-projects\340e5fb3-7c7a-4f10-aaa6-8a492015581c\v4",
    [string]$TaskName = "BeaconDesktopConnector"
)

$python = (Get-Command python).Source
$action = New-ScheduledTaskAction -Execute $python -Argument "-m app.desktop_connector" -WorkingDirectory $ProjectPath
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Registered task $TaskName"
