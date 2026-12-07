"""Вопрос ассистенту из консоли: uv run python scripts/ask.py [--as ЛОГИН] "вопрос" ["вопрос" ...]
Логины демо-пользователей: alina, jasur (креаторы), dilnoza.tl, sergey.tl (тимлиды), olga.admin (админ)."""
import json, sqlite3, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import agent, tools  # noqa: E402
from app.config import DB_PATH  # noqa: E402
from app.rag import Index  # noqa: E402

args = sys.argv[1:]
actor = None
if args[:1] == ["--as"]:
    with sqlite3.connect(DB_PATH) as con:
        uid = con.execute("SELECT id FROM users WHERE login = ?", (args[1],)).fetchone()[0]
    actor, args = tools.load_actor(uid), args[2:]
idx = Index().load()
for q in args:
    print(f"\n=== [{actor.login if actor else '—'}] {q}")
    for ev in agent.run(idx, [{"role": "user", "content": q}], actor):
        t = ev["type"]
        if t == "status" and ev["stage"] in ("search", "recheck"):
            print("  [этап]", ev["text"])
        elif t == "tool":
            print("  [инструмент]", ev["name"], json.dumps(ev["args"], ensure_ascii=False), "ok" if ev["ok"] else ev["error"])
        elif t == "sources":
            print("  [источники]", [f"{s['n']}:{s['doc'][:14]}:{s['section'][-30:]}" for s in ev["items"]])
        elif t == "answer":
            print("  [исход]", ev["outcome"])
            v = ev["verdicts"] or {}
            print("  [гейты]", json.dumps({k: v.get(k) for k in ("passed", "blocking", "warnings", "scope_guard",
                                                                  "tool_permission") if k in v}, ensure_ascii=False))
            print(ev["text"])
        elif t == "done":
            print("  [stats]", ev["stats"], "перегенерация" if ev["summary"]["regenerated"] else "")
