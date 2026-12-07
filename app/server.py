import json
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import agent, journal, tools
from .config import EMB_NAME, GATES_MODE, LLM_URL, MODEL_NAME, TODAY
from .rag import Index

app = FastAPI(title="Yordamchi")
index = Index().load()
STATIC = Path(__file__).parent / "static"


class Login(BaseModel):
    user_id: int


class Chat(BaseModel):
    session_id: str
    messages: list[dict]


class Feedback(BaseModel):
    session_id: str
    dialog_id: int
    rating: int


class Handoff(BaseModel):
    session_id: str
    dialog_id: int


def _actor(sid: str) -> tools.Actor:
    """Кто спрашивает — только из сессии (аналог токена спрашивающего), не из тела запроса."""
    uid = journal.session_user(sid)
    actor = tools.load_actor(uid) if uid else None
    if not actor:
        raise HTTPException(401, "Сессия не найдена: войдите заново")
    return actor


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/api/info")
def info():
    try:
        ok = httpx.get(f"{LLM_URL}/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        ok = False
    return {"model": MODEL_NAME, "embeddings": EMB_NAME, "llm_ok": ok, "gates_mode": GATES_MODE,
            "today": TODAY.isoformat(), "chunks": len(index.chunks), "docs": index.docs()}


@app.get("/api/demo-users")
def demo_users():
    return tools.demo_users()


@app.post("/api/login")
def login(req: Login):
    """Демо-вход «войти как» вместо пароля: открывает сессию на выбранного пользователя."""
    if req.user_id not in {u["id"] for u in tools.demo_users()}:
        raise HTTPException(403, "Вход только под демо-пользователями")
    actor = tools.load_actor(req.user_id)
    return {"session_id": journal.open_session(actor.id, actor.role), "user": actor.public()}


@app.post("/api/chat")
def chat(req: Chat):
    actor = _actor(req.session_id)
    history = [m for m in req.messages if m.get("role") in ("user", "assistant") and m.get("content")][-8:]
    if not history or history[-1]["role"] != "user":
        raise HTTPException(400, "Нет вопроса")
    question = history[-1]["content"]

    def gen():
        summary = None
        try:
            for ev in agent.run(index, history, actor):
                if ev["type"] == "done":
                    summary = ev.pop("summary")
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as e:  # ошибку показываем в интерфейсе, а не обрываем поток молча
            summary = {"outcome": "error", "answer": f"Ошибка: {e}"}
            yield f"data: {json.dumps({'type': 'error', 'text': str(e)}, ensure_ascii=False)}\n\n"
        did = journal.log_turn(session_id=req.session_id, channel="web", actor=actor, question=question,
                               summary=summary or {"outcome": "error"})
        yield f"data: {json.dumps({'type': 'logged', 'dialog_id': did})}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/feedback")
def feedback(req: Feedback):
    if req.rating not in (1, -1):
        raise HTTPException(400, "rating: 1 или -1")
    if not journal.rate(req.session_id, req.dialog_id, req.rating):
        raise HTTPException(403, "Оценивать можно только свои ответы")
    return {"ok": True}


@app.post("/api/handoff")
def handoff(req: Handoff):
    actor = _actor(req.session_id)
    if not journal.handoff(req.session_id, req.dialog_id):
        raise HTTPException(403, "Передать можно только свой вопрос")
    to = {"creator": "тимлиду команды", "teamlead": "администратору", "admin": "ответственному сотруднику",
          "editor": "администратору"}[actor.role]
    return {"ok": True, "status": "передано", "to": to}
