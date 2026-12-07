# Avtomatik ishga tushishni o'chiradi va botni to'xtatadi.
Stop-ScheduledTask -TaskName "CLAUDE.BOT" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "CLAUDE.BOT" -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' or Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'bot\.py' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }
Write-Host "Avtomatik ishga tushish o'chirildi, bot to'xtatildi."
