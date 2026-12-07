"""Справочная подсистема: разбиение документов на фрагменты, индексы (BGE-M3 + BM25),
гибридный поиск со слиянием рангов (Reciprocal Rank Fusion)."""
import json, math, re, subprocess
from collections import Counter
from pathlib import Path

import httpx
import numpy as np
import snowballstemmer

from .config import CAND_K, CHUNK_CHARS, DOCS_DIR, EMB_URL, INDEX_DIR, RRF_K, SEARCH_MODE, TOP_K

_ru = snowballstemmer.stemmer("russian")
_en = snowballstemmer.stemmer("english")
WORD = re.compile(r"[0-9a-zа-яёўқғҳʻʼ'`]+", re.I)


def tokenize(text: str) -> list[str]:
    out = []
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[ʻʼ`’‘]", "'", text)  # варианты апострофа узбекской латиницы (oʻ, o', o`) → один
    for w in WORD.findall(text):
        w = w.strip("'")
        if len(w) < 2 and not w.isdigit():
            continue
        if re.search(r"[а-я]", w):
            w = _ru.stemWord(w)
        elif re.fullmatch(r"[a-z]+", w):
            # узбекская латиница: грубый «стемминг» отрезанием окончания
            w = _en.stemWord(w) if len(w) <= 4 else w[:max(5, len(w) - 3)]
        out.append(w)
    return out


# ---------- чтение и разбиение документов ----------

def read_document(path: Path) -> str:
    suf = path.suffix.lower()
    if suf in (".md", ".txt"):
        return path.read_text(encoding="utf-8", errors="ignore")
    if suf == ".pdf":
        from pypdf import PdfReader
        return "\n\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)
    if suf == ".docx":
        return subprocess.run(["pandoc", str(path), "-t", "markdown", "--wrap=none"],
                              capture_output=True, text=True, check=True).stdout
    raise ValueError(f"неподдерживаемый формат: {suf}")


def _split_long(text: str, limit: int) -> list[str]:
    paras, parts, cur = [p for p in text.split("\n") if p.strip()], [], ""
    for p in paras:
        if cur and len(cur) + len(p) > limit:
            parts.append(cur)
            cur = ""
        cur = (cur + "\n" + p) if cur else p
    if cur:
        parts.append(cur)
    return parts


COMMENT_LINE = re.compile(r"^\s*<!--.*-->\s*$")
WHOLE_SECTIONS = "<!-- chunking: whole-sections -->"


def chunk_document(path: Path) -> list[dict]:
    """Фрагмент = раздел (##) внутреннего документа или статья (####) кодекса.
    К каждому фрагменту приписываем путь заголовков — так поиск понимает контекст.
    Строка-комментарий `<!-- ... -->` — граница фрагмента, в текст не попадает (корпус Monlabs:
    так соседние разделы с одинаковым заголовком не склеиваются). Если в файле есть метка
    `<!-- chunking: whole-sections -->`, длинный раздел не дробится: раздел = один фрагмент."""
    text = read_document(path)
    whole = WHOLE_SECTIONS in text
    title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), path.stem)
    chunks, heads, buf = [], {}, []

    def flush():
        body = "\n".join(buf).strip()
        buf.clear()
        if not body or body.startswith(">") and len(body) < 400 and not whole:
            return
        section = " / ".join(heads[k] for k in sorted(heads) if k > 1)
        for i, part in enumerate([body] if whole else _split_long(body, CHUNK_CHARS)):
            chunks.append({"doc": path.name, "title": title,
                           "section": section + (f" (часть {i + 1})" if i else ""), "text": part})

    for line in text.splitlines():
        if COMMENT_LINE.match(line):
            flush()
            continue
        m = re.match(r"^(#{1,4}) (.+)$", line)
        if m:
            flush()
            lvl = len(m.group(1))
            heads = {k: v for k, v in heads.items() if k < lvl}
            heads[lvl] = m.group(2).strip()
        else:
            buf.append(line)
    flush()
    return chunks


# ---------- эмбеддинги ----------

def embed(texts: list[str], batch: int = 16) -> np.ndarray:
    vecs = []
    with httpx.Client(timeout=300) as c:
        for i in range(0, len(texts), batch):
            r = c.post(f"{EMB_URL}/v1/embeddings", json={"input": texts[i:i + batch]})
            r.raise_for_status()
            vecs += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
    v = np.asarray(vecs, dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def chunk_view(c: dict) -> str:
    """Текст, который индексируется и показывается модели."""
    head = c["title"] + (f". {c['section']}" if c["section"] else "")
    return f"{head}\n{c['text']}"


# ---------- BM25 ----------

class BM25:
    def __init__(self, docs: list[list[str]], k1=1.5, b=0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = np.array([len(d) for d in docs], dtype=np.float32)
        self.avg = float(self.len.mean()) if len(docs) else 1.0
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, q: list[str]) -> np.ndarray:
        s = np.zeros(len(self.tf), dtype=np.float32)
        for t in set(q):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, tf in enumerate(self.tf):
                f = tf.get(t)
                if f:
                    s[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


# ---------- индекс ----------

class Index:
    def __init__(self):
        self.chunks: list[dict] = []
        self.vecs = np.zeros((0, 1024), dtype=np.float32)
        self.bm25 = BM25([])

    def load(self):
        f = INDEX_DIR / "chunks.json"
        if f.exists():
            self.chunks = json.loads(f.read_text(encoding="utf-8"))
            self.vecs = np.load(INDEX_DIR / "vecs.npy")
        self._rebuild_bm25()
        return self

    def save(self):
        INDEX_DIR.mkdir(parents=True, exist_ok=True)
        (INDEX_DIR / "chunks.json").write_text(json.dumps(self.chunks, ensure_ascii=False), encoding="utf-8")
        np.save(INDEX_DIR / "vecs.npy", self.vecs)

    def _rebuild_bm25(self):
        self.bm25 = BM25([tokenize(chunk_view(c)) for c in self.chunks])

    def add_file(self, path: Path) -> int:
        self.remove_doc(path.name)
        new = chunk_document(path)
        if not new:
            return 0
        v = embed([chunk_view(c) for c in new])
        self.chunks += new
        self.vecs = np.vstack([self.vecs, v]) if len(self.vecs) else v
        self._rebuild_bm25()
        return len(new)

    def remove_doc(self, name: str):
        keep = [i for i, c in enumerate(self.chunks) if c["doc"] != name]
        if len(keep) != len(self.chunks):
            self.chunks = [self.chunks[i] for i in keep]
            self.vecs = self.vecs[keep]
            self._rebuild_bm25()

    def docs(self) -> list[dict]:
        cnt = Counter(c["doc"] for c in self.chunks)
        titles = {c["doc"]: c["title"] for c in self.chunks}
        return [{"doc": d, "title": titles[d], "chunks": n} for d, n in cnt.items()]

    # --- поиск ---
    def dense(self, query: str, k=CAND_K) -> list[int]:
        q = embed([query])[0]
        return list(np.argsort(-(self.vecs @ q))[:k])

    def lexical(self, query: str, k=CAND_K) -> list[int]:
        s = self.bm25.scores(tokenize(query))
        idx = np.argsort(-s)[:k]
        return [int(i) for i in idx if s[i] > 0]

    def search(self, query: str, k=TOP_K, mode=SEARCH_MODE) -> list[dict]:
        if not self.chunks:
            return []
        if mode == "dense":
            ranked = self.dense(query)
        elif mode == "bm25":
            ranked = self.lexical(query)
        else:
            fused = Counter()
            for lst in (self.dense(query), self.lexical(query)):
                for r, i in enumerate(lst):
                    fused[int(i)] += 1.0 / (RRF_K + r + 1)
            ranked = [i for i, _ in fused.most_common()]
        return [dict(self.chunks[i], id=int(i)) for i in ranked[:k]]
