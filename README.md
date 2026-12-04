# Turnir bot (play-off)

## 1. Telegram
@BotFather -> /newbot -> tokenni oling.

## 2. Supabase
1. New project yarating, database password'ni saqlang.
2. Connect tugmasi -> **Session pooler** connection string'ni oling
   (Direct connection IPv6 bo'lgani uchun Render'da ulanmasligi mumkin).
3. `[YOUR-PASSWORD]` o'rniga parolni yozing. Parolda `@ # / :` bo'lsa, URL-encode qiling.

Jadvallar bot birinchi ishga tushganda o'zi yaratiladi (`schema.sql`).

## 3. Render
1. Kodni GitHub'ga yuklang (`.env` yuklanmaydi).
2. Render -> New -> Web Service -> repo'ni tanlang.
   Build: `pip install -r requirements.txt`, Start: `python bot.py`
3. Environment: `BOT_TOKEN`, `DATABASE_URL`, `ADMIN_IDS`.
4. Botga `/id` yozib ID'ingizni biling, `ADMIN_IDS` ga qo'ying
   (bir nechta admin: `111,222`). Keyin botga `/start` bosing.

**Free plan:** HTTP so'rov kelmasa servis uxlab qoladi va bot javob bermaydi.
UptimeRobot kabi xizmat bilan servis URL'ini har 5-10 daqiqada ping qiling.
Bitta token bilan faqat bitta nusxa ishlasin (lokal + Render birga bo'lmasin).

## Lokal ishga tushirish
    pip install -r requirements.txt
    cp .env.example .env   # to'ldiring
    python bot.py

## Ishlatish
Admin panel (pastki tugmalar): O'yinchi qo'shish -> Qur'a tashlash (qatnashchilarni belgilash)
-> O'yinlar -> Boshlash / gol / hisob yozib tugatish.
"O'zaro hisob" va "Kubok +/-" orqali tahrirlanadi. Xabarlar boshida o'chiq.
