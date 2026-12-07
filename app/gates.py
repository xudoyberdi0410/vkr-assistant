"""Гейты ответа (по образцу ассистента Monlabs, `gates/citations.py`, `gates/numbers.py`).

Проверяет код, а не промпт. Нечёткого сравнения нет нигде: только точное сравнение нормализованных строк
и токенов. Подмена «15» → «51» внутри длинной цитаты у difflib даёт похожесть 0,95 и прошла бы любой порог.

Формат ответа модели (задан в системной инструкции): цитата в «ёлочках» и сразу номер фрагмента —
`«дословный текст» [2]`. Отсюда три проверки:
  (а) quotes  — каждая цитата с [n] дословно (после нормализации) есть во фрагменте n;
  (б) numbers — каждое число ответа пришло из результата инструмента, из фрагмента, на который ответ
                ссылается, или из самого вопроса; проценты — только из процентных полей инструмента;
  (в) refs    — каждая ссылка [n] ведёт на фрагмент, который поиск реально выдал в этом ходе;
  (г) links   — URL и @ник в ответе допустимы, только если дословно есть во фрагменте, который этот ответ
                валидно процитировал (как gates/links.py Monlabs; блокирует в обоих режимах — это защита от
                утечки и фишинга, а не от неточности).

Режимы (config.GATES_MODE):
  strict — любая проблема блокирует ответ;
  soft   — как в Monlabs после 08.10.2026, где строгие гейты резали верные ответы (дословная цифра правила
           в разделе с пометкой db, даты периода, «в каждой из 3 соцсетей»). Блокируют только:
             • URL или @ник не из процитированного фрагмента (links) и выдуманная ссылка [n] (refs) —
               как гейт ссылок Monlabs, он отказывает в обоих режимах;
             • непроверенное число, если ответ про данные (вызван инструмент данных) или ни одного источника
               не было вовсе. Числа о людях обязаны прийти из инструмента, тут мягкости нет.
           Помечают (ответ уходит, замечание видно в интерфейсе и в журнале):
             • цитата, не найденная дословно; • справочный ответ без цитат;
             • непроверенное число в справочном ответе (модель пересказала текст своими словами).
"""
import html, re
from dataclasses import dataclass, field
from datetime import date

# ---------- нормализация текста для цитат ----------

_QUOTES = str.maketrans({**dict.fromkeys("«»„“”\"", '"'), **dict.fromkeys("‘’ʼʻ`", "'")})
_DASHES = re.compile(r"[‐-―−]")
_MD = re.compile(r"[*_#>|]")


def normalize_text(s: str) -> str:
    s = html.unescape(s).translate(_QUOTES).replace("ё", "е").replace("Ё", "Е")
    s = _DASHES.sub("-", s)
    s = _MD.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.casefold()


def _strip_edges(q: str) -> str:
    return q.strip(" \t\n.,;:!?…-")


# ---------- извлечение цитат и ссылок ----------

REF_RE = re.compile(r"\[(\d{1,3}(?:\s*[,;]\s*\d{1,3})*)\]")
QUOTE_RE = re.compile(r"[«“„\"]([^«»“”„\"\n]{3,600}?)[»”\"]\s*((?:\[\d{1,3}(?:\s*[,;]\s*\d{1,3})*\]\s*)+)")


def _ref_numbers(s: str) -> list[int]:
    return [int(x) for m in REF_RE.finditer(s) for x in re.findall(r"\d+", m.group(1))]


def extract_quotes(answer: str) -> list[tuple[str, list[int]]]:
    return [(m.group(1), _ref_numbers(m.group(2))) for m in QUOTE_RE.finditer(answer)]


def quote_in_text(quote: str, text: str) -> bool:
    """Дословное вхождение. Многоточие внутри цитаты делит её на части; каждая часть — дословно и по порядку."""
    body = normalize_text(text)
    parts = [normalize_text(_strip_edges(p)) for p in re.split(r"\.\.\.|…", quote)]
    parts = [p for p in parts if p]
    if not parts or sum(len(p) for p in parts) < 3:
        return False
    pos = 0
    for p in parts:
        i = body.find(p, pos)
        if i < 0:
            return False
        pos = i + len(p)
    return True


# ---------- числа ----------

_SEP = " \u00a0\u2009\u202f"  # разделители разрядов: пробел, NBSP, тонкий, узкий NBSP
_NUMBER_RE = re.compile(rf"\d{{1,3}}(?:[{_SEP}]\d{{3}})+(?:[.,]\d+)?%?|\d+(?:[.,]\d+)?\s?%?")
_MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря")
_MONTHS_UZ = ("yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr",
              "dekabr")
_MONTH_WORD = "|".join(_MONTHS_RU + _MONTHS_UZ)
_DATE_NUM_RE = re.compile(r"(?<![\d.,])(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?(?![\d]|[.,]\d)")
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_WORD_RE = re.compile(rf"(?<![\d.,])(\d{{1,2}})(?:-?(?:го|e|chi))?[-\s ]({_MONTH_WORD})\w*(?:[\s ](\d{{4}}))?",
                           re.I)
_RANGE_START_RE = re.compile(rf"(?<![\d.,])(\d{{1,2}})(?=\s*(?:[-–—]|по|до)\s*\d{{1,2}}[-\s ](?:{_MONTH_WORD}))", re.I)
_LIST_MARK_RE = re.compile(r"(?m)^\s*\d{1,2}[.)]\s+")
_PERCENT_MARKERS = ("percent", "pct", "процент", "доля")


def normalize_number(raw: str) -> str:
    s = raw.strip().replace(" ", "") if raw.strip().endswith("%") else raw.strip()
    pct = s.endswith("%")
    s = s.rstrip("%").strip()
    for ch in _SEP:
        s = s.replace(ch, "")
    s = s.replace(",", ".")
    if "." in s:
        s = s.rstrip("0").rstrip(".") or "0"
    return s + ("%" if pct else "")


def extract_numbers(text: str) -> list[str]:
    return [normalize_number(m.group(0)) for m in _NUMBER_RE.finditer(text)]


def _month_no(word: str) -> int:
    w = word.lower()
    for i, (ru, uz) in enumerate(zip(_MONTHS_RU, _MONTHS_UZ)):
        if w.startswith(ru) or w.startswith(uz):
            return i + 1
    return 0


@dataclass
class _Span:
    start: int
    end: int
    tokens: set  # подходящие токены даты: д.м и (если год написан) д.м.гггг


def _date_spans(text: str) -> list[_Span]:
    out = []
    for m in _DATE_ISO_RE.finditer(text):
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        out.append(_Span(m.start(), m.end(), {f"{d}.{mo}.{y}"}))
    for m in _DATE_NUM_RE.finditer(text):
        d, mo = int(m[1]), int(m[2])
        if not (1 <= d <= 31 and 1 <= mo <= 12):
            continue
        y = m[3] and (int(m[3]) + 2000 if len(m[3]) == 2 else int(m[3]))
        out.append(_Span(m.start(), m.end(), {f"{d}.{mo}.{y}"} if y else {f"{d}.{mo}"}))
    for m in _DATE_WORD_RE.finditer(text):
        d, mo = int(m[1]), _month_no(m[2])
        if 1 <= d <= 31 and mo:
            out.append(_Span(m.start(), m.end(), {f"{d}.{mo}.{m[3]}"} if m[3] else {f"{d}.{mo}"}))
    for m in _RANGE_START_RE.finditer(text):
        mw = re.search(rf"({_MONTH_WORD})", text[m.end():m.end() + 40], re.I)
        d, mo = int(m[1]), _month_no(mw[1]) if mw else 0
        if 1 <= d <= 31 and mo:
            out.append(_Span(m.start(1), m.end(1), {f"{d}.{mo}"}))
    return out


def date_tokens(text: str) -> set[str]:
    toks = set()
    for sp in _date_spans(text):
        for t in sp.tokens:
            toks.add(t)
            toks.add(".".join(t.split(".")[:2]))
    return toks


def _mask_dates(text: str, allowed: set[str]) -> str:
    chars = list(text)
    for sp in _date_spans(text):
        if sp.tokens & allowed:
            chars[sp.start:sp.end] = " " * (sp.end - sp.start)
    return "".join(chars)


@dataclass
class Allowed:
    numbers: set = field(default_factory=set)
    percents: set = field(default_factory=set)
    dates: set = field(default_factory=set)

    def add_tool_result(self, payload):
        def walk(node, pct):
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, pct or any(m in str(k).lower() for m in _PERCENT_MARKERS))
            elif isinstance(node, (list, tuple)):
                for v in node:
                    walk(v, pct)
            elif isinstance(node, bool) or node is None:
                return  # bool — подкласс int: флаг не должен разрешать число 1
            elif isinstance(node, (int, float)):
                tok = normalize_number(repr(node) if isinstance(node, float) else str(node))
                self.numbers.add(tok)
                if pct:
                    self.percents.add(tok)
            elif isinstance(node, str):
                m = _DATE_ISO_RE.fullmatch(node.strip())
                if m:
                    y, mo, d = int(m[1]), int(m[2]), int(m[3])
                    self.dates |= {f"{d}.{mo}.{y}", f"{d}.{mo}"}
                    self.numbers.add(str(y))  # «в 2026 году» — год периода из данных
        walk(payload, False)

    def add_text(self, text: str):
        """Числа и даты дословно из текста (процитированный фрагмент, вопрос)."""
        ds = date_tokens(text)
        self.dates |= ds
        for t in extract_numbers(_mask_dates(text, ds)):
            self.numbers.add(t)
            if t.endswith("%"):
                self.percents.add(t[:-1])

    def add_date(self, d: date):
        self.dates |= {f"{d.day}.{d.month}.{d.year}", f"{d.day}.{d.month}"}
        self.numbers.add(str(d.year))


def unverified_numbers(answer: str, allowed: Allowed) -> list[str]:
    text = REF_RE.sub(" ", answer)
    text = _LIST_MARK_RE.sub(" ", text)
    text = _mask_dates(text, allowed.dates)
    bad, seen = [], set()
    for tok in extract_numbers(text):
        if tok in seen:
            continue
        seen.add(tok)
        if tok.endswith("%"):
            if tok[:-1] in allowed.percents:
                continue
        elif tok in allowed.numbers:
            continue
        bad.append(tok)
    return bad


# ---------- ссылки и @-упоминания (по образцу gates/links.py Monlabs) ----------

_LINK_RES = (re.compile(r"(?:https?://|tg://)[^\s<>«»\"]+", re.I), re.compile(r"\bwww\.[^\s<>«»\"]+", re.I),
             re.compile(r"\bt\.me/[^\s<>«»\"]+", re.I))
_MENTION_RE = re.compile(r"(?<![\w@.])@[A-Za-z][A-Za-z0-9_]{4,31}\b")
_TRAIL = ".,;:!?)]}»”’\"'"


def find_links(text: str) -> list[str]:
    """URL (http/https/tg, www., t.me/) и @-упоминания в порядке появления, без концевой пунктуации и без дублей."""
    spans = []
    for rx in _LINK_RES:
        spans += [(m.start(), m.group(0).rstrip(_TRAIL)) for m in rx.finditer(text)]
    taken = [(st, st + len(t)) for st, t in spans]
    for m in _MENTION_RE.finditer(text):
        if not any(a <= m.start() < b for a, b in taken):  # @ внутри URL — часть ссылки
            spans.append((m.start(), m.group(0)))
    out = []
    for _, t in sorted(spans):
        if t and t not in out:
            out.append(t)
    return out


def _strip_links(text: str, links: list[str]) -> str:
    for t in sorted(links, key=len, reverse=True):
        text = text.replace(t, " ")
    return text


# ---------- сборка вердикта ----------

def check(answer: str, *, fragments: dict[int, list[str]], tool_results: list[dict], question: str,
          today: date, data_tools_used: bool, searched: bool, mode: str = "soft") -> dict:
    """fragments: номер фрагмента -> тексты, которые видела модель (и оригинал) — всё, что выдал поиск в ходе.
    Возвращает вердикт: passed, blocking (что блокирует), warnings (что только помечено) и детали по гейтам."""
    refs = _ref_numbers(answer)
    bad_refs = sorted({n for n in refs if n not in fragments})

    quotes = extract_quotes(answer)
    bad_quotes, quoted_frags = [], set()
    for q, ns in quotes:
        ok = [n for n in ns if n in fragments and any(quote_in_text(q, t) for t in fragments[n])]
        quoted_frags |= set(ok)
        if not ok:
            bad_quotes.append(q if len(q) <= 80 else q[:77] + "…")

    # ссылка или @ник допустимы, только если дословно есть во фрагменте, который ответ валидно процитировал
    links = find_links(answer)
    quoted_text = " ".join(t for n in quoted_frags for t in fragments[n]).casefold()
    bad_links = [t for t in links if t.casefold() not in quoted_text]
    no_quotes = searched and not data_tools_used and not quotes

    allowed = Allowed()
    for r in tool_results:
        allowed.add_tool_result(r)
    for n in set(refs):
        for t in fragments.get(n, []):
            allowed.add_text(t)
    allowed.add_text(question)
    allowed.add_date(today)
    bad_numbers = unverified_numbers(_strip_links(answer, links), allowed)  # цифры внутри ссылок — не числа

    no_sources = not searched and not data_tools_used and bool(answer.strip())
    problems = {
        "links": [f"«{t}» нет во фрагменте, который ответ дословно процитировал" for t in bad_links],
        "refs": [f"ссылка [{n}] на фрагмент, которого не было в выдаче поиска" for n in bad_refs],
        "quotes": [f"цитата «{q}» не найдена дословно во фрагменте, на который ссылается" for q in bad_quotes]
                  + (["в справочном ответе нет ни одной цитаты «…» [n]"] if no_quotes else [])
                  + (["ответ дан без обращения к документам и данным"] if no_sources else []),
        "numbers": [f"число {t} не найдено ни в данных инструментов, ни в процитированных фрагментах" for t in bad_numbers],
    }
    if mode == "strict":
        blocking = problems["links"] + problems["refs"] + problems["quotes"] + problems["numbers"]
        warnings = []
    else:
        numbers_block = data_tools_used or not searched
        blocking = problems["links"] + problems["refs"] + (problems["numbers"] if numbers_block else [])
        warnings = problems["quotes"] + ([] if numbers_block else problems["numbers"])
    return {
        "mode": mode, "passed": not blocking, "blocking": blocking, "warnings": warnings,
        "links": {"total": len(links), "bad": bad_links},
        "refs": {"total": len(set(refs)), "bad": bad_refs},
        "quotes": {"total": len(quotes), "bad": len(bad_quotes)},
        "numbers": {"total": len(set(extract_numbers(_LIST_MARK_RE.sub(" ", REF_RE.sub(" ", _strip_links(answer, links)))))),
                    "unverified": bad_numbers},
    }
