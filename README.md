# Claude — Telegram versiyasi 🤖

Telegram bot: unga yozasiz, Claude javob beradi.

**Nimalar qila oladi:**
- 🤖 **Modelni o'zi tanlaydi:** oddiy suhbatga **Haiku 5.5** (tez, juda arzon), murakkab ishga **Sonnet 5.5** (kod, matematika, tahlil, uzun matnlar).
- 🔎 **Internetdan qidiradi** (Sonnet): yangiliklar, narxlar, yangi ma'lumotlar. Javob ostida manbalarni ham ko'rsatadi.
- 🖼 **Rasm, PDF va matnli fayllarni** (txt, py, csv, json…) o'qiydi.
- ✍️ **Javobni yozilayotgan paytida ko'rsatadi**, keyin qalin yozuv, kod bloklari va ro'yxatlar bilan chiroyli formatlaydi.
- 💬 **Suhbatni eslab qoladi** — `/new` bilan tozalanadi.

## 1. Telegram bot token olish
1. Telegramda **@BotFather** ga kiring.
2. `/newbot` yozing, botga nom va username bering (oxiri `bot` bilan tugashi kerak).
3. Bergan tokenni nusxalang.
4. Bot rasmi uchun `/setuserpic` yozing.

## 2. Claude API kalit olish
1. https://console.anthropic.com ga kiring.
2. **Billing** bo'limida balans to'ldiring (masalan, $20).
3. **API Keys** → **Create Key**. Kalitni nusxalang.

## 3. Sozlash
`.env.example` faylidan nusxa olib, nomini `.env` qiling va ichiga token hamda kalitni yozing.

## 4. Ishga tushirish
`start.bat` ni ikki marta bosing, yoki:
```powershell
pip install -r requirements.txt
python bot.py
```

## Bot buyruqlari
- `/new` — suhbatni tozalash
- `/auto` — modelni bot o'zi tanlaydi (standart)
- `/sonnet` — doim Sonnet 5.5
- `/haiku` — doim Haiku 5.5
- `/stats` — qancha pul sarflangani (taxminiy)
- `/id` — Telegram ID ingiz

## 24/7 ishlatish (serverga qo'yish)

**1-yo'l: VPS server (tavsiya etiladi)**
1. VPS oling. Masalan: Hetzner, DigitalOcean, Contabo yoki O'zbekiston hostinglari.
   - Tizim: **Ubuntu 22.04 yoki 24.04**.
   - Eng kichik tarif yetarli (1 GB RAM).
2. Sizga serverning **IP manzili** va **root paroli** beriladi.
3. Shu papkada PowerShell oching va yozing:
   ```powershell
   .\deploy.ps1 -Server SERVER_IP
   ```
   Parol so'ralsa, o'zingiz kiritasiz.
4. Tamom. Bot serverda 24/7 ishlaydi, server qayta yoqilsa ham o'zi yonadi. Kompyuterdagi nusxa avtomatik to'xtatiladi.

**Yangilash:** kodni o'zgartirgach, xuddi shu buyruqni qayta ishga tushiring.

**2-yo'l: Railway / Render (Dockerfile bilan)**
- `.env` dagi qiymatlarni xizmatning **Variables** bo'limiga kiriting.
- Suhbat tarixi saqlanib qolishi uchun `/data` ga **Volume** ulang.

## Muhim
- **Ruxsat:** `.env` dagi `ALLOWED_USERS` ga o'z ID ingizni yozing. Aks holda botni topgan har kim sizning pulingizni ishlatadi.
- **Ishlash vaqti:** bot faqat kompyuter yoniq va `bot.py` ishlab turganda javob beradi. 24/7 ishlashi uchun serverga (VPS) qo'yish kerak.
- **Xotira:** suhbat tarixi xotirada turadi. Bot qayta ishga tushsa, tarix o'chadi.
- **Narx:**
  - Haiku 5.5 juda arzon.
  - Sonnet 5.5 qimmatroq: $2 / $10 (1 million token kiritish / chiqarish uchun).
  - Internet qidiruvning alohida narxi bor.
- **Qila olmaydi:** rasm yaratish va ovozli xabarlarni tushunish.
