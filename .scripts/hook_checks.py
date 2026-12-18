"""Проверки подготовленного снимка. Сравнение с прежней версией по виду нарушения."""
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

from editorial import checks, meta
from git_snapshot import article, git, paths
from review import audit

RASTER = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff", ".tif"}
INTERNAL = re.compile(
    r"🛠|комментарий для черновика|<sub>\s*(?:тикеты?|источник|черновик обновл[её]н)\s*:"
    r"|^\s*\*\*(?:источник|тикеты?):\*\*|^######\s+\*?опубликовано"
    r"|<!--.*(?:TODO|проверить|уточнить|заменить|служебный)|support\.5systems\.ru/[^\s]*ticket/", re.I)


def image(name):
    return name.startswith(("articles/", "lessons/", "tips/", "whats-new/")) and Path(name).suffix.lower() in RASTER


def image_checks(folder, changed, env):
    selected = [n for n, old in changed.items() if old and image(n)]
    if not selected:
        return []
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("Для проверки изображений установите Pillow в Python, используемый хуком.")
    seen = {}
    blobs = {}
    for entry in paths("ls-files", "-s", env=env):
        if entry:
            info, name = entry.split("\t", 1)
            if image(name):
                blobs[name] = info.split()[1]
                if name not in changed:
                    seen.setdefault(blobs[name], name)
    errors = []
    for name in selected:
        path = folder / name
        try:
            with Image.open(path) as im:
                im.verify()
            with Image.open(path) as im:
                for frame in range(getattr(im, "n_frames", 1)):
                    im.seek(frame)
                    im.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            errors.append(f"{name}: повреждённое изображение ({exc})")
            continue
        sha = blobs[name]
        if sha in seen:
            print(f"ПРЕДУПРЕЖДЕНИЕ {name}: совпадает с {seen[sha]}")
        seen[sha] = name
    return errors


def publication(text, name, pending):
    """Только служебные пометки и ссылки в тексте, без примеров кода."""
    masked = checks.mask_code(text)
    lines = masked.splitlines()
    for n, line in enumerate(lines, 1):
        if INTERNAL.search(line):
            yield n, "Уберите служебную пометку из версии для сайта", line.strip()
        elif re.search(r"https?://kb\.5systems\.ru/", line, re.I):
            yield n, "Замените внутренний URL относительной ссылкой для сайта", line.strip()
    for n, url, img in checks.iter_links(masked):
        if img:
            continue
        parsed = urlsplit(url)
        if not parsed.scheme and not parsed.netloc and parsed.path:
            target = (Path(name).parent / unquote(parsed.path)).resolve()
            if target in pending or target.parent in pending:
                yield n, "Ссылка на отложенный материал", url


def layout(text):
    """Строгая проверка простых таблиц и однозначно сопоставимых оглавлений."""
    masked = checks.mask_code(text)
    masked = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m[0]), masked, flags=re.S)
    lines = masked.splitlines()
    depth = 0
    for i, line in enumerate(lines):
        if re.search(r"<div\b", line, re.I):
            depth += 1
        if not depth and i and "|" in lines[i-1] and re.fullmatch(
                r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*", line):
            yield i, "Добавьте обёртку div вокруг таблицы", lines[i-1].strip()
        if not depth and re.match(r"^\s*<table\b", line, re.I) and i > 2:
            block = "\n".join(lines[i:]).split("</table>", 1)[0]
            if "<th" in block.lower() and not re.search("Время чтения|Время прохождения", block):
                yield i+1, "Добавьте обёртку div вокруг таблицы", line.strip()
        if "</div>" in line:
            depth = max(depth-1, 0)
    sections = checks.split_h2_sections(masked)
    if "Содержание" not in sections:
        return
    start, body = sections["Содержание"]
    links = []
    for n, line in enumerate(body.splitlines(), start):
        if not line.strip():
            continue
        match = re.fullmatch(r"( *)(?:[-*+]|\d+\.) +\[([^\]]+)\]\(#([^)]+)\)\s*", line)
        if not match:
            return
        links.append((n, len(match[1]), match[2], unquote(match[3])))
    headings = [(len(h), name.strip()) for h, name in re.findall(r"^(#{2,5})[ \t]+(.+)$", masked, re.M)
                if name.strip() != "Содержание"]
    anchors = [checks.slug(title) for _, title in headings]
    if (not links or len(anchors) != len(set(anchors)) or
            Counter(anchors) != Counter(link[3] for link in links)):
        return
    levels = sorted({link[1] for link in links})
    for i, (n, indent, label, anchor) in enumerate(links):
        level, title = headings[anchors.index(anchor)]
        if label != title:
            yield n, f"Содержание — скопируйте заголовок «{title}»", anchor
        if anchors[i] != anchor:
            yield n, "Содержание — восстановите порядок разделов", anchor
        if levels.index(indent) + 2 != level:
            yield n, "Содержание — проверьте вложенность", anchor


def check_materials(folder, base, changed, target=None):
    errors = []
    pending = set()
    registry = folder / ".unpublished"
    if registry.exists():
        pending = {Path(s.strip()).resolve() for s in registry.read_text(encoding="utf-8-sig").splitlines()
                   if s.strip() and not s.strip().startswith("#")}
    before = set(paths("ls-tree", "-r", "--name-only", base))
    for name, old in changed.items():
        if not old or not (article(name) or name.startswith("whats-new/") and name.endswith(".md")):
            continue
        path = folder / name
        text = path.read_text(encoding="utf-8-sig")
        previous = git("show", base + ":" + old).decode("utf-8-sig") if old in before else ""
        if article(name):
            tip = name.startswith("tips/")
            findings, notes = audit(text, tip)
            prior_layout = Counter((msg, key) for _, msg, key in layout(previous))
            for n, msg, key in layout(text):
                if prior_layout[msg, key]:
                    prior_layout[msg, key] -= 1
                    print(f"РАНЕЕ {name}:{n}: {msg}")
                else:
                    errors.append(f"{name}:{n}: {msg}")
            known = Counter(audit(previous, tip)[0]) if previous else Counter()
            for message in findings:
                # Номера строк не входят в ключ, иначе сдвиг текста превращает старую ошибку в новую.
                line = next((n for n, s in enumerate(text.splitlines(), 1)
                             if s.startswith("## ") and f"«{s[3:].strip()}»" in message), 1)
                detail = f"{name}:{line}: {message}"
                if known[message]:
                    known[message] -= 1
                    print("РАНЕЕ", detail)
                else:
                    errors.append(detail)
            if target is None:
                for note in notes:
                    if not re.search(r"Проверьте термин|🛠|Комментарий для черновика|<sub>Тикет", note):
                        print(f"СВЕРИТЬ {name}:{note}")
                minutes = meta.current_reading(text)
                estimate = meta.estimate_minutes(text)
                if not tip and minutes and minutes != f"{estimate} мин.":
                    print(f"СВЕРИТЬ {name}:3: время чтения {minutes}, оценка {estimate} мин.")
        if target:
            prior = Counter((msg, value) for _, msg, value in publication(previous, old, pending))
            for n, msg, value in publication(text, name, pending):
                detail = f"{name}:{n}: {msg}"
                if target == "refs/heads/master" and not prior[msg, value]:
                    errors.append(detail)
                elif target == "refs/heads/master":
                    prior[msg, value] -= 1
                    print("РАНЕЕ", detail)
                else:
                    print("ДЛЯ САЙТА", detail)
    return errors
