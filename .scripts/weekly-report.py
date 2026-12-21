#!/usr/bin/env python3
"""Собрать недельный отчёт по локальной истории Git и подготовить вставку в 5S Portal."""
import argparse
import html
import json
import posixpath
import re
import runpy
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from difflib import SequenceMatcher
from functools import cache
from io import BytesIO
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CHECK = runpy.run_path(str(HERE / "check-content.py"))
MOSCOW = timezone(timedelta(hours=3))
KINDS = {"articles": "статей", "tips": "советов", "lessons": "уроков"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif"}
LINK_SOURCES = Path.home() / "Documents/Скрины для статей/5S LINK Веб-приложение"
BLOBS = {}


def git(*args, data=None):
    return subprocess.run(["git", *args], cwd=ROOT, input=data,
                          stdout=subprocess.PIPE, check=True).stdout


def revision(ref, boundary):
    # Git --before включителен. Полночь понедельника относится к следующей неделе.
    cutoff = datetime.combine(boundary, time.min, MOSCOW) - timedelta(seconds=1)
    return git("rev-list", "-1", "--first-parent", "--before=" + cutoff.isoformat(), ref).decode().strip()


def load_texts(hashes):
    missing = sorted(set(hashes) - BLOBS.keys())
    if not missing:
        return
    stream = BytesIO(git("cat-file", "--batch", data=("\n".join(missing) + "\n").encode()))
    for expected in missing:
        sha, kind, size = stream.readline().split()
        if sha.decode() != expected or kind != b"blob":
            raise ValueError("Не удалось прочитать текст из Git: " + expected)
        BLOBS[expected] = stream.read(int(size)).decode("utf-8-sig")
        stream.read(1)


@cache
def image_refs(sha):
    body = CHECK["mask_code"](BLOBS[sha])
    urls = [url for _, url, image in CHECK["iter_links"](body) if image]
    urls.extend(re.findall(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)""", body, re.I))
    return [unquote(urlsplit(url).path) for url in urls if not url.startswith(CHECK["SKIP_PREFIXES"])]


@cache
def reader_text(sha):
    """Для редакторской статистики сравниваем текст без служебных строк и адресов ссылок."""
    body = re.sub(r"<!--.*?-->", "", BLOBS[sha], flags=re.S)
    body = re.sub(r"(?im)^[ \t]*(?:<sub>(?:Источник|Тикеты?|Опубликовано):|###### \*Опубликовано"
                  r"|<table><tr><td><b>(?:Время чтения|Создано|Обновлено)"
                  r"|>[^\n]*(?:Комментарий для черновика|статья редактируется)).*$", "", body)
    # Оставляем место ссылки, чтобы добавление и удаление по-прежнему учитывались.
    # Подписи иллюстраций и постеров остаются частью материала.
    body = re.sub(r"(?<!!)\[(?!!\[)(?:[^\[\]\n]|\[[^\]\n]*\])*\](?=\()", "[]", body)
    body = re.sub(r"""<a\b(?=[^>]*\bhref\s*=)[^>]*>(?:(?!</?a\b|<img\b).)*?</a>""",
                  "[]", body, flags=re.I)
    body = re.sub(r"\]\((?:[^()\n]|\([^()\n]*\))*\)", "]", body)
    body = re.sub(r"""\b(?:href|src)=["'][^"']*["']""", "", body)
    return tuple(clean for line in body.splitlines() if (clean := " ".join(line.split())))


@dataclass
class Page:
    title: str
    path: str
    sha: str
    site: str
    images: frozenset
    frames: frozenset


class Snapshot:
    def __init__(self, ref):
        self.ref = ref
        self.pages = {}
        self.image_hashes = set()
        if not ref:
            return
        index = json.loads(git("show", ref + ":index.json"))
        sections = CHECK["section_paths"](index)
        files = {}
        for item in git("ls-tree", "-rz", ref, "--", *KINDS).split(b"\0"):
            if item:
                meta, path = item.decode().split("\t", 1)
                files[path] = meta.split()[2]
        self.image_hashes = {sha for path, sha in files.items()
                             if PurePosixPath(path).suffix.lower() in IMAGE_EXT}
        materials = [m for m in index["materials"] if m["type"] in KINDS]
        paths = [posixpath.join(m["path"], m["file"]) for m in materials]
        load_texts(files[path] for path in paths)
        for m, path in zip(materials, paths):
            images, frames = set(), set()
            for rel in image_refs(files[path]):
                target = posixpath.normpath(posixpath.join(m["path"], rel))
                if target not in files or PurePosixPath(target).suffix.lower() not in IMAGE_EXT:
                    continue
                base = re.sub(r"-v-ramke(?=\.[^./]+$)", "", target)
                if base != target:
                    frames.add(files[target])
                images.add(files.get(base, files[target]))
            chain = sections.get(posixpath.dirname(m["path"]), "")
            url = ""
            if chain and all(chain.split("/")):
                url = "https://kb.5systems.ru/" + chain + "/" + m["id"]
            key = (m["type"], m["id"])
            if key in self.pages:
                raise ValueError("Повтор идентификатора в разделе: " + str(key))
            self.pages[key] = Page(m["title"], path, files[path], url,
                                   frozenset(images), frozenset(frames))


def changes(before, after):
    result, moves = set(), set()
    for key, page in after.pages.items():
        old = before.pages.get(key)
        if old and old.path != page.path:
            moves.add(key)
        if (not old or old.images != page.images or old.frames != page.frames
                or (old.sha != page.sha and reader_text(old.sha) != reader_text(page.sha))):
            result.add(key)
    return result, moves


def pending_edits(draft, live):
    """Различия рабочего текста и снимков с опубликованной редакцией на одну дату."""
    draft_lines = reader_text(draft.sha) if draft else ()
    live_lines = reader_text(live.sha) if live else ()
    draft_media = draft.images | draft.frames if draft else set()
    live_media = live.images | live.frames if live else set()
    added, removed = Counter(draft_media - live_media), Counter(live_media - draft_media)
    for action, a, b, c, d in SequenceMatcher(None, live_lines, draft_lines, autojunk=False).get_opcodes():
        if action != "equal":
            added.update(draft_lines[c:d])
            removed.update(live_lines[a:b])
    return added, removed


def screenshot_counts(sources, start, end):
    seen = set()
    rows = []
    for folder in sources:
        folder = folder.expanduser().resolve()
        if not folder.is_dir():
            raise ValueError("Нет папки исходных скриншотов: " + str(folder))
        count = 0
        for file in folder.rglob("*"):
            if file.suffix.lower() not in IMAGE_EXT or not file.is_file():
                continue
            day = datetime.fromtimestamp(file.stat().st_mtime, MOSCOW).date()
            if start <= day < end and file not in seen:
                seen.add(file)
                count += 1
        rows.append((folder.name, count))
    return rows


def github_root():
    url = git("remote", "get-url", "origin").decode().strip().removesuffix(".git")
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+)", url)
    if not match:
        raise ValueError("Не удалось определить адрес GitHub по remote origin")
    return "https://github.com/" + match[1]


def brief_description(old, page):
    """Подсказка для вычитки по разделам, в которых действительно были изменения."""
    before = reader_text(old.sha) if old else ()
    after = reader_text(page.sha)
    media = old and (old.images != page.images or old.frames != page.frames)
    if before == after:
        return "обновлены иллюстрации." if media else ""
    changed = set()
    for op, _, _, i, j in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if op != "equal":
            changed.update(range(i, j))
    sections = []
    heading = ""
    for i, line in enumerate(after):
        if re.match(r"^#{1,6} ", line):
            heading = re.sub(r"^#+\s+(?:\d+[.)]\s+)?", "", line).strip("* ")
            if (line.startswith("# ") or heading in {"Содержание", "Введение", "Теги",
                    "Похожие вопросы", "Материалы для изучения"} or
                    re.search(r"<[^>]+>|\[\]", heading) or len(heading) > 80):
                heading = ""
        if i in changed and heading and heading not in sections:
            sections.append(heading)
    generic = {"Вопрос", "Ответ", "Проблема", "Причина", "Решение", "См. также"}
    specific = [s for s in sections if s not in generic]
    if not old and not specific and page.path.startswith("tips/"):
        for i, line in enumerate(after[:-1]):
            if line in {"## Вопрос", "## Проблема"}:
                example = after[i + 1].strip("* ")
                if len(example) <= 200 and not re.search(r"[<>\[\]#]", example):
                    return "разобрана ситуация из практики. " + example
    sections = specific or sections
    if sections:
        names = " и ".join("«" + s.replace("«", "„").replace("»", "“") + "»" for s in sections[:2])
        if old:
            summary = ("обновлён раздел " if len(sections) == 1 else "обновлены разделы ") + names
        else:
            summary = ("подготовлен раздел " if len(sections) == 1 else "подготовлены разделы ") + names
    else:
        summary = "обновлён текст" if old else "подготовлена инструкция"
    return summary + (", обновлены иллюстрации" if media else "") + "."


def report(start, sources, notes, descriptions=None):
    end = start + timedelta(days=7)
    refs = [revision(branch, day) for branch in ("origin/Katya", "origin/master")
            for day in (start, end)]
    snapshots = {ref: Snapshot(ref) for ref in dict.fromkeys(refs)}
    old_draft, draft, old_live, live = (snapshots[ref] for ref in refs)
    draft_changes, draft_moves = changes(old_draft, draft)
    published, live_moves = changes(old_live, live)
    first = published - old_live.pages.keys()
    drafts = draft_changes - published
    # Простое выравнивание Katya с ранее опубликованной версией не создаёт черновик.
    drafts = {key for key in drafts if key not in live.pages
              or any(pending_edits(draft.pages[key], live.pages[key]))}
    # Один материал может выйти и получить следующие черновые правки за ту же неделю.
    for key in draft_changes & published:
        previous_delta = pending_edits(old_draft.pages.get(key), old_live.pages.get(key))
        current_delta = pending_edits(draft.pages[key], live.pages[key])
        if any(current - previous for current, previous in zip(current_delta, previous_delta)):
            drafts.add(key)
    worked = drafts | published
    repo = github_root()

    def breakdown(keys):
        counts = Counter(key[0] for key in keys)
        kinds = ", ".join(f"{label} — {counts[kind]}" for kind, label in KINDS.items() if counts[kind])
        return f"**{len(keys)}**" + (f" ({kinds})" if kinds else "")

    def material_list(title, keys, snap, site=False, moved=False):
        if not keys:
            return []
        rows = ["", f"**{title} — {len(keys)}**", ""]
        for key in sorted(keys, key=lambda k: snap.pages[k].path):
            page = snap.pages[key]
            url = page.site if site else ""
            url = url or f"{repo}/blob/{snap.ref}/{quote(page.path)}"
            label = page.title.replace("[", "［").replace("]", "］")
            old = (old_live if site else old_draft).pages.get(key)
            if not site and key in published:
                old = live.pages[key]
            row = f"• [{label}]({url})"
            if not moved:
                name = ("site/" if site else "draft/") + key[1]
                description = (descriptions or {}).get(name) or brief_description(old, page)
                if description:
                    row += " — " + description
            rows.append(row)
        return rows

    new_materials = worked - old_draft.pages.keys() - old_live.pages.keys()
    lines = [f"**Отчёт по базе знаний за {start:%d.%m.%Y} – {end-timedelta(days=1):%d.%m.%Y}**", "",
             f"Материалов в работе — {breakdown(worked)}. Из них новых за неделю — {breakdown(new_materials)}.",
             f"Первые публикации — {breakdown(first)}. Обновления опубликованных материалов — {breakdown(published-first)}.",
             f"Новые или доработанные черновые редакции, оставшиеся в работе, — **{len(drafts)}**."]
    lines += material_list("Впервые опубликованы", first, live, True)
    lines += material_list("Обновлены на сайте", published-first, live, True)
    new_drafts = drafts - old_draft.pages.keys() - live.pages.keys()
    lines += material_list("Новые черновики до первой публикации", new_drafts, draft)
    lines += material_list("Доработаны черновики до первой публикации", drafts-live.pages.keys()-new_drafts, draft)
    lines += material_list("Доработаны рабочие редакции действующих материалов", drafts & live.pages.keys(), draft)
    lines += material_list("Перенесены на сайте", live_moves, live, True, moved=True)
    lines += material_list("Перенесены только в черновиках", draft_moves-live_moves, draft, moved=True)

    previous = old_draft.image_hashes | old_live.image_hashes
    groups = defaultdict(set)
    frames = set()
    for snap, keys in ((draft, drafts | (published & draft_changes)), (live, published)):
        for key in keys:
            page = snap.pages[key]
            group = PurePosixPath(page.path).parts[1]
            groups[group].update(page.images - previous)
            frames.update(page.frames - previous)
    lines.extend(["", "**Скриншоты**", ""])
    for folder, count in screenshot_counts(sources, start, end):
        lines.append(f"• Исходные файлы ({folder}) — **{count}**.")
    if not sources:
        lines.append("Количество черновых снимков не проверено: папки исходников не заданы.")
    final_images = set().union(*groups.values())
    lines.append(f"• В тексты вошли новые или обновлённые скриншоты — **{len(final_images)}**.")
    for group, hashes in sorted(groups.items()):
        if hashes:
            lines.append(f"• {group} — {len(hashes)}.")
    if frames:
        lines.append(f"• Дополнительно подготовлены версии в рамке — {len(frames)}.")

    commits = {}
    for old, new in ((old_draft, draft), (old_live, live)):
        if new.ref and old.ref != new.ref:
            span = old.ref + ".." + new.ref if old.ref else new.ref
            history = git("log", "--no-merges", "--format=%H%x09%s", span, "--",
                          ".scripts", ".githooks", ".codex/skills", "tests", "AGENTS.md")
            for line in history.decode().splitlines():
                sha, title = line.split("\t", 1)
                commits.setdefault(title, sha)
    if commits:
        lines.extend(["", "**Настройка и оптимизация работы**", ""])
        lines.extend(f"• [{title}]({repo}/commit/{sha})" for title, sha in commits.items())
    if notes.strip():
        lines.extend(["", notes.strip()])
    return "\n".join(lines)


INLINE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s()]+)\)|\*\*([^*\n]+)\*\*")


def portable_markup(text):
    """Экранируем авторский текст; разрешены только выделения и веб-ссылки."""
    def replace(match):
        if match[3] is not None:
            return "<strong>" + html.escape(match[3]) + "</strong>"
        label = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", html.escape(match[1]))
        return f'<a href="{html.escape(match[2], quote=True)}">{label}</a>'

    parts, offset = [], 0
    for match in INLINE.finditer(text):
        parts.extend([html.escape(text[offset:match.start()]), replace(match)])
        offset = match.end()
    parts.append(html.escape(text[offset:]))
    return "".join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="любая дата недели; по умолчанию прошлая календарная неделя, Москва")
    parser.add_argument("--screenshots", action="append", type=Path, metavar="ПАПКА",
                        help="папка исходников; можно повторять. По умолчанию — папка скриншотов 5S LINK, если есть")
    parser.add_argument("--notes", type=Path, help="авторские дополнения к статистике (UTF-8)")
    parser.add_argument("--descriptions", type=Path, help="описания материалов в JSON по ключам site/slug и draft/slug")
    parser.add_argument("--text", type=Path, help="вместо сбора оформить готовый текст для портала (UTF-8)")
    parser.add_argument("--save-text", type=Path, help="дополнительно сохранить исходный текст для вычитки")
    parser.add_argument("--output", type=Path, help="путь к HTML, по умолчанию weekly-report-ДАТА.html")
    args = parser.parse_args()
    if args.text and (args.notes or args.screenshots or args.descriptions):
        parser.error("--text оформляет готовый отчёт; дополнения используются при сборе")
    day = args.week or datetime.now(MOSCOW).date() - timedelta(days=7)
    start = day - timedelta(days=day.weekday())
    output = args.output or Path(f"weekly-report-{start.isoformat()}.html")
    if output.suffix.lower() != ".html" or any(p and p.resolve() == output.resolve() for p in (args.text, args.notes)):
        parser.error("для результата укажите отдельный файл .html")
    if args.save_text and (args.save_text.suffix.lower() not in {".md", ".txt"} or
                           any(p and p.resolve() == args.save_text.resolve() for p in (args.text, args.notes))):
        parser.error("для вычитки укажите отдельный файл .md или .txt")
    try:
        if args.text:
            content = args.text.read_text(encoding="utf-8-sig").rstrip("\n")
        else:
            sources = args.screenshots or ([LINK_SOURCES] if LINK_SOURCES.is_dir() else [])
            notes = args.notes.read_text(encoding="utf-8-sig") if args.notes else ""
            descriptions = {}
            source = args.descriptions or Path(f"weekly-report-{start.isoformat()}.json")
            if args.descriptions or source.is_file():
                descriptions = json.loads(source.read_text(encoding="utf-8-sig"))
                if not isinstance(descriptions, dict) or not all(
                        k.startswith(("site/", "draft/")) and isinstance(v, str) for k, v in descriptions.items()):
                    raise ValueError("ожидается JSON с текстами по ключам site/slug и draft/slug")
            content = report(start, sources, notes, descriptions)
        template = (HERE / "weekly-report-template.html").read_text(encoding="utf-8")
        page = template.replace("<!--REPORT-->", portable_markup(content), 1)
        if args.save_text:
            args.save_text.write_text(content + "\n", encoding="utf-8")
        output.write_text(page, encoding="utf-8")
        print(f"Отчёт: {output.resolve()}")
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as error:
        parser.exit(1, f"Не удалось собрать отчёт: {error}\n")


if __name__ == "__main__":
    main()
