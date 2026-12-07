"""Демонстрационная база по образцу Monlabs: команды, креаторы, тимлиды, админ, публикации роликов
по дням и соцсетям, просмотры и дневной план.

Все имена и цифры вымышлены (seed 42) и не описывают реальных людей. Правила плана взяты из правил
для креаторов: 2 ролика в день в каждую из 3 соцсетей (6 размещений в день), не меньше 1 ролика
в каждой соцсети ежедневно, контрольные точки месяца — 20 / 40 / 60 роликов в каждой соцсети
к 10-му, 20-му числу и к концу месяца. База «заморожена» на 06.12.2026 (config.TODAY)."""
import os, random, sqlite3
from datetime import date, timedelta

random.seed(42)
DB = os.path.join(os.path.dirname(__file__), "..", "data", "company.db")
START, END = date(2026, 9, 1), date(2026, 12, 6)
PLATFORMS = ("instagram", "tiktok", "youtube")

if os.path.exists(DB):
    os.remove(DB)
con = sqlite3.connect(DB)
con.executescript("""
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE groups (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, teamlead_id INTEGER REFERENCES users(id));
CREATE TABLE users (
  id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, name TEXT NOT NULL, name_latin TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('creator','teamlead','admin','editor')),
  group_id INTEGER REFERENCES groups(id), joined_on TEXT NOT NULL, is_demo_login INTEGER NOT NULL DEFAULT 0);
-- дневной план: сколько роликов в день в КАЖДУЮ соцсеть, действует с valid_from
CREATE TABLE publication_plans (
  creator_id INTEGER NOT NULL REFERENCES users(id), valid_from TEXT NOT NULL,
  per_platform_daily INTEGER NOT NULL, note TEXT, PRIMARY KEY (creator_id, valid_from));
CREATE TABLE publications (
  id INTEGER PRIMARY KEY, creator_id INTEGER NOT NULL REFERENCES users(id),
  published_on TEXT NOT NULL, platform TEXT NOT NULL CHECK (platform IN ('instagram','tiktok','youtube')),
  views INTEGER NOT NULL);
CREATE INDEX pub_creator_day ON publications(creator_id, published_on);
""")
con.executemany("INSERT INTO meta VALUES (?,?)", [
    ("demo", "Демонстрационная база: имена и цифры вымышлены (seed 42)"),
    ("data_from", START.isoformat()), ("data_to", END.isoformat())])

GROUPS = ["Альфа", "Бета", "Гамма"]
con.executemany("INSERT INTO groups(name) VALUES (?)", [(g,) for g in GROUPS])

# (логин, имя, латиница, роль, группа, пришёл, демо-вход)
PEOPLE = [
    ("olga.admin", "Ольга Морозова", "Olga Morozova", "admin", None, "2026-01-12", 1),
    ("dilnoza.tl", "Дилноза Каримова", "Dilnoza Karimova", "teamlead", "Альфа", "2026-03-02", 1),
    ("sergey.tl", "Сергей Волков", "Sergey Volkov", "teamlead", "Бета", "2026-04-15", 1),
    ("nodira.tl", "Нодира Юсупова", "Nodira Yusupova", "teamlead", "Гамма", "2026-05-20", 0),
    ("alina", "Алина Смирнова", "Alina Smirnova", "creator", "Альфа", "2026-06-01", 1),
    ("timur", "Тимур Рахимов", "Timur Rahimov", "creator", "Альфа", "2026-07-10", 0),
    ("madina", "Мадина Алиева", "Madina Aliyeva", "creator", "Альфа", "2026-08-03", 0),
    ("kirill", "Кирилл Орлов", "Kirill Orlov", "creator", "Альфа", "2026-08-17", 0),
    ("jasur", "Жасур Тошматов", "Jasur Toshmatov", "creator", "Бета", "2026-06-20", 1),
    ("elena", "Елена Павлова", "Yelena Pavlova", "creator", "Бета", "2026-07-01", 0),
    ("aziz", "Азиз Хамидов", "Aziz Hamidov", "creator", "Бета", "2026-08-25", 0),
    ("kseniya", "Ксения Белова", "Kseniya Belova", "creator", "Бета", "2026-09-14", 0),
    ("lola", "Лола Назарова", "Lola Nazarova", "creator", "Гамма", "2026-05-25", 0),
    ("artem", "Артём Козлов", "Artyom Kozlov", "creator", "Гамма", "2026-07-21", 0),
    ("shahnoza", "Шахноза Ибрагимова", "Shahnoza Ibragimova", "creator", "Гамма", "2026-09-07", 0),
    ("denis", "Денис Фёдоров", "Denis Fyodorov", "creator", "Гамма", "2026-11-16", 0),
    ("bahtiyor.mn", "Бахтиёр Усмонов", "Baxtiyor Usmonov", "editor", None, "2026-08-11", 1),  # монтажёр
]
gid = {name: i + 1 for i, name in enumerate(GROUPS)}
for login, name, lat, role, grp, joined, demo in PEOPLE:
    con.execute("INSERT INTO users(login,name,name_latin,role,group_id,joined_on,is_demo_login) VALUES (?,?,?,?,?,?,?)",
                (login, name, lat, role, gid[grp] if role == "creator" else None, joined, demo))
uid = {r[0]: r[1] for r in con.execute("SELECT login, id FROM users")}
for login, _, _, role, grp, _, _ in PEOPLE:
    if role == "teamlead":
        con.execute("UPDATE groups SET teamlead_id=? WHERE id=?", (uid[login], gid[grp]))

# планы: по правилам 2 ролика в день в каждую соцсеть; одному креатору по согласованию снижен
plans = []
for login, _, _, role, _, joined, _ in PEOPLE:
    if role == "creator":
        plans.append((uid[login], max(joined, START.isoformat()), 2, "по правилам: 2 ролика в день в каждую соцсеть"))
plans.append((uid["kirill"], "2026-11-16", 1, "снижен по согласованию с тимлидом (сессия в вузе)"))
con.executemany("INSERT INTO publication_plans VALUES (?,?,?,?)", plans)

# дисциплина (вероятность выложить норму) и популярность креатора
profile = {"alina": (0.93, 1.6), "timur": (0.80, 1.0), "madina": (0.88, 0.8), "kirill": (0.70, 0.7),
           "jasur": (0.95, 2.2), "elena": (0.85, 1.1), "aziz": (0.75, 0.6), "kseniya": (0.90, 0.9),
           "lola": (0.82, 1.3), "artem": (0.78, 0.9), "shahnoza": (0.92, 1.2), "denis": (0.86, 0.8)}
base_views = {"instagram": 900, "tiktok": 1500, "youtube": 600}
plan_of = {}
for cid, frm, n, _ in sorted(plans, key=lambda p: p[1]):
    plan_of.setdefault(cid, []).append((date.fromisoformat(frm), n))

pubs = []
for login, (disc, pop) in profile.items():
    cid = uid[login]
    joined = date.fromisoformat(next(p[5] for p in PEOPLE if p[0] == login))
    d = max(START, joined)
    while d <= END:
        norm = [n for frm, n in plan_of[cid] if frm <= d][-1]
        for pf in PLATFORMS:
            r = random.random()
            if r < disc:
                k = norm + (1 if random.random() < 0.08 else 0)
            elif r < disc + (1 - disc) * 0.65:
                k = max(norm - 1, 0)
            else:
                k = 0
            if d == END:  # «сегодня» ещё не закончилось: выложена только часть дневной нормы
                k = random.randint(0, k)
            for _ in range(k):
                age = (END - d).days
                v = random.lognormvariate(0, 0.9) * base_views[pf] * pop * min(1.0, 0.35 + age / 20)
                if random.random() < 0.012:
                    v *= random.uniform(15, 40)  # залетевший ролик
                pubs.append((cid, d.isoformat(), pf, int(v)))
        d += timedelta(days=1)
con.executemany("INSERT INTO publications(creator_id,published_on,platform,views) VALUES (?,?,?,?)", pubs)
con.commit()
for t in ("groups", "users", "publication_plans", "publications"):
    print(t, con.execute(f"SELECT count(*) FROM {t}").fetchone()[0])
print(con.execute("""SELECT g.name, count(*), sum(p.views) FROM publications p JOIN users u ON u.id=p.creator_id
                     JOIN groups g ON g.id=u.group_id GROUP BY g.name""").fetchall())
