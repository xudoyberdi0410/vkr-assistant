"""Построение индекса по всем документам data/docs."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import DOCS_DIR
from app.rag import Index

idx = Index()
t = time.time()
# рекурсивно: корпус Monlabs лежит в data/docs/monlabs/{creators,editors}/ (документ в индексе — по имени файла)
files = sorted((p for p in DOCS_DIR.rglob("*") if p.is_file()), key=lambda p: str(p.relative_to(DOCS_DIR)))
names = [p.name for p in files if p.suffix.lower() in (".md", ".txt", ".pdf", ".docx")]
assert len(names) == len(set(names)), "имена файлов в data/docs должны быть уникальны"
for p in files:
    if p.suffix.lower() in (".md", ".txt", ".pdf", ".docx"):
        n = idx.add_file(p)
        print(f"{p.name}: {n} фрагментов", flush=True)
idx.save()
print(f"итого {len(idx.chunks)} фрагментов за {time.time() - t:.0f} с")
