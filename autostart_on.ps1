# Botni Windows bilan birga avtomatik yoqadigan qiladi (oynasiz, orqa fonda).
# Kompyuterga kirganingizda bot o'zi yonadi, to'xtab qolsa 1 daqiqada qayta yonadi.
# O'chirish uchun: autostart_off.ps1
$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot
$pyw = Join-Path (Split-Path (& python -c "import sys; print(sys.executable)")) "pythonw.exe"
if (-not (Test-Path $pyw)) { throw "pythonw.exe topilmadi" }

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$dir\bot.py`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "CLAUDE.BOT" -Action $action -Trigger $trigger -Settings $settings `
    -Description "CLAUDE.BOT Telegram bot (avtomatik)" -Force | Out-Null
Start-ScheduledTask -TaskName "CLAUDE.BOT"
Write-Host "Tayyor: bot endi Windows bilan birga o'zi yonadi va hozir ishga tushdi." -ForegroundColor Green
