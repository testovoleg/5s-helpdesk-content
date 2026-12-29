"""Общий разбор пометок, оглавлений и таблиц для вычитки и Git."""
import re
from collections import Counter
from urllib.parse import unquote

from editorial import checks

COMMENT_EXAMPLE = "> 🛠 Комментарий для черновика: *Проверить в программе.*"
COMMENT_MARK = re.compile(
    r"комментарий\s+для\s+черновика\b"
    r"|🛠\ufe0f?\s*[*_]*(?:проверить|уточнить|заменить|переснять|исправить|TODO|"
    r"для редактора|вопрос автору|редакторск\w+|служебн\w+|черновик|комментарий)\b"
    r"|^\s*>\s*(?:🛠|[*_]*Комментарий:)"
    r"|^\s*(?:>\s*)?[*_]*(?:для редакции|для редактора|редакторская пометка|TODO)\b", re.I)
HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
HIDDEN_MARK = re.compile(r"🛠|\b(?:TODO\b|FIXME\b|провер|уточн|замен|пересня|сверить|комментарий|"
                         r"служебн|для редактора|для редакции|для автора|черновик|редакторск|вопрос автору)", re.I)
INTERNAL = re.compile(
    COMMENT_MARK.pattern + r"|<sub>\s*(?:тикеты?|источник|черновик обновл[её]н)\s*:"
    r"|^\s*\*\*(?:источник|тикеты?):\*\*|^######\s+\*?опубликовано"
    r"|support\.5systems\.ru/[^\s]*ticket/", re.I)
SITE = re.compile(r"https?://kb\.5systems\.ru/", re.I)


def draft_comment_errors(text):
    """Строка, подсказка и исходная пометка без привязки к номеру строки."""
    source = checks.mask_code(text)
    raw = text.splitlines()
    for match in HTML_COMMENT.finditer(source):
        if COMMENT_MARK.search(match[0]) or HIDDEN_MARK.search(match[0]):
            row = source.count("\n", 0, match.start()) + 1
            value = text[match.start():match.end()]
            yield row, f"Пометка скрыта в HTML-комментарии. Образец: {COMMENT_EXAMPLE}", value

    visible = HTML_COMMENT.sub(lambda m: "\n" * m[0].count("\n"), source)
    for row, line in enumerate(visible.splitlines(), 1):
        if not COMMENT_MARK.search(line):
            continue
        value = raw[row-1].strip()
        prefix = re.fullmatch(r"> 🛠\ufe0f? Комментарий для черновика: (.*)", value)
        if not prefix:
            reason = "Добавьте метку 🛠" if "🛠" not in value else "Проверьте цитату и метку пометки"
        elif not re.fullmatch(r"\*(?=\S)(?:[^*]|\*\*[^*]+\*\*)+(?<!\s)\*", prefix[1]):
            reason = "Выделите весь текст пометки после метки курсивом"
        else:
            continue
        yield row, f"{reason}. Образец: {COMMENT_EXAMPLE}", value


def wording(line, raw):
    # Исключение действует только на легенду. Команда в том же абзаце проверяется.
    line = re.sub(r"зел[её]ный плюс\s*[-–—]\s*поступление,\s*красный минус\s*[-–—]\s*списание\b",
                  "", line, flags=re.I)
    return (re.search(r"зел[её]н\w* плюс|осуществите переход|произведите выбор|как видно на скриншоте|"
                      r"\b([а-яё]{3,})\s+\1\b", line, re.I)
            or (line.strip() and re.search(r"[а-яё]  +[а-яё]", raw, re.I)))


def mask(text):
    return re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m[0]),
                  checks.mask_code(text), flags=re.S)


def visible(title):
    # Текст ссылки сравниваем без экранирования Markdown. Адрес не меняем.
    return re.sub(r"\\([.*_()])", r"\1", title.strip().replace("\xa0", " ").replace("\u202f", " "))


def toc(text, masked):
    """Строка, подсказка, ключ нарушения, однозначность для блокировки."""
    section = checks.split_h2_sections(masked).get("Содержание")
    if not section:
        return
    start, body = section
    original = text.splitlines()
    seen = Counter()
    headings = {}
    for n, line in enumerate(masked.splitlines(), 1):
        m = re.match(r"^(#{1,6})[ \t]+(.+)", line)
        if not m:
            continue
        level = len(m[1])
        title = original[n-1][level:].strip()
        key = checks.slug(title)
        anchor = key if not seen[key] else f"{key}-{seen[key]}"
        seen[key] += 1
        if level > 1 and title != "Содержание" and not title.startswith("*Опубликовано"):
            headings[anchor] = (n, level, title)
    explicit = set(re.findall(r'<a\s+(?:id|name)="([^"]+)"', masked))
    links = []
    complete = True
    for n, line in enumerate(body.splitlines(), start):
        # split_h2_sections заканчивает блок только на H2. При пропущенном
        # уровне H3–H6 уже относятся к статье, а не к списку ссылок.
        if re.match(r"^#{3,6}[ \t]+", line):
            break
        if not line.strip():
            continue
        match = re.fullmatch(r"([ \t]*)(?:(?:[-*+]|\d+\.)\s+)?(?:\d+\\\.\s+)?"
                             r"\[([^\]]+)\]\(#([^)]+)\)\s*", original[n-1])
        if not match:
            complete = False
            continue
        links.append((n, len(match[1].expandtabs(4)), match[2], unquote(match[3]),
                      line.lstrip().startswith("[")))
    if not links:
        yield start-1, "Содержание — проверьте список ссылок", "toc", False
        return
    # Отдельная ссылка на родительский раздел и список подразделов под ней.
    parent = links[0][4] and not any(x[4] for x in links[1:])
    indents = sorted({v[1] for v in links})
    anchors = [x[3] for x in links]
    # Служебный раздел «Теги» в оглавлении необязателен. Явную ссылку проверяем как обычно.
    headings = {anchor: heading for anchor, heading in headings.items()
                if heading[1:] != (2, "Теги") or anchor in anchors}
    strict = complete and Counter(anchors) == Counter(headings.keys()) and not explicit.intersection(anchors)
    first_level = min((h[1] for h in headings.values()), default=2)
    if first_level > 2:
        yield start-1, f"Проверьте уровни заголовков — первый уровень разделов H{first_level} вместо H2", "levels", strict
    included = set()
    previous = 0
    for n, indent, label, anchor, standalone in links:
        if anchor in explicit and anchor not in headings:
            continue
        if anchor not in headings:
            if anchor + "-1" in headings:
                yield n, "Содержание — якорь совпадает с заголовком страницы", anchor, False
                anchor += "-1"
            else:
                yield n, f"Содержание — не найден раздел #{anchor}", anchor, False
                continue
        row, level, title = headings[anchor]
        if visible(label) != visible(title):
            yield n, f"Содержание — скопируйте заголовок «{title}»", anchor, strict
        if row <= previous or anchor in included:
            yield n, "Содержание — проверьте порядок и повторы", anchor, strict
        previous = row
        included.add(anchor)
        depth = indents.index(indent) + int(parent and not standalone)
        if depth + first_level != level:
            yield n, "Содержание — проверьте вложенность", anchor, strict and not parent
    for anchor, (row, level, title) in headings.items():
        if anchor not in included:
            kind = "Охват оглавления" if level >= 4 else "Содержание"
            yield row, f"{kind} — нет ссылки на H{level} «{title}»", anchor, False


def single_url(block):
    """Вспомогательная ячейка с единственным адресом в блоке кода."""
    return re.fullmatch(
        r"<table\b[^>]*>\s*<tr>\s*<td>\s*```[ \t]*\r?\n\s*https?://[^\s<>]+\s*"
        r"```\s*</td>\s*</tr>\s*</table>", block.strip(), re.I) is not None


def tables(text, masked):
    lines = masked.splitlines()
    raw = text.splitlines()
    stack = []
    for i, line in enumerate(lines):
        for tag in re.findall(r"</?div\b[^>]*>|<table\b[^>]*>", line, re.I):
            if tag.lower().startswith("</div"):
                if stack:
                    stack.pop()
            elif tag.lower().startswith("<div"):
                stack.append(bool(re.search(r"display\s*:\s*inline-block\b", tag, re.I)
                                  and re.search(r"max-width\s*:\s*100%", tag, re.I)))
            elif not any(stack):
                tail = "\n".join(raw[i:])
                parts = re.split(r"</table>", tail, maxsplit=1, flags=re.I)
                block = parts[0] + ("</table>" if len(parts) == 2 else "")
                if single_url(block) or (i <= 2 and re.search(
                        "Время чтения|Время прохождения|Создано|Обновлено", block)
                        and not re.search(r"<th\b", block, re.I)):
                    continue
                strict = bool(re.search(r"<th\b", block, re.I)) and not stack
                yield i+1, "Добавьте обёртку div вокруг таблицы", line.strip(), strict
        if (not any(stack) and i and "|" in lines[i-1] and re.fullmatch(
                r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*", line)):
            yield i, "Добавьте обёртку div вокруг таблицы", lines[i-1].strip(), not stack


def layout_findings(text, masked):
    yield from tables(text, masked)
    yield from toc(text, masked)
