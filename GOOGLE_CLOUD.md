# Botni Google Cloud tekin serveriga qo'yish

## 1. Akkaunt ochish
1. https://console.cloud.google.com saytiga Google akkauntingiz bilan kiring.
2. **"Start free" / "Bepul boshlash"** ni bosing va karta ma'lumotlarini kiriting.
   - Karta faqat tekshirish uchun so'raladi.
   - Yangi akkauntga 90 kunlik sinov krediti beriladi.

## 2. Server yaratish
**Compute Engine → VM instances → Create instance** bo'limiga kiring. API'ni yoqishni so'rasa, **Enable** bosing.

Keyin quyidagilarni tanlang:

| Maydon | Qiymat |
|---|---|
| Name | `claude-bot` |
| Region | **us-central1 (Iowa)** (yoki us-west1 / us-east1, faqat shu 3 tasi tekin) |
| Machine type | **E2 → e2-micro** |
| OS and storage → Change | **Ubuntu**, **Ubuntu 24.04 LTS (x86/64)**, disk turi **Standard persistent disk**, hajmi **30 GB** |
| Security → Manage access → **Add manually generated SSH keys** | `deploy\claudebot_key.pub` faylidagi qatorni to'liq nusxalab qo'ying |

**Create** ni bosing. Server tayyor bo'lgach, **External IP** manzilini nusxalang.

## 3. Botni yuklash
Shu papkada PowerShell oching va yozing (`IP_MANZIL` o'rniga serveringiz IP'sini qo'ying):
```powershell
.\deploy.ps1 -Server IP_MANZIL -User claudebot
```
Skript 3–10 daqiqada hammasini o'rnatadi. Oxirida **"Bot ishga tushdi"** degan yozuv chiqadi.

## Muhim
- Tekin bo'lishi uchun aynan **e2-micro**, **AQSh regioni** va **Standard disk (30 GB gacha)** tanlang.
- **Billing → Budgets & alerts** bo'limida $1 lik byudjet ogohlantirishini qo'ying. Biror narsa pullik bo'lib qolsa, darhol bilasiz.
- `deploy\claudebot_key` serverga kirish kaliti. Uni hech kimga bermang.
