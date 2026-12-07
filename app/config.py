import os
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "data" / "docs"
INDEX_DIR = ROOT / "data" / "index"
DB_PATH = ROOT / "data" / "company.db"        # демо-база Monlabs (scripts/make_db.py), только чтение
JOURNAL_PATH = ROOT / "data" / "journal.db"   # сессии и журнал диалогов
# Модель — заменяемый компонент: любой сервер с OpenAI-совместимым /v1/chat/completions и function calling.
LLM_URL = os.environ.get("LLM_URL", "http://127.0.0.1:8081")
EMB_URL = os.environ.get("EMB_URL", "http://127.0.0.1:8082")
MODEL_NAME = os.environ.get("MODEL_NAME", "Qwen3-8B (Q4_K_M, llama.cpp + Vulkan)")
EMB_NAME = "BGE-M3 (Q8_0)"
TOP_K = 4            # сколько фрагментов отдаём модели (по оценке Hit@3 = Hit@6, см. eval/)
SEARCH_MODE = "dense"  # dense | bm25 | hybrid; выбран по eval/report.md (векторный лучше гибрида)
CAND_K = 40          # кандидатов из каждого поиска до слияния
RRF_K = 60           # константа Reciprocal Rank Fusion
CHUNK_CHARS = 1100   # целевой размер фрагмента
# Демо-база заморожена на этой дате: «сегодня» для инструментов и для модели.
TODAY = date.fromisoformat(os.environ.get("DEMO_TODAY", "2026-12-06"))
# Режим гейтов: soft — как в Monlabs после 08.10.2026 (часть проверок только помечает ответ), strict — всё блокирует.
GATES_MODE = os.environ.get("GATES_MODE", "soft")
