"""Сессии и журнал диалогов (SQLite, data/journal.db). По образцу Monlabs (#1185, #1100, #1194, #1195):
кто спросил и в какой роли, вопрос, ответ, исход, вызванные инструменты, вердикты гейтов, перепроверка
перед «нет ответа» (recheck: kept | overturned | skipped), время;
оценка 👍/👎 и передача вопроса человеку со статусом."""
import json, secrets, sqlite3
from datetime import datetime

from .config import JOURNAL_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, role TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dialogs (
  id INTEGER PRIMARY KEY, session_id TEXT, channel TEXT NOT NULL, user_id INTEGER, user_name TEXT, role TEXT,
  question TEXT NOT NULL, answer TEXT, outcome TEXT NOT NULL, tools_called TEXT, gate_verdicts TEXT,
  sources TEXT, regenerated INTEGER NOT NULL DEFAULT 0, recheck TEXT, seconds REAL, created_at TEXT NOT NULL,
  rating INTEGER, rated_at TEXT, handoff_status TEXT, handoff_at TEXT);
"""


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(JOURNAL_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if "recheck" not in {r[1] for r in con.execute("PRAGMA table_info(dialogs)")}:  # журнал старой версии
        con.execute("ALTER TABLE dialogs ADD COLUMN recheck TEXT")
    return con


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def open_session(user_id: int, role: str) -> str:
    sid = secrets.token_urlsafe(18)
    with _con() as con:
        con.execute("INSERT INTO sessions VALUES (?,?,?,?)", (sid, user_id, role, _now()))
    return sid


def session_user(sid: str) -> int | None:
    if not sid:
        return None
    with _con() as con:
        r = con.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    return r[0] if r else None


def log_turn(*, session_id, channel, actor, question, summary) -> int:
    with _con() as con:
        cur = con.execute(
            "INSERT INTO dialogs(session_id, channel, user_id, user_name, role, question, answer, outcome, tools_called,"
            " gate_verdicts, sources, regenerated, recheck, seconds, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (session_id, channel, actor.id if actor else None, actor.name if actor else None,
             actor.role if actor else None, question, summary.get("answer"), summary.get("outcome", "error"),
             json.dumps(summary.get("tools_called", []), ensure_ascii=False),
             json.dumps(summary.get("verdicts"), ensure_ascii=False),
             json.dumps(summary.get("sources", []), ensure_ascii=False),
             int(summary.get("regenerated", 0)), summary.get("recheck"), summary.get("seconds"), _now()))
        return cur.lastrowid


def _own(con, sid: str, dialog_id: int) -> bool:
    r = con.execute("SELECT 1 FROM dialogs WHERE id = ? AND session_id = ?", (dialog_id, sid)).fetchone()
    return r is not None


def rate(sid: str, dialog_id: int, rating: int) -> bool:
    """Оценивать можно только свои ответы; новая оценка заменяет прежнюю."""
    with _con() as con:
        if not _own(con, sid, dialog_id):
            return False
        con.execute("UPDATE dialogs SET rating = ?, rated_at = ? WHERE id = ?", (rating, _now(), dialog_id))
    return True


def handoff(sid: str, dialog_id: int) -> bool:
    """«Передать человеку»: в журнале статус 'передано'. Кому уходит — решает код (тимлид креатора / админ)."""
    with _con() as con:
        if not _own(con, sid, dialog_id):
            return False
        con.execute("UPDATE dialogs SET handoff_status = 'передано', handoff_at = ? WHERE id = ?", (_now(), dialog_id))
    return True
