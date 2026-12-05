import asyncio
import logging
import os
import sys
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ErrorEvent, MenuButtonWebApp, Message, WebAppInfo
from aiohttp import ClientSession, ClientTimeout, web

import db
import views as v
import webapp
from admin import ADMIN_IDS, admin, notifier, show

logging.basicConfig(level=logging.INFO)

PING_INTERVAL = 600  # soniya (Render 15 daqiqada uxlatadi)

public = Router()


# ================= FOYDALANUVCHI (faqat ko'rish) =================

@public.message(CommandStart())
async def start(msg: Message, state: FSMContext):
    await state.clear()
    await db.add_user(msg.from_user.id, msg.from_user.full_name)
    await msg.answer(
        "Assalomu alaykum! ⚽\nTurnir jadvali va statistikani shu yerda ko'rasiz.",
        reply_markup=v.main_menu(msg.from_user.id in ADMIN_IDS),
    )


@public.message(Command("id"))
async def my_id(msg: Message):
    await msg.answer(f"Sizning ID: <code>{msg.from_user.id}</code>")


@public.message(F.text == v.BRACKET)
async def show_bracket(msg: Message):
    items = await db.shown_tournaments()
    if not items:
        return await msg.answer("Hali turnir yo'q")
    for t in items:
        for part in await v.bracket(t["id"], t["name"]):
            await msg.answer(part)


@public.message(F.text == v.LIVE)
async def show_live(msg: Message):
    live = [m for m in await db.open_matches() if m["status"] == "live"]
    if not live:
        return await msg.answer("Hozir jonli o'yin yo'q")
    for m in live:
        goals = ", ".join(escape(g["name"]) for g in await db.match_goals(m["id"]))
        await msg.answer(f"🔴 {v.score(m)}{v.clock(m['started_at'])}" + (f"\nGollar: {goals}" if goals else ""))


async def ranking(msg: Message, title: str, rows, icon: str):
    if not rows:
        return await msg.answer("Hali ma'lumot yo'q")
    lines = [f"{i}. {escape(r['name'])} — {r['n']} {icon}" for i, r in enumerate(rows, 1)]
    for part in v.chunks([f"<b>{title}</b>\n", *lines]):
        await msg.answer(part)


@public.message(F.text == v.CUPS)
async def show_cups(msg: Message):
    await ranking(msg, "Kuboklar", await db.cups(), "🏆")


@public.message(F.text == v.SCORERS)
async def show_scorers(msg: Message):
    await ranking(msg, "To'purarlar", await db.scorers(), "⚽")


# Telegram klaviaturasi 100 tagacha tugmaga ruxsat beradi
@public.message(F.text == v.PROFILE)
async def pick_player(msg: Message):
    items = await db.players(only_active=False)
    if not items:
        return await msg.answer("Hali o'yinchi yo'q")
    await msg.answer("O'yinchini tanlang:", reply_markup=v.grid(items[:100], "s:p"))


@public.callback_query(F.data.startswith("s:p:"))
async def show_player(call: CallbackQuery):
    pid = int(call.data.split(":")[2])
    p, s = await db.player(pid), await db.player_stats(pid)
    await call.message.answer(
        f"👤 <b>{escape(p['name'])}</b>\n\n"
        f"🏆 Kuboklar: {s['cups']}\n"
        f"🎮 O'yinlar: {s['games']}\n"
        f"✅ G'alaba: {s['wins']}\n"
        f"➖ Durang: {s['draws']}\n"
        f"❌ Mag'lubiyat: {s['losses']}\n"
        f"⚽ Urgan gollari: {s['gf']}\n"
        f"🥅 O'tkazib yuborgani: {s['ga']}"
    )
    await call.answer()


@public.message(F.text == v.H2H)
async def pick_first(msg: Message):
    items = await db.players(only_active=False)
    if len(items) < 2:
        return await msg.answer("Kamida 2 ta o'yinchi kerak")
    await msg.answer("Birinchi o'yinchi:", reply_markup=v.grid(items[:100], "s:a"))


@public.callback_query(F.data.startswith("s:a:"))
async def pick_second(call: CallbackQuery):
    first = int(call.data.split(":")[2])
    items = [p for p in await db.players(only_active=False) if p["id"] != first]
    await show(call, "Ikkinchi o'yinchi:", v.grid(items[:100], f"s:b:{first}"))
    await call.answer()


@public.callback_query(F.data.startswith("s:b:"))
async def show_h2h(call: CallbackQuery):
    a, b = map(int, call.data.split(":")[2:])
    pa, pb = await db.player(a), await db.player(b)
    na, nb = escape(pa["name"]), escape(pb["name"])
    games = await db.head_to_head(a, b)
    if not games:
        await show(call, f"{na} va {nb} hali o'ynamagan")
        return await call.answer()

    wins_a = sum(g["winner_id"] == a for g in games)
    wins_b = sum(g["winner_id"] == b for g in games)
    goals_a = goals_b = 0
    history = []
    for g in games:
        # hisobni har doim "birinchi tanlangan : ikkinchi" tartibida ko'rsatamiz
        x, y = (g["score1"], g["score2"]) if g["p1_id"] == a else (g["score2"], g["score1"])
        goals_a, goals_b = goals_a + x, goals_b + y
        pen = f" (pen. {na if g['winner_id'] == a else nb})" if g["penalty"] else ""
        history.append(f"• {x}:{y}{pen} — {escape(g['tname'])}{v.clock(g['started_at'])}")

    await show(call, (
        f"🤝 <b>{na} — {nb}</b>\n\n"
        f"O'yinlar: {len(games)}\n"
        f"G'alabalar: {wins_a} — {wins_b}\n"
        f"Duranglar: {len(games) - wins_a - wins_b}\n"
        f"Gollar: {goals_a} — {goals_b}\n\n"
        "Oxirgi o'yinlar:\n" + "\n".join(history[:10])
    ))
    await call.answer()


# ================= ISHGA TUSHIRISH =================

async def on_error(event: ErrorEvent):
    call = event.update.callback_query
    if isinstance(event.exception, db.TurnirError):
        if call:
            await call.answer(str(event.exception), show_alert=True)
        elif event.update.message:
            await event.update.message.answer(f"⚠️ {escape(str(event.exception), quote=False)}")
        return
    logging.error("Xato", exc_info=event.exception)
    if call:
        await call.answer("Xatolik yuz berdi", show_alert=True)


async def health(_):
    return web.Response(text="OK")


async def web_server(token: str):
    """Render Web Service port ochilishini talab qiladi."""
    app = web.Application()
    app.router.add_get("/", health)
    webapp.setup(app, token)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 10000))).start()


async def keep_alive(url: str):
    """Servis uxlab qolmasligi uchun o'z public URL'iga muntazam so'rov yuboradi."""
    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        while True:
            await asyncio.sleep(PING_INTERVAL)
            try:
                async with session.get(url) as response:
                    logging.info("Ping %s -> %s", url, response.status)
            except Exception as e:
                logging.warning("Ping xatosi: %r", e)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_routers(admin, public)
    dp.errors.register(on_error)
    return dp


def env(name: str) -> str:
    value = os.getenv(name, "").strip().strip("\"'").strip()
    if not value:
        sys.exit(f"XATO: {name} kiritilmagan (Render -> Environment)")
    return value


async def main():
    token, dsn = env("BOT_TOKEN"), env("DATABASE_URL")
    if not dsn.startswith(("postgresql://", "postgres://")):
        sys.exit("XATO: DATABASE_URL postgresql:// bilan boshlanishi kerak (https:// emas)")
    if "[YOUR-PASSWORD]" in dsn:
        sys.exit("XATO: DATABASE_URL da [YOUR-PASSWORD] o'rniga parolni yozing")
    if not ADMIN_IDS:
        logging.warning("ADMIN_IDS bo'sh: /id orqali ID'ingizni bilib, env'ga yozing")

    await web_server(token)
    try:
        await db.connect(dsn)
    except Exception as e:
        logging.exception("Bazaga ulanib bo'lmadi")
        sys.exit(f"XATO: bazaga ulanib bo'lmadi ({type(e).__name__}). "
                 "Session pooler string va parolni tekshiring")

    try:
        bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
        await bot.delete_webhook()
    except Exception as e:
        sys.exit(f"XATO: Telegram'ga ulanib bo'lmadi ({type(e).__name__}). BOT_TOKEN ni tekshiring")

    tasks = [asyncio.create_task(notifier(bot))]
    url = os.getenv("RENDER_EXTERNAL_URL")  # Render buni o'zi beradi
    if url:
        tasks.append(asyncio.create_task(keep_alive(url)))
        try:  # chatdagi "Menu" o'rnida mini web tugmasi chiqadi
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Turnir", web_app=WebAppInfo(url=f"{url}/app")))
        except Exception:
            logging.exception("Mini web tugmasi o'rnatilmadi")
    try:
        await build_dispatcher().start_polling(bot)
    finally:
        for task in tasks:
            task.cancel()
        await db.pool.close()


if __name__ == "__main__":
    asyncio.run(main())
