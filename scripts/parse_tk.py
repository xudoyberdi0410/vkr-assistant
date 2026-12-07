"""Трудовой кодекс РУз (lex.uz/ru/docs/6257291) -> Markdown по статьям."""
import html, re, sys

src, dst = sys.argv[1], sys.argv[2]
t = open(src, encoding='utf-8', errors='ignore').read()
t = re.sub(r'<script.*?</script>|<style.*?</style>', '', t, flags=re.S)
lines = [re.sub(r'\s+', ' ', l).strip() for l in html.unescape(re.sub(r'<[^>]+>', '\n', t)).split('\n')]
lines = [l for l in lines if l]

JUNK = {'Предложения по документу', 'Прослушать аудио', 'Получить ссылку из элемента документа', '[', ']', 'ОКОЗ:'}
start = [k for k, l in enumerate(lines) if l.startswith('Статья 1. ')][-1]
start = max(k for k in range(start) if lines[k] == 'ОБЩАЯ ЧАСТЬ')
out, last_art = [], 0
for l in lines[start:]:
    if l in JUNK or re.fullmatch(r'\d+\.', l) or re.match(r'^\d{2}\.\d{2}\.\d{2}\.\d{2} ', l):
        continue
    if re.match(r'^(ОБЩАЯ|ОСОБЕННАЯ) ЧАСТЬ$', l):
        out.append(f'\n# {l}\n')
    elif re.match(r'^РАЗДЕЛ [IVXLC]+\.', l):
        out.append(f'\n## {l}\n')
    elif re.match(r'^Глава \d+\. ', l):
        out.append(f'\n### {l}\n')
    elif m := re.match(r'^Статья (\d+)\. ', l):
        n = int(m.group(1))
        if n < last_art:  # началось что-то после кодекса
            break
        last_art = n
        out.append(f'\n#### {l}\n')
    else:
        if last_art == 593 and len(out) and re.match(r'^(Президент|Ташкент|г\. Ташкент|\(Национальная база)', l):
            out.append(l)
            break
        out.append(l)
# склеиваем строки, порванные ссылками внутри абзаца
merged = []
for l in out:
    if merged and not l.startswith(('\n#', '#')) and not merged[-1].startswith(('\n#', '#')) \
            and not re.search(r'[.;:!?)]$', merged[-1]):
        merged[-1] = merged[-1] + ' ' + l
    else:
        merged.append(l)
text = '\n'.join(merged)
hdr = ('# Трудовой кодекс Республики Узбекистан\n\n'
       'Источник: Национальная база данных законодательства Республики Узбекистан, '
       'https://lex.uz/ru/docs/6257291 (утверждён Законом РУз от 28.10.2022 № ЗРУ-798). '
       'Текст загружен 06.12.2026.\n')
open(dst, 'w', encoding='utf-8').write(hdr + text)
print('articles:', last_art, 'chars:', len(text))
