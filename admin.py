"""Admin paneli: pastki tugmalar, o'yin boshqaruvi va tahrirlash."""
import asyncio
import logging
import os
import re
from html import escape

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from dotenv import load_dotenv

import db
import views as v

load_dotenv()

# bo'shliq, qo'shtirnoq yoki vergul bilan yozilsa ham ishlaydi
ADMIN_IDS = {int(x) for x in re.findall(r"\d+", os.getenv("ADMIN_IDS", ""))}

admin = Router()
admin.message.filter(F.from_user.id.in_(ADMIN_IDS))
admin.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))


class Form(StatesGroup):
    player_names = State()
    selecting = State()        # qur'a uchun o'yinchi belgilash
    score = State()            # aniq hisob kiritish


# ---------- foydalanuvchilarga xabar ----------

# Xabarlar bitta navbatdan ketadi: tartib saqlanadi va admin kutib qolmaydi
outbox: asyncio.Queue[str] = asyncio.Queue()


async def notify(text: str):
    """Faqat admin xabarlarni yoqqan bo'lsa yuboriladi (boshida o'chiq)."""
    if await db.notifications_on():
        outbox.put_nowait(text)


async def notifier(bot: Bot):
    while True:
        text = await outbox.get()
        try:
            for uid in await db.user_ids():
                await send_one(bot, uid, text)
                await asyncio.sleep(0.05)  # Telegram limitiga tushmaslik uchun
        except Exception:
            logging.exception("Xabar tarqatishda xato")


async def send_one(bot: Bot, uid: int, text: str):
    for _ in range(3):
        try:
            await bot.send_message(uid, text)
            return
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except TelegramForbiddenError:
            await db.block_user(uid)
            return
        except Exception:
            logging.exception("%s ga yuborilmadi", uid)
            return


async def show(call: CallbackQuery, text: str, markup=None):
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


async def menu():
    return v.admin_menu(await db.notifications_on())


# ================= PASTKI TUGMALAR =================
# Bu handlerlar matn kiritish handlerlaridan oldin turishi shart.

@admin.message(F.text.in_(v.USER_BUTTONS))
async def leave_input(msg: Message, state: FSMContext):
    await state.clear()
    raise SkipHandler


@admin.message(Command("admin", "cancel"))
@admin.message(F.text == v.ADMIN)
async def admin_panel(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("⚙️ Admin panel", reply_markup=await menu())


@admin.message(F.text == v.A_BACK)
async def back(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Asosiy menyu", reply_markup=v.main_menu(True))


@admin.message(F.text.in_({v.A_NOTIFY_ON, v.A_NOTIFY_OFF}))
async def toggle_notify(msg: Message, state: FSMContext):
    await state.clear()
    on = msg.text == v.A_NOTIFY_OFF  # tugma joriy holatni ko'rsatadi
    await db.set_notifications(on)
    text = "Foydalanuvchilarga xabar yuboriladi 🔔" if on else "Foydalanuvchilarga xabar bormaydi 🔕"
    await msg.answer(text, reply_markup=await menu())


@admin.message(F.text == v.A_ADD)
async def ask_players(msg: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Form.player_names)
    await msg.answer(
        "O'yinchi ismini yozing. Bir nechta bo'lsa, har birini yangi qatorga.\n/cancel — bekor qilish"
    )


async def players_view():
    items = await db.players()
    if not items:
        return "Ro'yxat bo'sh", None
    return (f"👥 O'yinchilar: {len(items)} ta\nO'chirish uchun ismini bosing.",
            v.grid(items[:100], "a:del"))


@admin.message(F.text == v.A_PLAYERS)
async def list_players(msg: Message, state: FSMContext):
    await state.clear()
    text, markup = await players_view()
    await msg.answer(text, reply_markup=markup)


def selection_kb(items, selected: list[int], manual: bool):
    def mark(pid):
        if pid not in selected:
            return "⬜ "
        return f"{selected.index(pid) + 1}. " if manual else "✅ "

    buttons = [(mark(p["id"]) + p["name"], f"d:t:{p['id']}") for p in items]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    action = "✅ Turnirni tuzish" if manual else "🎲 Qur'a tashlash"
    return v.kb(
        *rows,
        [("☑️ Hammasi", "d:all"), ("✖️ Tozalash", "d:none")],
        [(f"{action} ({len(selected)})", "d:go")],
    )


def selection_text(items, selected: list[int], manual: bool) -> str:
    if not manual:
        return "Turnirda qatnashadiganlarni belgilang:"
    text = ("O'yinchilarni juftlik tartibida bosing: 1—2, 3—4, ...\n"
            "Ortib qolgan oxirgilari raqibsiz o'tadi.")
    names = {p["id"]: p["name"] for p in items}
    picked = [escape(names[i]) for i in selected if i in names]
    if len(picked) < 2:
        return text
    size = 2
    while size < len(picked):
        size *= 2
    paired = len(picked) - (size - len(picked))  # juftlikda o'ynaydiganlar soni
    lines = [f"{i // 2 + 1}) {picked[i]} — {picked[i + 1]}" for i in range(0, paired, 2)]
    lines += [f"⏭ {n} (raqibsiz)" for n in picked[paired:]]
    return text + "\n\n" + "\n".join(lines)


@admin.message(F.text.in_({v.A_DRAW, v.A_MANUAL}))
async def start_selection(msg: Message, state: FSMContext):
    await state.clear()
    items = await db.players()
    if len(items) < 2:
        return await msg.answer("Kamida 2 ta o'yinchi kerak")
    manual = msg.text == v.A_MANUAL
    await state.set_state(Form.selecting)
    await state.update_data(selected=[], manual=manual)
    await msg.answer(selection_text(items[:96], [], manual),
                     reply_markup=selection_kb(items[:96], [], manual))


async def matches_view():
    items = await db.open_matches()
    if not items:
        return "O'ynaladigan o'yin yo'q", None
    rows = [[(f"{'🔴 ' if m['status'] == 'live' else ''}{m['p1']} — {m['p2']} ({m['tname']})", f"m:open:{m['id']}")]
            for m in items[:40]]
    return "O'yinni tanlang:", v.kb(*rows)


@admin.message(F.text == v.A_MATCHES)
async def list_matches(msg: Message, state: FSMContext):
    await state.clear()
    text, markup = await matches_view()
    await msg.answer(text, reply_markup=markup)


@admin.message(F.text == v.A_H2H)
async def edit_h2h(msg: Message, state: FSMContext):
    await state.clear()
    items = await db.players(only_active=False)
    if len(items) < 2:
        return await msg.answer("Kamida 2 ta o'yinchi kerak")
    await msg.answer("Birinchi o'yinchi:", reply_markup=v.grid(items[:100], "e:a"))


@admin.message(F.text == v.A_CUPS)
async def edit_cups(msg: Message, state: FSMContext):
    await state.clear()
    items = await db.players(only_active=False)
    if not items:
        return await msg.answer("Hali o'yinchi yo'q")
    await msg.answer("Kimning kubogini o'zgartirasiz?", reply_markup=v.grid(items[:100], "c:p"))


@admin.message(F.text == v.A_CANCEL)
async def ask_cancel(msg: Message, state: FSMContext):
    await state.clear()
    items = await db.active_tournaments()
    if not items:
        return await msg.answer("Faol turnir yo'q")
    await msg.answer(
        "Qaysi turnir bekor qilinsin? Uning o'yinlari statistikaga kirmaydi.",
        reply_markup=v.kb(*[[(f"❌ {t['name']}", f"a:cx:{t['id']}")] for t in items[-20:]],
                          [("Yopish", "a:close")]))


# ================= MATN KIRITISH =================

@admin.message(Form.player_names, F.text, ~F.text.startswith("/"))
async def save_players(msg: Message, state: FSMContext):
    report = []
    for name in filter(None, (" ".join(s.split()) for s in msg.text.splitlines())):
        if len(name) > 30:
            report.append(f"⚠️ Juda uzun: {escape(name[:30])}…")
            continue
        try:
            await db.add_player(name)
            report.append(f"✅ {escape(name)}")
        except db.TurnirError as e:
            report.append(f"⚠️ {escape(str(e))}")
    await state.clear()
    for part in v.chunks(report):
        await msg.answer(part, reply_markup=await menu())


@admin.message(Form.score, F.text, ~F.text.startswith("/"))
async def read_score(msg: Message, state: FSMContext):
    found = re.fullmatch(r"\s*(\d{1,2})\s*[:\- ]\s*(\d{1,2})\s*", msg.text)
    if not found:
        return await msg.answer("Hisobni 3:1 ko'rinishida yozing (/cancel — bekor qilish)")
    s1, s2 = map(int, found.groups())
    data = await state.update_data(s1=s1, s2=s2)
    if s1 == s2 and data.get("mid"):
        m = await db.match(data["mid"])
        if m["tournament_id"] is not None:
            return await msg.answer(f"{s1}:{s2} durang. Penaltida kim yutdi?",
                                    reply_markup=v.kb([(m["p1"], "pen:1"), (m["p2"], "pen:2")]))
    await save_score(msg, state)


@admin.callback_query(Form.score, F.data.startswith("pen:"))
async def read_penalty(call: CallbackQuery, state: FSMContext):
    if "s1" not in await state.get_data():
        return await call.answer("Avval hisobni yozing", show_alert=True)
    await save_score(call.message, state, int(call.data.split(":")[1]))
    await call.answer()


async def save_score(msg: Message, state: FSMContext, penalty_side: int | None = None):
    d = await state.get_data()
    await state.clear()  # xato bo'lsa ham eski kiritish holati qolib ketmasin
    s1, s2 = d["s1"], d["s2"]
    if d["mode"] == "finish":
        m, is_final = await db.finish_with_score(d["mid"], s1, s2, penalty_side)
        await announce_result(m, is_final)
        await msg.answer(f"✅ Tugadi: {v.score(m)}", reply_markup=await menu())
    elif d["mode"] == "edit":  # tahrirlash haqida xabar yuborilmaydi
        await db.edit_result(d["mid"], s1, s2, penalty_side)
        await msg.answer(f"✅ Hisob o'zgartirildi: {s1}:{s2}", reply_markup=await menu())
    else:
        await db.add_manual(d["a"], d["b"], s1, s2)
        await msg.answer(f"✅ O'yin qo'shildi: {s1}:{s2}", reply_markup=await menu())


async def announce_result(m, is_final: bool):
    winner = escape(m["p1"] if m["winner_id"] == m["p1_id"] else m["p2"])
    pen = f" (penaltida {winner})" if m["penalty"] else ""
    await notify(f"🏁 <b>O'yin tugadi</b>\n{v.score(m)}{pen}")
    if is_final:
        await notify(f"🏆 <b>{winner}</b> — «{escape(m['tname'])}» chempioni! 🎉")
    else:
        await notify(f"➡️ {winner} keyingi bosqichga o'tdi")


# ================= INLINE TUGMALAR =================

@admin.callback_query(F.data == "a:close")
async def close(call: CallbackQuery):
    await show(call, "Bekor qilindi")
    await call.answer()


@admin.callback_query(F.data.startswith("a:del:"))
async def confirm_delete(call: CallbackQuery):
    p = await db.player(int(call.data.split(":")[2]))
    await show(call, f"{escape(p['name'])} o'chirilsinmi? Statistikasi saqlanib qoladi.",
               v.kb([("Ha, o'chirish", f"a:delok:{p['id']}"), ("Yo'q", "a:close")]))
    await call.answer()


@admin.callback_query(F.data.startswith("a:delok:"))
async def delete_player(call: CallbackQuery):
    await db.remove_player(int(call.data.split(":")[2]))
    await show(call, *await players_view())
    await call.answer("O'chirildi ✅")


@admin.callback_query(F.data.startswith("a:cx:"))
async def confirm_cancel(call: CallbackQuery):
    tid = int(call.data.split(":")[2])
    await show(call, f"Turnir #{tid} bekor qilinsinmi?",
               v.kb([("Ha, bekor qilish", f"a:cok:{tid}"), ("Yo'q", "a:close")]))
    await call.answer()


@admin.callback_query(F.data.startswith("a:cok:"))
async def do_cancel(call: CallbackQuery):
    name = await db.cancel_tournament(int(call.data.split(":")[2]))
    await notify(f"❌ «{escape(name)}» bekor qilindi")
    await show(call, f"«{escape(name)}» bekor qilindi")
    await call.answer()


# ---------- qur'a uchun belgilash ----------

@admin.callback_query(F.data.startswith("d:"))
async def select_players(call: CallbackQuery, state: FSMContext):
    if await state.get_state() != Form.selecting.state:
        return await call.answer("Qaytadan admin paneldan boshlang", show_alert=True)
    items = (await db.players())[:96]
    data = await state.get_data()
    selected, manual = list(data.get("selected", [])), data.get("manual", False)
    _, action, *args = call.data.split(":")

    if action == "go":
        if len(selected) < 2:
            return await call.answer("Kamida 2 ta o'yinchi belgilang", show_alert=True)
        await state.clear()  # ikki marta bosilsa ikkita turnir ochilmasin
        tid, name = await db.create_tournament(selected, shuffle=not manual)
        parts = await v.bracket(tid, name)
        parts[0] = ("✍️ <b>Yangi turnir!</b>" if manual else "🎲 <b>Qur'a tashlandi!</b>") + "\n\n" + parts[0]
        await show(call, parts[0])
        for part in parts[1:]:
            await call.message.answer(part)
        for part in parts:
            await notify(part)
        return await call.answer()

    if action == "t":
        pid = int(args[0])
        selected.remove(pid) if pid in selected else selected.append(pid)
    elif action == "all":
        selected += [p["id"] for p in items if p["id"] not in selected]
    else:
        selected = []
    await state.update_data(selected=selected)
    await show(call, selection_text(items, selected, manual), selection_kb(items, selected, manual))
    await call.answer()


# ---------- kuboklar ----------

async def cup_view(pid: int):
    p = await db.player(pid)
    return (f"🏅 <b>{escape(p['name'])}</b>\nKuboklar: {await db.cup_count(pid)}",
            v.kb([("➖ Ayirish", f"c:sub:{pid}"), ("➕ Qo'shish", f"c:add:{pid}")]))


@admin.callback_query(F.data.startswith("c:"))
async def cup_action(call: CallbackQuery):
    _, action, pid = call.data.split(":")
    if action != "p":
        await db.change_cup(int(pid), 1 if action == "add" else -1)
    await show(call, *await cup_view(int(pid)))
    await call.answer()


# ---------- o'zaro o'yinlarni tahrirlash ----------

async def pair_view(a: int, b: int):
    pa, pb = await db.player(a), await db.player(b)
    rows = []
    for g in (await db.head_to_head(a, b))[:30]:
        x, y = (g["score1"], g["score2"]) if g["p1_id"] == a else (g["score2"], g["score1"])
        rows.append([(f"{x}:{y} — {g['tname']}", f"e:g:{g['id']}:{a}:{b}")])
    rows.append([("➕ O'yin qo'shish", f"e:new:{a}:{b}")])
    return (f"🤝 <b>{escape(pa['name'])} — {escape(pb['name'])}</b>\n"
            "O'zgartirish uchun o'yinni tanlang.", v.kb(*rows))


@admin.callback_query(F.data.startswith("e:"))
async def h2h_action(call: CallbackQuery, state: FSMContext):
    _, action, *raw = call.data.split(":")
    args = [int(x) for x in raw]

    if action == "a":
        items = [p for p in await db.players(only_active=False) if p["id"] != args[0]]
        await show(call, "Ikkinchi o'yinchi:", v.grid(items[:100], f"e:b:{args[0]}"))

    elif action == "b":
        await show(call, *await pair_view(*args))

    elif action == "new":
        a, b = args
        pa, pb = await db.player(a), await db.player(b)
        await state.clear()
        await state.set_state(Form.score)
        await state.update_data(mode="add", a=a, b=b)
        await call.message.answer(
            f"Hisobni <b>{escape(pa['name'])} — {escape(pb['name'])}</b> tartibida yozing, masalan 3:1")

    elif action == "g":
        mid, a, b = args
        m = await db.match(mid)
        if not m:
            return await call.answer("O'yin topilmadi", show_alert=True)
        await show(call, v.score(m), v.kb(
            [("✏️ Hisobni o'zgartirish", f"e:edit:{mid}")],
            [("🗑 O'chirish", f"e:ask:{mid}:{a}:{b}")],
            [("⬅️ Orqaga", f"e:b:{a}:{b}")],
        ))

    elif action == "ask":
        mid, a, b = args
        m = await db.match(mid)
        if not m:
            return await call.answer("O'yin topilmadi", show_alert=True)
        note = "" if m["tournament_id"] is None else (
            "\n\nO'yin o'zaro hisob va gol statistikasidan chiqariladi. "
            "Turnir jadvali va kubok o'zgarmaydi.")
        await show(call, f"{v.score(m)}\nO'chirilsinmi? Qaytarib bo'lmaydi.{note}", v.kb(
            [("Ha, o'chirish", f"e:rm:{mid}:{a}:{b}"), ("Yo'q", f"e:g:{mid}:{a}:{b}")]))

    elif action == "edit":
        m = await db.match(args[0])
        if not m:
            return await call.answer("O'yin topilmadi", show_alert=True)
        await state.clear()
        await state.set_state(Form.score)
        await state.update_data(mode="edit", mid=m["id"])
        await call.message.answer(
            f"Hozir: {v.score(m)}\nYangi hisobni <b>{v.vs(m)}</b> tartibida yozing, masalan 3:1")

    elif action == "rm":
        mid, a, b = args
        await db.delete_result(mid)
        await show(call, *await pair_view(a, b))

    await call.answer()


# ---------- o'yinni boshqarish ----------

@admin.callback_query(F.data == "a:matches")
async def back_to_matches(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await show(call, *await matches_view())
    await call.answer()


@admin.callback_query(F.data.startswith("m:"))
async def match_action(call: CallbackQuery, state: FSMContext):
    _, action, *args = call.data.split(":")
    mid = int(args[0])
    await state.clear()

    if action == "open":
        m = await db.match(mid)

    elif action == "start":
        m = await db.start_match(mid)
        await notify(f"▶️ <b>O'yin boshlandi!</b>\n{escape(m['tname'])}, {v.stage(m['round'], m['rounds'])}: {v.vs(m)}{v.clock(m['started_at'])}")

    elif action in ("g1", "g2"):
        side = 1 if action == "g1" else 2
        m = await db.add_goal(mid, side)
        await notify(f"⚽ <b>GOL!</b> {escape(m['p1' if side == 1 else 'p2'])}\n{v.score(m)}")

    elif action == "undo":
        m = await db.undo_goal(mid)
        await notify(f"↩️ Gol bekor qilindi\n{v.score(m)}")

    elif action == "score":
        m = await db.match(mid)
        if m["status"] not in ("pending", "live"):
            return await call.answer("Bu o'yin tugagan", show_alert=True)
        await state.set_state(Form.score)
        await state.update_data(mode="finish", mid=mid)
        await call.message.answer(
            f"Yakuniy hisobni <b>{v.vs(m)}</b> tartibida yozing, masalan 3:1\n"
            "Yozishingiz bilan o'yin tugaydi. /cancel — bekor qilish")
        return await call.answer()

    elif action == "end":
        m = await db.match(mid)
        if m["status"] != "live":
            return await call.answer("O'yin jonli emas", show_alert=True)
        if m["score1"] == m["score2"]:
            await show(call, f"{v.score(m)}\n\nDurang! Penaltida kim yutdi?", v.kb(
                [(m["p1"], f"m:fin:{mid}:1"), (m["p2"], f"m:fin:{mid}:2")],
                [("⬅️ Orqaga", f"m:open:{mid}")],
            ))
        else:
            await show(call, f"{v.score(m)}\n\nO'yin tugatilsinmi?", v.kb(
                [("Ha, tugatish", f"m:fin:{mid}:0"), ("Yo'q", f"m:open:{mid}")]
            ))
        return await call.answer()

    elif action == "fin":
        m, is_final = await db.finish_match(mid, int(args[1]) or None)
        await announce_result(m, is_final)

    else:
        return await call.answer()

    await show(call, *await v.match_panel(m))
    await call.answer()
