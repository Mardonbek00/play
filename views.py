"""Matnlar va tugmalar."""
from datetime import timedelta, timezone
from html import escape

from aiogram.types import InlineKeyboardButton, KeyboardButton, ReplyKeyboardMarkup, InlineKeyboardMarkup

import db

BRACKET = "📋 Turnir jadvali"
LIVE = "🔴 Jonli o'yin"
CUPS = "🏆 Kuboklar"
SCORERS = "⚽ To'purarlar"
H2H = "🤝 O'zaro o'yinlar"
PROFILE = "👤 O'yinchi statistikasi"
ADMIN = "⚙️ Admin panel"
USER_BUTTONS = {BRACKET, LIVE, CUPS, SCORERS, H2H, PROFILE}

A_ADD = "➕ O'yinchi qo'shish"
A_PLAYERS = "👥 O'yinchilar"
A_DRAW = "🎲 Qur'a tashlash"
A_MANUAL = "✍️ Qo'lda tuzish"
A_MATCHES = "🎮 O'yinlar"
A_H2H = "✏️ O'zaro hisob"
A_CUPS = "🏅 Kubok +/-"
A_NOTIFY_ON = "🔔 Xabarlar: yoqiq"
A_NOTIFY_OFF = "🔕 Xabarlar: o'chiq"
A_CANCEL = "❌ Turnirni bekor qilish"
A_BACK = "⬅️ Asosiy menyu"


def main_menu(is_admin: bool) -> ReplyKeyboardMarkup:
    rows = [[BRACKET, LIVE], [CUPS, SCORERS], [H2H, PROFILE]]
    if is_admin:
        rows.append([ADMIN])
    return reply(rows)


def reply(rows) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=t) for t in row] for row in rows], resize_keyboard=True
    )


def kb(*rows) -> InlineKeyboardMarkup:
    """kb([("matn", "callback"), ...], ...)"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
    ])


def grid(items, prefix: str, extra=None) -> InlineKeyboardMarkup:
    buttons = [(p["name"], f"{prefix}:{p['id']}") for p in items]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return kb(*rows, *(extra or []))


def admin_menu(notify: bool) -> ReplyKeyboardMarkup:
    return reply([
        [A_ADD, A_PLAYERS],
        [A_DRAW, A_MANUAL],
        [A_MATCHES],
        [A_H2H, A_CUPS],
        [A_NOTIFY_ON if notify else A_NOTIFY_OFF, A_CANCEL],
        [A_BACK],
    ])


TASHKENT = timezone(timedelta(hours=5))


def when(dt) -> str:
    """O'yin boshlangan vaqt (Toshkent). Vaqt yozilmagan eski o'yinlarda bo'sh."""
    return dt.astimezone(TASHKENT).strftime("%d.%m.%Y %H:%M") if dt else ""


def clock(dt) -> str:
    return f" 🕒 {when(dt)}" if dt else ""


def stage(rnd: int, rounds: int) -> str:
    left = rounds - rnd
    return {0: "Final", 1: "Yarim final", 2: "Chorak final"}.get(left, f"1/{2 ** left} final")


def vs(m) -> str:
    return f"{escape(m['p1'])} — {escape(m['p2'])}"


def score(m) -> str:
    return f"{escape(m['p1'])} <b>{m['score1']}:{m['score2']}</b> {escape(m['p2'])}"


async def bracket(tid: int, title: str) -> list[str]:
    """Setkani matn qilib qaytaradi (Telegram limiti uchun bo'laklab)."""
    lines = [f"🏟 <b>{escape(title)}</b>"]
    current = None
    for m in await db.tournament_matches(tid):
        if m["round"] != current:
            current = m["round"]
            lines.append(f"\n<b>{stage(current, m['rounds'])}</b>")
        p1 = escape(m["p1"]) if m["p1"] else "❔"
        p2 = escape(m["p2"]) if m["p2"] else "❔"
        if m["status"] == "bye":
            lines.append(f"⏭ {p1} (raqibsiz o'tdi)")
        elif m["status"] == "finished":
            winner = p1 if m["winner_id"] == m["p1_id"] else p2
            pen = f" (pen. {winner})" if m["penalty"] else ""
            lines.append(f"✅ {p1} {m['score1']}:{m['score2']} {p2}{pen}{clock(m['started_at'])}")
        elif m["status"] == "live":
            lines.append(f"🔴 {p1} {m['score1']}:{m['score2']} {p2}{clock(m['started_at'])}")
        else:
            lines.append(f"▫️ {p1} — {p2}")
    return chunks(lines)


def chunks(lines: list[str], limit: int = 3800) -> list[str]:
    parts, buf = [], ""
    for line in lines:
        if buf and len(buf) + len(line) > limit:
            parts.append(buf)
            buf = ""
        buf += line + "\n"
    return parts + [buf]


async def match_panel(m):
    """Admin uchun bitta o'yin paneli: (matn, tugmalar)."""
    mid = m["id"]
    text = f"{escape(m['tname'])} · {stage(m['round'], m['rounds'])}\n{score(m)}"
    if m["started_at"]:
        text += f"\nBoshlandi: {when(m['started_at'])}"
    goals = await db.match_goals(mid)
    if goals:
        text += "\n\nGollar: " + ", ".join(escape(g["name"]) for g in goals)
    back = [("⬅️ O'yinlar", "a:matches")]
    exact = [("🔢 Hisob yozib tugatish", f"m:score:{mid}")]
    if m["status"] == "pending":
        return text, kb([("▶️ O'yinni boshlash", f"m:start:{mid}")], exact, back)
    if m["status"] == "live":
        return "🔴 " + text, kb(
            [(f"⚽ {m['p1']}", f"m:g1:{mid}"), (f"⚽ {m['p2']}", f"m:g2:{mid}")],
            [("↩️ Oxirgi golni bekor qilish", f"m:undo:{mid}")],
            [("🏁 Joriy hisob bilan tugatish", f"m:end:{mid}")],
            exact,
            back,
        )
    return "✅ Tugadi\n" + text, kb(back)
