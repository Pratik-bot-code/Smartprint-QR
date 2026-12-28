# SmartPrint QR Windows Print Agent - Startup Registration Script
param(
    [string]$ExecutablePath = "$PSScriptRoot\..\dist\SmartPrintQRAgent.exe"
)

$TaskName = "SmartPrintQRPrintAgent"
if (-not (Test-Path $ExecutablePath)) {
    Write-Host "Executable not found at $ExecutablePath. Build with PyInstaller first or pass -ExecutablePath."
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $ExecutablePath -Argument "--run"
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "SmartPrint QR Automatic Print Agent" -Force
Write-Host "Registered Windows Startup Task '$TaskName' successfully."
