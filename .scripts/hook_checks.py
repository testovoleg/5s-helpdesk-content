"""Проверки подготовленного снимка. Сравнение с прежней версией по виду нарушения."""
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

from editorial import checks, meta
from git_snapshot import article, git, paths
from review import audit
from editorial_checks import INTERNAL, SITE, draft_comment_errors, layout_findings, mask

RASTER = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff", ".tif"}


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
    invalid = {row for row, _, _ in draft_comment_errors(text)}
    for n, line in enumerate(lines, 1):
        if n in invalid or INTERNAL.search(line):
            yield n, "Уберите служебную пометку из версии для сайта", line.strip()
        elif SITE.search(line):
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
    """Блокировать только однозначные нарушения."""
    yield from draft_comment_errors(text)
    for row, message, key, strict in layout_findings(text, mask(text)):
        if strict:
            yield row, message, key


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
            # Пометки сравниваем в layout по исходному тексту, без номера строки.
            findings, notes = audit(text, tip, check_comments=False)
            prior_layout = Counter((msg, key) for _, msg, key in layout(previous))
            blocking = set()
            for n, msg, key in layout(text):
                blocking.add(f"{n} · {msg}")
                if prior_layout[msg, key]:
                    prior_layout[msg, key] -= 1
                    print(f"РАНЕЕ {name}:{n}: {msg}")
                else:
                    errors.append(f"{name}:{n}: {msg}")
            known = Counter(audit(previous, tip, check_comments=False)[0]) if previous else Counter()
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
                    if note not in blocking and not INTERNAL.search(note) and "Проверьте термин" not in note:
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
