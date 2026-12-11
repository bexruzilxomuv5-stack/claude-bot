# CLAUDE.BOT ni serverga yuklaydi va 24/7 ishga tushiradi.
#
# Google Cloud / SSH kalit bilan (tekin server):
#   .\deploy.ps1 -Server 34.12.34.56 -User bexruz
# Oddiy VPS (root + parol):
#   .\deploy.ps1 -Server 1.2.3.4
#
# deploy\claudebot_key kaliti bo'lsa, u avtomatik ishlatiladi (parol so'ralmaydi).
# Yangilash uchun ham aynan shu buyruqni qayta ishga tushiring.

param(
    [Parameter(Mandatory = $true)][string]$Server,
    [string]$User = "root",
    [string]$Key = ""
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$target = "$User@$Server"
$upload = "claude-bot-upload"   # foydalanuvchining uy papkasida vaqtinchalik joy

if (-not $Key -and (Test-Path "deploy\claudebot_key")) { $Key = "deploy\claudebot_key" }
$sshOpts = @("-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30")
if ($Key) { $sshOpts += @("-i", $Key) }

foreach ($f in @("bot.py", "formatting.py", "tools.py", "media.py", "library.py", "requirements.txt", ".env", "deploy\install_vps.sh")) {
    if (-not (Test-Path $f)) { throw "$f topilmadi" }
}

Write-Host "==> 1/3 Serverga ulanilmoqda..." -ForegroundColor Cyan
ssh @sshOpts $target "mkdir -p ~/$upload/data"
if ($LASTEXITCODE -ne 0) { throw "Serverga ulanib bo'lmadi. IP, foydalanuvchi nomi va SSH kalitni tekshiring." }

Write-Host "==> 2/3 Fayllar yuklanmoqda..." -ForegroundColor Cyan
scp @sshOpts bot.py formatting.py tools.py media.py library.py requirements.txt .env deploy/install_vps.sh "${target}:~/$upload/"
if ($LASTEXITCODE -ne 0) { throw "Fayllarni yuklab bo'lmadi" }
if (Test-Path "data\chats.json") { scp @sshOpts data/chats.json "${target}:~/$upload/data/" }

Write-Host "==> 3/3 O'rnatilmoqda va ishga tushirilmoqda (3-10 daqiqa)..." -ForegroundColor Cyan
$sudo = if ($User -eq "root") { "" } else { "sudo " }
ssh @sshOpts $target "sed -i 's/\r$//' ~/$upload/install_vps.sh && ${sudo}bash ~/$upload/install_vps.sh `$HOME/$upload && rm -f ~/$upload/.env"
if ($LASTEXITCODE -ne 0) { throw "O'rnatishda xato (yuqoridagi jurnalga qarang)" }

# Kompyuterdagi bot nusxasini to'xtatamiz - ikkalasi bir vaqtda ishlasa Telegram xato beradi
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match '(^|\s|")bot\.py' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }

$keyArg = if ($Key) { "-i $Key " } else { "" }
Write-Host ""
Write-Host "Tayyor! Bot endi serverda 24/7 ishlaydi. Kompyuterni o'chirsangiz ham bo'ladi." -ForegroundColor Green
Write-Host "Jurnalni ko'rish:      ssh $keyArg$target sudo journalctl -u claude-bot -f"
Write-Host "Qayta ishga tushirish: ssh $keyArg$target sudo systemctl restart claude-bot"
