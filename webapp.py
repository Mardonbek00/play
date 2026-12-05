"""Telegram Mini App: sahifa, ko'rish API'si va admin amallari."""
import logging
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import web

import db
import views as v
from admin import ADMIN_IDS, announce_result, notify

PAGE = Path(__file__).with_name("index.html")


async def page(_):
    return web.FileResponse(PAGE, headers={"Cache-Control": "no-cache"})


def side(m):
    if m["winner_id"] is None:
        return None
    return 1 if m["winner_id"] == m["p1_id"] else 2


async def tournament_data(t) -> dict:
    matches = []
    for m in await db.tournament_matches(t["id"]):
        goals = []
        if m["status"] == "live":
            goals = [g["name"] for g in await db.match_goals(m["id"])]
        matches.append({
            "id": m["id"], "time": v.when(m["started_at"]),
            "round": m["round"], "rounds": m["rounds"], "p1": m["p1"], "p2": m["p2"],
            "s1": m["score1"], "s2": m["score2"], "status": m["status"],
            "winner": side(m), "pen": m["penalty"], "goals": goals,
        })
    return {"id": t["id"], "name": t["name"], "status": t["status"], "matches": matches}


async def collect() -> dict:
    return {
        "tournaments": [await tournament_data(t) for t in await db.shown_tournaments()],
        "players": [dict(p) for p in await db.players(only_active=False)],
        "notify": await db.notifications_on(),
        "cups": [dict(c) for c in await db.cups()],
        "played": [{
            "id": m["id"], "manual": m["tournament_id"] is None, "time": v.when(m["started_at"]),
            "a": m["p1_id"], "b": m["p2_id"], "s1": m["score1"], "s2": m["score2"],
            "w": m["winner_id"], "pen": m["penalty"], "t": m["tname"],
        } for m in await db.played_matches()],
    }


def number(body: dict, key: str, low: int = 0, high: int = 2**31 - 1) -> int:
    value = body.get(key)
    if type(value) is not int or not low <= value <= high:
        raise db.TurnirError("Noto'g'ri qiymat")
    return value


def penalty(body: dict):
    return number(body, "pen", 1, 2) if body.get("pen") is not None else None


async def run_action(body: dict) -> str:
    """Admin amali. Botdagi bilan bir xil qoidalar va xabarlar."""
    action = body.get("action")

    if action == "add_players":
        names = [" ".join(s.split()) for s in str(body.get("names", "")).splitlines()]
        report = []
        for name in filter(None, names):
            if len(name) > 30:
                report.append(f"Juda uzun: {name[:30]}…")
                continue
            try:
                await db.add_player(name)
                report.append(f"{name} qo'shildi")
            except db.TurnirError as e:
                report.append(str(e))
        return "\n".join(report) or "Ism yozilmadi"

    if action == "remove_player":
        await db.remove_player(number(body, "id"))

    elif action == "draw":
        ids, manual = body.get("ids"), body.get("manual") is True
        if not isinstance(ids, list) or not all(type(i) is int and 0 < i < 2**31 for i in ids):
            raise db.TurnirError("Qatnashchilarni belgilang")
        tid, name = await db.create_tournament(ids, shuffle=not manual)
        parts = await v.bracket(tid, name)
        parts[0] = ("✍️ <b>Yangi turnir!</b>" if manual else "🎲 <b>Qur'a tashlandi!</b>") + "\n\n" + parts[0]
        for part in parts:
            await notify(part)

    elif action == "cancel_tournament":
        name = await db.cancel_tournament(number(body, "id"))
        await notify(f"❌ «{escape(name)}» bekor qilindi")

    elif action == "start":
        m = await db.start_match(number(body, "id"))
        await notify(f"▶️ <b>O'yin boshlandi!</b>\n{escape(m['tname'])}, {v.stage(m['round'], m['rounds'])}: "
                     f"{v.vs(m)}{v.clock(m['started_at'])}")

    elif action == "goal":
        side = number(body, "side", 1, 2)
        m = await db.add_goal(number(body, "id"), side)
        await notify(f"⚽ <b>GOL!</b> {escape(m['p1' if side == 1 else 'p2'])}\n{v.score(m)}")

    elif action == "undo":
        m = await db.undo_goal(number(body, "id"))
        await notify(f"↩️ Gol bekor qilindi\n{v.score(m)}")

    elif action == "finish":
        await announce_result(*await db.finish_match(number(body, "id"), penalty(body)))

    elif action == "finish_score":
        await announce_result(*await db.finish_with_score(
            number(body, "id"), number(body, "s1", 0, 99), number(body, "s2", 0, 99), penalty(body)))

    elif action == "edit_result":
        await db.edit_result(
            number(body, "id"), number(body, "s1", 0, 99), number(body, "s2", 0, 99), penalty(body))

    elif action == "add_result":
        a, b = number(body, "a"), number(body, "b")
        if a == b or not await db.player(a) or not await db.player(b):
            raise db.TurnirError("Ikki xil o'yinchi tanlang")
        await db.add_manual(a, b, number(body, "s1", 0, 99), number(body, "s2", 0, 99))

    elif action == "delete_result":
        await db.delete_result(number(body, "id"))

    elif action == "cup":
        pid, delta = number(body, "id"), body.get("delta")
        if delta not in (1, -1) or not await db.player(pid):
            raise db.TurnirError("Noto'g'ri qiymat")
        await db.change_cup(pid, delta)

    elif action == "notify":
        await db.set_notifications(body.get("on") is True)

    else:
        raise db.TurnirError("Noma'lum amal")
    return "Bajarildi"


def setup(app: web.Application, token: str):
    def user_of(request: web.Request):
        """Telegram imzosini tekshiradi. (user_id, imzo vaqti) yoki None."""
        try:
            init = safe_parse_webapp_init_data(token, request.headers.get("X-Init-Data", ""))
        except ValueError:
            return None
        return (init.user.id, init.auth_date) if init.user else None

    async def data(request: web.Request):
        user = user_of(request)
        if not user:
            return web.json_response({"error": "unauthorized"}, status=401)
        body = await collect()
        body["admin"] = user[0] in ADMIN_IDS
        return web.json_response(body, headers={"Cache-Control": "no-store"})

    async def admin_action(request: web.Request):
        user = user_of(request)
        if not user:
            return web.json_response({"error": "Ruxsat yo'q"}, status=401)
        if user[0] not in ADMIN_IDS:
            return web.json_response({"error": "Faqat admin uchun"}, status=403)
        # o'g'irlangan eski imzo bilan boshqarib bo'lmasligi uchun
        if datetime.now(timezone.utc) - user[1] > timedelta(hours=24):
            return web.json_response({"error": "Sessiya eskirgan, mini web'ni qayta oching"}, status=401)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
            return web.json_response({"message": await run_action(body)})
        except db.TurnirError as e:
            return web.json_response({"error": str(e)}, status=400)
        except ValueError:
            return web.json_response({"error": "Noto'g'ri so'rov"}, status=400)
        except Exception:
            logging.exception("Mini web admin xatosi")
            return web.json_response({"error": "Xatolik yuz berdi"}, status=500)

    app.router.add_get("/app", page)
    app.router.add_get("/api/data", data)
    app.router.add_post("/api/admin", admin_action)
