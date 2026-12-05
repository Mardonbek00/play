"""Telegram Mini App: faqat ko'rish uchun sahifa va JSON API."""
from pathlib import Path

from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import web

import db

PAGE = Path(__file__).with_name("index.html")


async def page(_):
    return web.FileResponse(PAGE, headers={"Cache-Control": "no-cache"})


def side(m):
    if m["winner_id"] is None:
        return None
    return 1 if m["winner_id"] == m["p1_id"] else 2


async def collect() -> dict:
    t = await db.active_tournament() or await db.last_tournament()
    tournament = None
    if t:
        matches = []
        for m in await db.tournament_matches(t["id"]):
            goals = []
            if m["status"] == "live":
                goals = [g["name"] for g in await db.match_goals(m["id"])]
            matches.append({
                "round": m["round"], "rounds": m["rounds"], "p1": m["p1"], "p2": m["p2"],
                "s1": m["score1"], "s2": m["score2"], "status": m["status"],
                "winner": side(m), "pen": m["penalty"], "goals": goals,
            })
        tournament = {"name": t["name"], "status": t["status"], "matches": matches}
    return {
        "tournament": tournament,
        "players": [dict(p) for p in await db.players(only_active=False)],
        "cups": [dict(c) for c in await db.cups()],
        "played": [{
            "a": m["p1_id"], "b": m["p2_id"], "s1": m["score1"], "s2": m["score2"],
            "w": m["winner_id"], "pen": m["penalty"], "t": m["tname"],
        } for m in await db.played_matches()],
    }


def setup(app: web.Application, token: str):
    async def data(request: web.Request):
        # faqat Telegram ichidan ochilganda ma'lumot beriladi (imzo tekshiriladi)
        try:
            safe_parse_webapp_init_data(token, request.headers.get("X-Init-Data", ""))
        except ValueError:
            return web.json_response({"error": "unauthorized"}, status=401)
        return web.json_response(await collect(), headers={"Cache-Control": "no-store"})

    app.router.add_get("/app", page)
    app.router.add_get("/api/data", data)
