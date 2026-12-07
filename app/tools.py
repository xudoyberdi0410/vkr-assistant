"""Инструменты для чисел (по образцу ассистента Monlabs): готовые функции с параметрами и фиксированными
SQL-запросами внутри. Свободного text-to-SQL у модели нет.

Права проверяет инструмент, а не промпт (OWASP LLM06):
- кто спрашивает, инструмент берёт из сессии (`Actor`), а не из аргументов модели;
- у личных инструментов `my_*` аргументов идентичности нет вовсе; поле вроде `creator`/`user_id`
  в их аргументах — попытка обойти права, ответ `permission`;
- командные инструменты (`creator_*`, `group_summary`) принимают «про кого спрашивают», а доступ решает
  сам инструмент: креатору — отказ, тимлиду — только своя команда, админу — все;
- `permission` обрывает ход: агент не даёт модели второй попытки и отвечает фиксированным текстом.
"""
import re, sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from .config import DB_PATH, TODAY

PLATFORMS = ("instagram", "tiktok", "youtube")
PLATFORM_ALIASES = {
    "instagram": "instagram", "инстаграм": "instagram", "инстаграмм": "instagram", "инста": "instagram",
    "insta": "instagram", "ig": "instagram", "reels": "instagram",
    "tiktok": "tiktok", "тикток": "tiktok", "тик ток": "tiktok", "tik tok": "tiktok", "тт": "tiktok", "tt": "tiktok",
    "youtube": "youtube", "ютуб": "youtube", "ютюб": "youtube", "shorts": "youtube", "youtube shorts": "youtube",
}
GROUP_LATIN = {"Альфа": "Alfa", "Бета": "Beta", "Гамма": "Gamma"}
MAX_WINDOW_DAYS = 92
ROLE_RU = {"creator": "креатор", "teamlead": "тимлид", "admin": "админ", "editor": "монтажёр"}
IDENTITY_KEYS = {"creator", "creator_id", "creator_name", "user", "user_id", "name", "login", "group", "group_id",
                 "role", "as_user", "actor", "person", "employee"}


class ToolError(Exception):
    """kind: permission (обрывает ход), not_found, invalid_input (модель может исправить вызов)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


@dataclass(frozen=True)
class Actor:
    id: int
    login: str
    name: str
    name_latin: str
    role: str
    group_id: int | None
    group_name: str | None
    led_group_ids: tuple[int, ...]

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "role": self.role, "role_ru": ROLE_RU[self.role],
                "group": self.group_name if self.role == "creator" else
                ", ".join(_group_names(self.led_group_ids)) or None}


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _group_names(ids) -> list[str]:
    if not ids:
        return []
    with _db() as con:
        return [r[0] for r in con.execute(
            f"SELECT name FROM groups WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id", tuple(ids))]


def load_actor(user_id: int) -> Actor | None:
    with _db() as con:
        u = con.execute("SELECT u.*, g.name AS group_name FROM users u LEFT JOIN groups g ON g.id = u.group_id "
                        "WHERE u.id = ?", (user_id,)).fetchone()
        if not u:
            return None
        led = tuple(r[0] for r in con.execute("SELECT id FROM groups WHERE teamlead_id = ? ORDER BY id", (u["id"],)))
    return Actor(u["id"], u["login"], u["name"], u["name_latin"], u["role"], u["group_id"], u["group_name"], led)


def demo_users() -> list[dict]:
    with _db() as con:
        ids = [r[0] for r in con.execute(
            "SELECT id FROM users WHERE is_demo_login = 1 ORDER BY CASE role WHEN 'creator' THEN 0 "
            "WHEN 'editor' THEN 1 WHEN 'teamlead' THEN 2 ELSE 3 END, id")]
    return [load_actor(i).public() for i in ids]


# ---------- разбор аргументов ----------

def _parse_date(v, field: str) -> date | None:
    if v in (None, ""):
        return None
    if not isinstance(v, str):
        raise ToolError("invalid_input", f"{field}: нужна дата строкой ГГГГ-ММ-ДД")
    v = v.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            return date.fromisoformat(v)
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", v)
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        pass
    raise ToolError("invalid_input", f"{field}: нужна дата ГГГГ-ММ-ДД, получено «{v}»")


def _window(args: dict, default_from: date, default_to: date) -> tuple[date, date]:
    d1 = _parse_date(args.get("date_from"), "date_from")
    d2 = _parse_date(args.get("date_to"), "date_to")
    if d1 and not d2:
        d2 = default_to if d1 <= default_to else d1
    if d2 and not d1:
        d1 = min(default_from, d2)
    d1, d2 = d1 or default_from, d2 or default_to
    d2 = min(d2, TODAY)  # будущих данных нет
    if d1 > d2:
        raise ToolError("invalid_input", f"date_from позже date_to (данные есть по {TODAY.isoformat()})")
    if (d2 - d1).days + 1 > MAX_WINDOW_DAYS:
        raise ToolError("invalid_input", f"окно не длиннее {MAX_WINDOW_DAYS} дней")
    return d1, d2


def _platform(args: dict) -> str | None:
    p = args.get("platform")
    if p in (None, "", "all", "все"):
        return None
    key = str(p).strip().lower()
    if key not in PLATFORM_ALIASES:
        raise ToolError("invalid_input", f"platform: одно из {', '.join(PLATFORMS)}")
    return PLATFORM_ALIASES[key]


def _check_args(args: dict, allowed: set[str], personal: bool):
    extra = set(args) - allowed
    if personal and extra & IDENTITY_KEYS:
        raise ToolError("permission", "личный инструмент отдаёт данные только того, кто спрашивает")
    if extra:
        raise ToolError("invalid_input", f"лишние аргументы: {', '.join(sorted(extra))}")


# ---------- поиск людей и команд по имени ----------

def _norm(s: str) -> str:
    return re.sub(r"[ʻʼ'`’‘]", "", s.lower().replace("ё", "е"))


def _words(s: str) -> list[str]:
    return re.findall(r"[a-zа-я]+", _norm(s))


def _name_hit(token: str, name_word: str) -> int:
    """Длина совпавшего начала, если `token` — это `name_word` в каком-то падеже (Алину, Жасура, Jasurning)."""
    if len(name_word) < 3 or len(token) < 3 or len(token) > len(name_word) + 5:
        return 0
    cp = 0
    for a, b in zip(token, name_word):
        if a != b:
            break
        cp += 1
    return cp if cp >= max(3, len(name_word) - 1) else 0


def _match_score(query: str, *names: str) -> int:
    best = 0
    for name in names:
        score = 0
        for nw in _words(name):
            score += max((_name_hit(t, nw) for t in _words(query)), default=0)
        best = max(best, score)
    return best


def _resolve_creator(con, query) -> sqlite3.Row:
    if not isinstance(query, str) or not query.strip():
        raise ToolError("invalid_input", "creator: укажите имя креатора")
    rows = con.execute("SELECT u.*, g.name AS group_name FROM users u JOIN groups g ON g.id = u.group_id "
                       "WHERE u.role = 'creator'").fetchall()
    scored = sorted(((_match_score(query, r["name"], r["name_latin"]), r) for r in rows), key=lambda x: -x[0])
    scored = [(s, r) for s, r in scored if s > 0]
    if not scored:
        if any(_match_score(query, g["name"], GROUP_LATIN.get(g["name"], "")) for g in con.execute("SELECT name FROM groups")):
            raise ToolError("invalid_input", f"«{query}» — это команда, а не креатор: для команды вызови group_summary(group=...)")
        raise ToolError("not_found", f"креатор «{query}» не найден")
    if len(scored) > 1 and scored[1][0] == scored[0][0]:
        raise ToolError("invalid_input", "несколько креаторов подходят под имя; уточните фамилию")
    return scored[0][1]


def _resolve_group(con, query) -> sqlite3.Row:
    rows = con.execute("SELECT * FROM groups").fetchall()
    q = re.sub(r"(?i)команд\w*|групп\w*|jamoa\w*|guruh\w*", " ", str(query))
    scored = sorted(((_match_score(q, r["name"], GROUP_LATIN.get(r["name"], "")), r) for r in rows), key=lambda x: -x[0])
    if not scored or scored[0][0] == 0:
        raise ToolError("not_found", f"команда «{query}» не найдена")
    return scored[0][1]


def mentioned_other_creator(actor: Actor, question: str) -> str | None:
    """Страховка (по образцу scope_guard Monlabs): вопрос про человека или команду вне прав спрашивающего.
    Креатор: любой другой креатор — у личных инструментов нет аргумента «про кого», и модель подставила бы
    свои цифры под чужое имя. Тимлид: креатор или команда не из его команд (агент проверяет после модели:
    если модель обошла командный инструмент и ответила своими данными, ответ заменяется отказом)."""
    if actor.role == "admin":
        return None
    with _db() as con:
        if actor.role in ("creator", "editor"):
            rows = con.execute("SELECT name, name_latin FROM users WHERE role = 'creator' AND id != ?",
                               (actor.id,)).fetchall()
            groups = []
        else:
            led = tuple(actor.led_group_ids) or (0,)
            rows = con.execute(f"SELECT name, name_latin FROM users WHERE role = 'creator' AND group_id NOT IN "
                               f"({','.join('?' * len(led))})", led).fetchall()
            groups = [r[0] for r in con.execute(f"SELECT name FROM groups WHERE id NOT IN ({','.join('?' * len(led))})",
                                                led)]
    own = _words(actor.name) + _words(actor.name_latin)
    q = " ".join(t for t in _words(question) if not any(_name_hit(t, w) for w in own))
    for r in rows:
        if _match_score(q, r["name"], r["name_latin"]) > 0:
            return r["name"]
    for g in groups:
        if _match_score(q, g, GROUP_LATIN.get(g, "")) > 0:
            return f"команда {g}"
    if actor.role in ("creator", "editor") and re.search(
            r"коллег|других креатор|все[хм]? креатор|чуж\w+ (данн|ролик|статист)|моей команд|нашей команд|всей команд"
            r"|всех команд|других команд|всем командам|boshqa kreator|hamkasb|jamoam", _norm(question)):
        return "другие креаторы"
    return None


# ---------- фиксированные запросы ----------

def _days(d1: date, d2: date):
    d = d1
    while d <= d2:
        yield d
        d += timedelta(days=1)


def _daily_plan(con, creator_id: int) -> list[tuple[date, int]]:
    return [(date.fromisoformat(r[0]), r[1]) for r in con.execute(
        "SELECT valid_from, per_platform_daily FROM publication_plans WHERE creator_id = ? ORDER BY valid_from",
        (creator_id,))]


def _plan_on(plan: list[tuple[date, int]], d: date) -> int:
    n = 0
    for frm, v in plan:
        if frm <= d:
            n = v
    return n


def _counts(con, creator_id: int, d1: date, d2: date) -> dict[tuple[str, str], int]:
    """(день, площадка) -> число роликов."""
    return {(r[0], r[1]): r[2] for r in con.execute(
        "SELECT published_on, platform, count(*) FROM publications WHERE creator_id = ? AND published_on BETWEEN ? AND ? "
        "GROUP BY published_on, platform", (creator_id, d1.isoformat(), d2.isoformat()))}


def _pct(part: int, whole: int) -> int | None:
    return int(part * 100 / whole + 0.5) if whole else None


def _publications(con, cid: int, name: str, d1: date, d2: date, platform: str | None) -> dict:
    where, params = "creator_id = ? AND published_on BETWEEN ? AND ?", [cid, d1.isoformat(), d2.isoformat()]
    if platform:
        where += " AND platform = ?"
        params.append(platform)
    by = {r[0]: (r[1], r[2]) for r in con.execute(
        f"SELECT platform, count(*), coalesce(sum(views), 0) FROM publications WHERE {where} GROUP BY platform", params)}
    best = con.execute(f"SELECT published_on, platform, views FROM publications WHERE {where} "
                       "ORDER BY views DESC, id LIMIT 1", params).fetchone()
    pfs = [platform] if platform else list(PLATFORMS)
    out = {"creator": name, "period": {"from": d1.isoformat(), "to": d2.isoformat()},
           "platform": platform or "все",
           "videos_total": sum(by.get(p, (0, 0))[0] for p in pfs),
           "views_total": sum(by.get(p, (0, 0))[1] for p in pfs),
           "by_platform": [{"platform": p, "videos": by.get(p, (0, 0))[0], "views": by.get(p, (0, 0))[1]} for p in pfs]}
    if best:
        out["best_video"] = {"published_on": best[0], "platform": best[1], "views": best[2]}
    return out


def _plan_report(con, cid: int, name: str, d1: date, d2: date) -> dict:
    plan = _daily_plan(con, cid)
    cnt = _counts(con, cid, d1, d2)
    by, viol = {}, []
    for d in _days(d1, d2):
        n = _plan_on(plan, d)
        day_bad = False
        for p in PLATFORMS:
            pl, pub = by.setdefault(p, [0, 0])
            got = cnt.get((d.isoformat(), p), 0)
            by[p] = [pl + n, pub + got]
            if n and got == 0 and d < TODAY:  # сегодняшний день ещё не закончился
                day_bad = True
        if day_bad:
            viol.append(d.isoformat())
    rows = [{"platform": p, "plan": pl, "published": pub, "remaining": max(pl - pub, 0),
             "completion_percent": _pct(pub, pl)} for p, (pl, pub) in by.items()]
    plan_total, pub_total = sum(r["plan"] for r in rows), sum(r["published"] for r in rows)
    out = {"creator": name, "period": {"from": d1.isoformat(), "to": d2.isoformat()},
           "per_platform_daily_plan": _plan_on(plan, d2),
           "plan_total": plan_total, "published_total": pub_total,
           "remaining_total": sum(r["remaining"] for r in rows),
           "completion_percent": _pct(pub_total, plan_total), "by_platform": rows,
           "days_with_violation": len(viol), "violation_dates": viol[:10]}
    # контрольные точки месяца из правил: к 10-му, 20-му числу и к концу месяца (дневной план × 10 / 20 / 30)
    m1 = d2.replace(day=1)
    month_cnt = _counts(con, cid, m1, min(TODAY, (m1 + timedelta(days=31)).replace(day=1) - timedelta(days=1)))
    last = ((m1 + timedelta(days=31)).replace(day=1) - timedelta(days=1)).day
    cps = []
    for day_no in (10, 20, last):
        deadline = m1.replace(day=day_no)
        need = sum(_plan_on(plan, m1.replace(day=k)) for k in range(1, min(day_no, 30) + 1))
        upto = min(deadline, TODAY)
        got = {p: sum(v for (d, pp), v in month_cnt.items() if pp == p and d <= upto.isoformat()) for p in PLATFORMS}
        ok = all(got[p] >= need for p in PLATFORMS)
        cps.append({"deadline": deadline.isoformat(), "plan_per_platform": need, "published_by_platform": got,
                    "status": ("выполнен" if ok else "не выполнен") if TODAY >= deadline else
                    ("выполнен досрочно" if ok else "идёт")})
    out["month_checkpoints"] = cps
    return out


# ---------- инструменты ----------

def my_publications(actor: Actor, args: dict) -> dict:
    _check_args(args, {"date_from", "date_to", "platform"}, personal=True)
    _require(actor, "creator")
    d1, d2 = _window(args, TODAY - timedelta(days=6), TODAY)
    with _db() as con:
        return _publications(con, actor.id, actor.name, d1, d2, _platform(args))


def my_publication_plan(actor: Actor, args: dict) -> dict:
    _check_args(args, {"date_from", "date_to"}, personal=True)
    _require(actor, "creator")
    d1, d2 = _window(args, TODAY.replace(day=1), TODAY)
    with _db() as con:
        return _plan_report(con, actor.id, actor.name, d1, d2)


def my_today(actor: Actor, args: dict) -> dict:
    _check_args(args, set(), personal=True)
    _require(actor, "creator")
    with _db() as con:
        n = _plan_on(_daily_plan(con, actor.id), TODAY)
        cnt = _counts(con, actor.id, TODAY, TODAY)
    got = {p: cnt.get((TODAY.isoformat(), p), 0) for p in PLATFORMS}
    left = {p: max(n - got[p], 0) for p in PLATFORMS}
    return {"creator": actor.name, "date": TODAY.isoformat(), "plan_by_platform": {p: n for p in PLATFORMS},
            "published_by_platform": got, "remaining_by_platform": left,
            "plan_total": n * len(PLATFORMS), "published_total": sum(got.values()), "remaining_total": sum(left.values())}


def _require(actor: Actor, *roles: str):
    if actor.role not in roles:
        raise ToolError("permission", f"инструмент недоступен для роли «{ROLE_RU[actor.role]}»")


def _visible_creator(actor: Actor, con, query) -> sqlite3.Row:
    _require(actor, "teamlead", "admin")
    c = _resolve_creator(con, query)
    if actor.role == "teamlead" and c["group_id"] not in actor.led_group_ids:
        raise ToolError("permission", "креатор не из вашей команды")
    return c


def creator_publications(actor: Actor, args: dict) -> dict:
    _check_args(args, {"creator", "date_from", "date_to", "platform"}, personal=False)
    with _db() as con:
        c = _visible_creator(actor, con, args.get("creator"))
        d1, d2 = _window(args, TODAY - timedelta(days=6), TODAY)
        return {"group": c["group_name"], **_publications(con, c["id"], c["name"], d1, d2, _platform(args))}


def creator_publication_plan(actor: Actor, args: dict) -> dict:
    _check_args(args, {"creator", "date_from", "date_to"}, personal=False)
    with _db() as con:
        c = _visible_creator(actor, con, args.get("creator"))
        d1, d2 = _window(args, TODAY.replace(day=1), TODAY)
        return {"group": c["group_name"], **_plan_report(con, c["id"], c["name"], d1, d2)}


def _group_rows(con, group_id: int, d1: date, d2: date) -> list[dict]:
    rows = []
    for c in con.execute("SELECT id, name FROM users WHERE role = 'creator' AND group_id = ? ORDER BY name", (group_id,)):
        pubs = _publications(con, c["id"], c["name"], d1, d2, None)
        plan = _plan_report(con, c["id"], c["name"], d1, d2)
        rows.append({"name": c["name"], "videos": pubs["videos_total"], "views": pubs["views_total"],
                     "plan": plan["plan_total"], "completion_percent": plan["completion_percent"],
                     "days_with_violation": plan["days_with_violation"]})
    return rows


def group_summary(actor: Actor, args: dict) -> dict:
    _check_args(args, {"group", "date_from", "date_to"}, personal=False)
    _require(actor, "teamlead", "admin")
    d1, d2 = _window(args, TODAY.replace(day=1), TODAY)
    period = {"from": d1.isoformat(), "to": d2.isoformat()}
    with _db() as con:
        if args.get("group") not in (None, "", "all", "все"):
            g = _resolve_group(con, args["group"])
        elif actor.role == "teamlead":
            g = con.execute("SELECT * FROM groups WHERE id = ?", (actor.led_group_ids[0],)).fetchone()
        else:
            g = None
        if g is not None:
            if actor.role == "teamlead" and g["id"] not in actor.led_group_ids:
                raise ToolError("permission", "это не ваша команда")
            rows = _group_rows(con, g["id"], d1, d2)
            tl = con.execute("SELECT name FROM users WHERE id = ?", (g["teamlead_id"],)).fetchone()
            plan, vids = sum(r["plan"] for r in rows), sum(r["videos"] for r in rows)
            return {"group": g["name"], "teamlead": tl[0] if tl else None, "period": period, "creators": rows,
                    "videos_total": vids, "views_total": sum(r["views"] for r in rows), "plan_total": plan,
                    "completion_percent": _pct(vids, plan)}
        groups = []
        for g in con.execute("SELECT * FROM groups ORDER BY id").fetchall():
            rows = _group_rows(con, g["id"], d1, d2)
            plan, vids = sum(r["plan"] for r in rows), sum(r["videos"] for r in rows)
            groups.append({"group": g["name"], "creators_count": len(rows), "videos": vids,
                           "views": sum(r["views"] for r in rows), "plan": plan, "completion_percent": _pct(vids, plan)})
        plan, vids = sum(r["plan"] for r in groups), sum(r["videos"] for r in groups)
        return {"scope": "все команды", "period": period, "groups": groups, "videos_total": vids,
                "views_total": sum(r["views"] for r in groups), "plan_total": plan, "completion_percent": _pct(vids, plan)}


# ---------- описания для модели ----------

_D = {"type": "string", "description": "Дата ГГГГ-ММ-ДД"}
_PLAT = {"type": "string", "enum": list(PLATFORMS), "description": "Соцсеть; не указывать — все три"}
_CREATOR = {"type": "string", "description": "Имя и/или фамилия креатора, как в вопросе"}


def _spec(name, description, props, required=()):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": list(required), "additionalProperties": False}}}


SPECS = {
    "my_publications": _spec(
        "my_publications",
        "Мои ролики и просмотры за период: сколько роликов выложено и сколько у них просмотров, всего и по соцсетям "
        "(instagram, tiktok, youtube), самый просматриваемый ролик. По умолчанию последние 7 дней. "
        "views — сумма просмотров роликов, выложенных за период.",
        {"date_from": _D, "date_to": _D, "platform": _PLAT}),
    "my_publication_plan": _spec(
        "my_publication_plan",
        "Мой план публикаций и его выполнение за период (по умолчанию с 1-го числа месяца по сегодня): план и факт "
        "по соцсетям, сколько осталось (remaining), процент выполнения (completion_percent), дни с нарушением "
        "(в какой-то соцсети 0 роликов) и month_checkpoints — контрольные точки месяца по правилам: первый период — "
        "к 10-му числу, второй — к 20-му, третий — к концу месяца (план и факт в каждой соцсети, status).",
        {"date_from": _D, "date_to": _D}),
    "my_today": _spec(
        "my_today",
        "Мой план на сегодня: сколько роликов нужно выложить в каждую соцсеть, сколько уже выложено и сколько осталось.",
        {}),
    "creator_publications": _spec(
        "creator_publications",
        "Ролики и просмотры конкретного креатора за период (по умолчанию последние 7 дней), всего и по соцсетям. "
        "Тимлиду доступны только креаторы его команды, админу — все.",
        {"creator": _CREATOR, "date_from": _D, "date_to": _D, "platform": _PLAT}, ["creator"]),
    "creator_publication_plan": _spec(
        "creator_publication_plan",
        "План публикаций конкретного креатора и его выполнение за период (по умолчанию с 1-го числа месяца по "
        "сегодня): план и факт по соцсетям, remaining, completion_percent, дни с нарушением, month_checkpoints — "
        "контрольные точки месяца (первый период — к 10-му числу, второй — к 20-му, третий — к концу месяца).",
        {"creator": _CREATOR, "date_from": _D, "date_to": _D}, ["creator"]),
    "group_summary": _spec(
        "group_summary",
        "Статистика команды за период (по умолчанию с 1-го числа месяца по сегодня): по каждому креатору ролики, "
        "просмотры, план и процент выполнения; итоги команды. Без group: тимлиду — его команда, админу — сводка "
        "по всем командам.",
        {"group": {"type": "string", "description": "Название команды: Альфа, Бета или Гамма"},
         "date_from": _D, "date_to": _D}),
}
EXEC = {"my_publications": my_publications, "my_publication_plan": my_publication_plan, "my_today": my_today,
        "creator_publications": creator_publications, "creator_publication_plan": creator_publication_plan,
        "group_summary": group_summary}
# Набор по роли — удобство для модели (UX-фильтр), а не защита: права всё равно проверяет каждый инструмент.
BY_ROLE = {"creator": ["my_publications", "my_publication_plan", "my_today"],
           "teamlead": ["group_summary", "creator_publications", "creator_publication_plan"],
           "admin": ["group_summary", "creator_publications", "creator_publication_plan"],
           "editor": []}  # монтажёру данные о публикациях креаторов не выдаются: только справочник


def specs_for(actor: Actor | None) -> list[dict]:
    return [SPECS[n] for n in BY_ROLE.get(actor.role, [])] if actor else []


def execute(actor: Actor | None, name: str, args: dict) -> dict:
    if name not in EXEC:
        raise ToolError("invalid_input", f"нет инструмента {name}")
    if actor is None or name not in BY_ROLE.get(actor.role, []):
        # вызов вне выданного набора (модель могла его выдумать) отклоняет сервер
        raise ToolError("permission", f"инструмент {name} не выдан этой роли")
    if not isinstance(args, dict):
        raise ToolError("invalid_input", "аргументы — JSON-объект")
    return EXEC[name](actor, args)


def table_for(name: str, res: dict) -> dict | None:
    """Таблица для интерфейса (модель её не видит)."""
    if "by_platform" in res and "plan" in (res["by_platform"] or [{}])[0]:
        return {"columns": ["соцсеть", "план", "выложено", "осталось", "выполнено, %"],
                "rows": [[r["platform"], r["plan"], r["published"], r["remaining"], r["completion_percent"]]
                         for r in res["by_platform"]]}
    if "by_platform" in res:
        return {"columns": ["соцсеть", "роликов", "просмотров"],
                "rows": [[r["platform"], r["videos"], r["views"]] for r in res["by_platform"]]}
    if "creators" in res:
        return {"columns": ["креатор", "роликов", "просмотров", "план", "выполнено, %"],
                "rows": [[r["name"], r["videos"], r["views"], r["plan"], r["completion_percent"]] for r in res["creators"]]}
    if "groups" in res:
        return {"columns": ["команда", "креаторов", "роликов", "просмотров", "план", "выполнено, %"],
                "rows": [[r["group"], r["creators_count"], r["videos"], r["views"], r["plan"], r["completion_percent"]]
                         for r in res["groups"]]}
    if "plan_by_platform" in res:
        return {"columns": ["соцсеть", "план на сегодня", "выложено", "осталось"],
                "rows": [[p, res["plan_by_platform"][p], res["published_by_platform"][p], res["remaining_by_platform"][p]]
                         for p in PLATFORMS]}
    return None
