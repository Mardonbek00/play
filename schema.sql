create table if not exists users (
    tg_id      bigint primary key,
    full_name  text not null default '',
    blocked    boolean not null default false,
    created_at timestamptz not null default now()
);

create table if not exists players (
    id         serial primary key,
    name       text not null,
    active     boolean not null default true,
    created_at timestamptz not null default now()
);
create unique index if not exists players_name_uq on players (lower(name));

create table if not exists tournaments (
    id          serial primary key,
    name        text not null,
    status      text not null default 'active' check (status in ('active', 'finished', 'cancelled')),
    champion_id int references players(id),
    created_at  timestamptz not null default now(),
    finished_at timestamptz
);
-- bir vaqtda faqat bitta faol turnir
create unique index if not exists one_active_tournament on tournaments (status) where status = 'active';

create table if not exists matches (
    id            serial primary key,
    tournament_id int not null references tournaments(id) on delete cascade,
    round         int not null,          -- 1 = birinchi bosqich
    slot          int not null,          -- bosqich ichidagi o'rni (0 dan)
    p1_id         int references players(id),
    p2_id         int references players(id),
    score1        int not null default 0,
    score2        int not null default 0,
    status        text not null default 'pending' check (status in ('pending', 'live', 'finished', 'bye')),
    winner_id     int references players(id),
    penalty       boolean not null default false,
    unique (tournament_id, round, slot)
);

create table if not exists goals (
    id         serial primary key,
    match_id   int not null references matches(id) on delete cascade,
    player_id  int not null references players(id),
    created_at timestamptz not null default now()
);

-- Supabase'ning public API'si orqali jadvallarga kirishni yopadi.
-- Bot to'g'ridan-to'g'ri Postgres'ga ulanadi, unga ta'sir qilmaydi.
alter table users       enable row level security;
alter table players     enable row level security;
alter table tournaments enable row level security;
alter table matches     enable row level security;
alter table goals       enable row level security;

-- ---------- yangilanishlar (mavjud ma'lumotlar saqlanadi) ----------
-- admin qo'lda qo'shgan/ayirgan kuboklar
alter table players add column if not exists cup_bonus int not null default 0;
-- tournament_id bo'sh = admin qo'lda kiritgan o'zaro o'yin
alter table matches alter column tournament_id drop not null;
-- statistikadan o'chirilgan turnir o'yini (setkada ko'rinib turadi)
alter table matches add column if not exists deleted boolean not null default false;
alter table matches add column if not exists started_at timestamptz;
create table if not exists settings (key text primary key, value text not null);
alter table settings enable row level security;
