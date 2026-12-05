import random
from pathlib import Path

import asyncpg

pool: asyncpg.Pool = None


class TurnirError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


async def connect(dsn: str):
    global pool
    # statement_cache_size=0 -> Supabase pooler bilan muammosiz ishlaydi
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=5, statement_cache_size=0)
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    async with pool.acquire() as c:
        await c.execute(schema)


# ---------- foydalanuvchilar ----------

async def add_user(tg_id: int, full_name: str):
    await pool.execute(
        """insert into users (tg_id, full_name) values ($1, $2)
           on conflict (tg_id) do update set full_name = $2, blocked = false""",
        tg_id, full_name,
    )


async def block_user(tg_id: int):
    await pool.execute("update users set blocked = true where tg_id = $1", tg_id)


async def user_ids() -> list[int]:
    return [r["tg_id"] for r in await pool.fetch("select tg_id from users where not blocked")]


# ---------- o'yinchilar ----------

async def add_player(name: str):
    # o'chirilgan o'yinchi qayta qo'shilsa, eski statistikasi bilan tiklanadi
    row = await pool.fetchrow(
        """insert into players (name) values ($1)
           on conflict (lower(name)) do update set active = true where not players.active
           returning id""",
        name,
    )
    if row is None:
        raise TurnirError(f"{name} allaqachon ro'yxatda bor")


async def players(only_active: bool = True):
    where = "where active" if only_active else ""
    return await pool.fetch(f"select id, name, active from players {where} order by lower(name)")


async def player(pid: int):
    return await pool.fetchrow("select id, name from players where id = $1", pid)


async def remove_player(pid: int):
    busy = await pool.fetchval(
        """select 1 from matches m join tournaments t on t.id = m.tournament_id
           where t.status = 'active' and $1 in (m.p1_id, m.p2_id) limit 1""",
        pid,
    )
    if busy:
        raise TurnirError("Bu o'yinchi faol turnirda qatnashyapti")
    await pool.execute("update players set active = false where id = $1", pid)


# ---------- turnir ----------

async def active_tournaments():
    return await pool.fetch("select * from tournaments where status = 'active' order by id")


async def shown_tournaments():
    """Jadvalda ko'rsatiladiganlar: barcha faollari, bo'lmasa oxirgisi."""
    active = await active_tournaments()
    if active:
        return active
    last = await last_tournament()
    return [last] if last else []


async def last_tournament():
    return await pool.fetchrow(
        "select * from tournaments where status <> 'cancelled' order by id desc limit 1"
    )


async def create_tournament(selected: list[int], shuffle: bool = True):
    """Play-off setkasini yaratadi. (id, nom) qaytaradi.

    shuffle=True  - qur'a tashlanadi.
    shuffle=False - tanlangan tartib saqlanadi: 1-2, 3-4, ... juftlik bo'ladi,
                    ortib qolganlar (oxirgilari) raqibsiz o'tadi.
    """
    selected = list(dict.fromkeys(selected))
    async with pool.acquire() as c, c.transaction():
        found = {r["id"] for r in await c.fetch(
            "select id from players where active and id = any($1::int[])", selected)}
        ids = [i for i in selected if i in found]
        if len(ids) < 2:
            raise TurnirError("Kamida 2 ta o'yinchi belgilang")
        tid = await c.fetchval("insert into tournaments (name) values ('') returning id")
        name = f"Turnir #{tid}"
        await c.execute("update tournaments set name = $1 where id = $2", name, tid)

        rng = random.SystemRandom()
        if shuffle:
            rng.shuffle(ids)

        size = 2
        while size < len(ids):
            size *= 2
        first = size // 2            # birinchi bosqichdagi juftliklar soni
        byes = size - len(ids)       # raqibsiz o'tadiganlar soni (har doim < first)
        if shuffle:
            bye_slots = set(rng.sample(range(first), byes))
        else:
            bye_slots = set(range(first - byes, first))

        queue = iter(ids)
        for slot in range(first):
            p1 = next(queue)
            p2 = None if slot in bye_slots else next(queue)
            await c.execute(
                """insert into matches (tournament_id, round, slot, p1_id, p2_id, status, winner_id)
                   values ($1, 1, $2, $3, $4, $5, $6)""",
                tid, slot, p1, p2,
                "bye" if p2 is None else "pending",
                p1 if p2 is None else None,
            )

        rnd, count = 2, first // 2
        while count:
            for slot in range(count):
                await c.execute(
                    "insert into matches (tournament_id, round, slot) values ($1, $2, $3)",
                    tid, rnd, slot,
                )
            rnd, count = rnd + 1, count // 2

        for slot in bye_slots:
            await _advance(c, tid, 1, slot, await c.fetchval(
                "select winner_id from matches where tournament_id=$1 and round=1 and slot=$2",
                tid, slot,
            ))
        return tid, name


async def _advance(c, tid: int, rnd: int, slot: int, winner: int) -> bool:
    """G'olibni keyingi bosqichga o'tkazadi. True = bu final edi."""
    column = "p1_id" if slot % 2 == 0 else "p2_id"
    result = await c.execute(
        f"update matches set {column} = $1 where tournament_id = $2 and round = $3 and slot = $4",
        winner, tid, rnd + 1, slot // 2,
    )
    return result == "UPDATE 0"


async def cancel_tournament(tid: int):
    """Faol turnirni bekor qiladi, nomini qaytaradi."""
    name = await pool.fetchval(
        "update tournaments set status = 'cancelled' where id = $1 and status = 'active' returning name", tid)
    if name is None:
        raise TurnirError("Faol turnir topilmadi")
    return name


MATCH_SQL = """
select m.*, a.name as p1, b.name as p2, t.name as tname, t.status as tstatus,
       (select max(round) from matches x where x.tournament_id = m.tournament_id) as rounds
from matches m
left join tournaments t on t.id = m.tournament_id
left join players a on a.id = m.p1_id
left join players b on b.id = m.p2_id
"""


async def match(mid: int, conn=None):
    return await (conn or pool).fetchrow(MATCH_SQL + " where m.id = $1", mid)


async def tournament_matches(tid: int):
    return await pool.fetch(MATCH_SQL + " where m.tournament_id = $1 order by m.round, m.slot", tid)


async def open_matches():
    """Admin boshqarishi mumkin bo'lgan o'yinlar."""
    return await pool.fetch(
        MATCH_SQL + """ where t.status = 'active' and m.status in ('pending', 'live')
                        and m.p1_id is not null and m.p2_id is not null
                        order by m.status, t.id, m.round, m.slot"""
    )


async def match_goals(mid: int):
    return await pool.fetch(
        """select p.name from goals g join players p on p.id = g.player_id
           where g.match_id = $1 order by g.id""",
        mid,
    )


# ---------- o'yinni boshqarish ----------

async def _lock(c, mid: int, status: str):
    """O'yin qatorini qulflaydi, shunda tugma ikki marta bosilsa ham hisob buzilmaydi."""
    m = await c.fetchrow(
        """select m.* from matches m join tournaments t on t.id = m.tournament_id
           where m.id = $1 and t.status = 'active' for update of m""",
        mid,
    )
    if m is None or m["status"] != status or m["p1_id"] is None or m["p2_id"] is None:
        raise TurnirError("Bu amalni hozir bajarib bo'lmaydi, o'yin holati o'zgargan")
    return m


async def start_match(mid: int):
    async with pool.acquire() as c, c.transaction():
        await _lock(c, mid, "pending")
        await c.execute("update matches set status = 'live', started_at = now() where id = $1", mid)
        return await match(mid, c)


async def add_goal(mid: int, side: int):
    async with pool.acquire() as c, c.transaction():
        m = await _lock(c, mid, "live")
        pid = m["p1_id"] if side == 1 else m["p2_id"]
        column = "score1" if side == 1 else "score2"
        await c.execute("insert into goals (match_id, player_id) values ($1, $2)", mid, pid)
        await c.execute(f"update matches set {column} = {column} + 1 where id = $1", mid)
        return await match(mid, c)


async def undo_goal(mid: int):
    async with pool.acquire() as c, c.transaction():
        m = await _lock(c, mid, "live")
        goal = await c.fetchrow(
            "select id, player_id from goals where match_id = $1 order by id desc limit 1", mid
        )
        if goal is None:
            raise TurnirError("Bekor qilinadigan gol yo'q")
        column = "score1" if goal["player_id"] == m["p1_id"] else "score2"
        await c.execute("delete from goals where id = $1", goal["id"])
        await c.execute(f"update matches set {column} = {column} - 1 where id = $1", mid)
        return await match(mid, c)


async def finish_match(mid: int, penalty_side: int | None = None):
    """Jonli o'yinni joriy hisob bilan tugatadi. (o'yin, final_edimi) qaytaradi."""
    async with pool.acquire() as c, c.transaction():
        m = await _lock(c, mid, "live")
        return await _finish(c, m, penalty_side)


async def finish_with_score(mid: int, s1: int, s2: int, penalty_side: int | None = None):
    """Boshlanmagan yoki jonli o'yinni admin kiritgan hisob bilan tugatadi."""
    async with pool.acquire() as c, c.transaction():
        status = await c.fetchval("select status from matches where id = $1 for update", mid)
        if status not in ("pending", "live"):
            raise TurnirError("Bu o'yin allaqachon tugagan")
        m = await _lock(c, mid, status)
        await c.execute("update matches set started_at = coalesce(started_at, now()) where id = $1", mid)
        await _set_score(c, m, s1, s2)
        m = await c.fetchrow("select * from matches where id = $1", mid)
        return await _finish(c, m, penalty_side)


def _winner(m, s1: int, s2: int, penalty_side: int | None):
    """G'olib id'si (durang va penaltisiz bo'lsa None)."""
    if s1 != s2:
        return m["p1_id"] if s1 > s2 else m["p2_id"]
    return {1: m["p1_id"], 2: m["p2_id"]}.get(penalty_side)


async def _finish(c, m, penalty_side):
    mid = m["id"]
    winner = _winner(m, m["score1"], m["score2"], penalty_side)
    if winner is None:
        raise TurnirError("Durang: penalti g'olibini tanlang")
    await c.execute(
        "update matches set status = 'finished', winner_id = $1, penalty = $2 where id = $3",
        winner, m["score1"] == m["score2"], mid,
    )
    is_final = await _advance(c, m["tournament_id"], m["round"], m["slot"], winner)
    if is_final:
        await c.execute(
            """update tournaments set status = 'finished', champion_id = $1, finished_at = now()
               where id = $2""",
            winner, m["tournament_id"],
        )
    return await match(mid, c), is_final


async def _set_score(c, m, s1: int, s2: int):
    """Hisobni o'zgartiradi va to'purarlar to'g'ri qolishi uchun gollarni moslaydi."""
    for pid, target in ((m["p1_id"], s1), (m["p2_id"], s2)):
        have = await c.fetchval(
            "select count(*) from goals where match_id = $1 and player_id = $2", m["id"], pid)
        if target > have:
            await c.executemany(
                "insert into goals (match_id, player_id) values ($1, $2)",
                [(m["id"], pid)] * (target - have))
        elif target < have:
            await c.execute(
                """delete from goals where id in (select id from goals
                   where match_id = $1 and player_id = $2 order by id desc limit $3)""",
                m["id"], pid, have - target)
    await c.execute("update matches set score1 = $1, score2 = $2 where id = $3", s1, s2, m["id"])


# ---------- natijalarni tahrirlash ----------

async def edit_result(mid: int, s1: int, s2: int, penalty_side: int | None = None):
    async with pool.acquire() as c, c.transaction():
        m = await c.fetchrow("select * from matches where id = $1 for update", mid)
        if m is None or m["status"] != "finished":
            raise TurnirError("O'yin topilmadi")
        winner = _winner(m, s1, s2, penalty_side)
        tid = m["tournament_id"]
        if tid is not None:
            if winner is None:
                raise TurnirError("Turnir o'yinida penalti g'olibini tanlang")
            if winner != m["winner_id"]:
                nxt = await c.fetchrow(
                    """select id, status from matches
                       where tournament_id = $1 and round = $2 and slot = $3 for update""",
                    tid, m["round"] + 1, m["slot"] // 2)
                if nxt is None:      # final -> chempion ham o'zgaradi
                    await c.execute("update tournaments set champion_id = $1 where id = $2", winner, tid)
                elif nxt["status"] != "pending":
                    raise TurnirError(
                        "G'olibni o'zgartirib bo'lmaydi: keyingi bosqich o'yini boshlangan")
                else:
                    await _advance(c, tid, m["round"], m["slot"], winner)
        await _set_score(c, m, s1, s2)
        await c.execute(
            "update matches set winner_id = $1, penalty = $2 where id = $3",
            winner, s1 == s2 and winner is not None, mid)


async def add_manual(a: int, b: int, s1: int, s2: int):
    async with pool.acquire() as c, c.transaction():
        m = await c.fetchrow(
            """insert into matches (tournament_id, round, slot, p1_id, p2_id, status, started_at)
               values (null, 0, 0, $1, $2, 'finished', now()) returning *""",
            a, b)
        await _set_score(c, m, s1, s2)
        await c.execute("update matches set winner_id = $1 where id = $2",
                        _winner(m, s1, s2, None), m["id"])


async def delete_result(mid: int):
    """O'zaro o'yinni o'chiradi. Qo'lda qo'shilgani butunlay o'chadi; turnir o'yini
    setka buzilmasligi uchun faqat statistikadan chiqariladi."""
    async with pool.acquire() as c, c.transaction():
        m = await c.fetchrow("select tournament_id, status from matches where id = $1 for update", mid)
        if m is None or m["status"] != "finished":
            raise TurnirError("O'yin topilmadi")
        if m["tournament_id"] is None:
            await c.execute("delete from matches where id = $1", mid)
        else:
            await c.execute("update matches set deleted = true where id = $1", mid)


# ---------- kuboklar va sozlamalar ----------

CUP_COUNT = """(select count(*) from tournaments t
                where t.champion_id = p.id and t.status = 'finished') + p.cup_bonus"""


async def cup_count(pid: int) -> int:
    return await pool.fetchval(f"select {CUP_COUNT} from players p where p.id = $1", pid)


async def change_cup(pid: int, delta: int):
    async with pool.acquire() as c, c.transaction():
        await c.execute("select 1 from players where id = $1 for update", pid)
        count = await c.fetchval(f"select {CUP_COUNT} from players p where p.id = $1", pid)
        if count + delta < 0:
            raise TurnirError("Kubok soni 0 dan kam bo'lmaydi")
        await c.execute("update players set cup_bonus = cup_bonus + $1 where id = $2", delta, pid)


async def notifications_on() -> bool:
    return await pool.fetchval("select value from settings where key = 'notify'") == "on"


async def set_notifications(on: bool):
    await pool.execute(
        """insert into settings (key, value) values ('notify', $1)
           on conflict (key) do update set value = $1""",
        "on" if on else "off")


# ---------- statistika ----------
# Bekor qilingan turnirlar va raqibsiz o'tishlar (bye) hisobga kirmaydi.

PLAYED = """
select m.* from matches m left join tournaments t on t.id = m.tournament_id
where m.status = 'finished' and not m.deleted and (m.tournament_id is null or t.status <> 'cancelled')
"""


async def cups():
    return await pool.fetch(
        f"""select name, n from (select p.name, {CUP_COUNT} as n from players p) x
            where n > 0 order by n desc, name"""
    )


async def scorers():
    return await pool.fetch(
        f"""with m as ({PLAYED})
            select p.name, count(*) as n from goals g
            join m on m.id = g.match_id join players p on p.id = g.player_id
            group by p.id order by n desc, p.name limit 30"""
    )


async def player_stats(pid: int):
    return await pool.fetchrow(
        f"""with m as (
                select * from ({PLAYED}) x where $1 in (p1_id, p2_id)
            )
            select count(*) as games,
                   count(*) filter (where winner_id = $1) as wins,
                   count(*) filter (where winner_id <> $1) as losses,
                   coalesce(sum(case when p1_id = $1 then score1 else score2 end), 0) as gf,
                   coalesce(sum(case when p1_id = $1 then score2 else score1 end), 0) as ga,
                   count(*) filter (where winner_id is null) as draws,
                   (select {CUP_COUNT} from players p where p.id = $1) as cups
            from m""",
        pid,
    )


async def head_to_head(a: int, b: int):
    return await pool.fetch(
        f"""with m as ({PLAYED})
            select m.id, m.tournament_id, m.p1_id, m.score1, m.score2, m.winner_id, m.penalty, m.started_at,
                   coalesce(t.name, 'Qo''shimcha o''yin') as tname
            from m left join tournaments t on t.id = m.tournament_id
            where (m.p1_id = $1 and m.p2_id = $2) or (m.p1_id = $2 and m.p2_id = $1)
            order by m.id desc""",
        a, b,
    )


async def played_matches():
    """Statistikaga kiradigan barcha o'yinlar (mini web uchun)."""
    return await pool.fetch(
        f"""with m as ({PLAYED})
            select m.id, m.p1_id, m.p2_id, m.score1, m.score2, m.winner_id, m.penalty, m.started_at,
                   m.tournament_id,
                   coalesce(t.name, 'Qo''shimcha o''yin') as tname
            from m left join tournaments t on t.id = m.tournament_id
            order by m.id desc"""
    )
