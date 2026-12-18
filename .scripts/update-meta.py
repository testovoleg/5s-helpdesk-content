#!/usr/bin/env python3
"""Поддерживает в статьях служебные строки под заголовком:

    **Время чтения:** 15 мин.
    **Обновлено:** 25.08.2026

"Обновлено" проставляется автоматически. Дата меняется только тогда, когда
изменился сам текст статьи: правка одних служебных строк (или переименование
папки) обновлением не считается, иначе дата поднималась бы на пустом месте.

"Время чтения" скрипт не трогает — это редакторское решение. Он только
добавляет строку с расчетной оценкой, если ее еще нет, и только в articles/ и lessons/.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Время чтения показываем только у больших статей; советы читаются за минуту
READING_TIME_ROOTS = ("articles", "lessons")
# Статьи без времени чтения по решению редакции: архив «Что нового» — это
# список ссылок, читать его подряд никто не будет (Катя, 10.09.2026)
NO_READING_TIME = (
    "articles/5S AUTO/История релизов/Последние добавленные статьи",
)
CONTENT_ROOTS = ("tips", "articles", "lessons")

# Подпись у даты: "Создано", если материал с тех пор не правили, иначе
# "Обновлено". Читателю важно понимать, на какое число статья актуальна
LABEL_NEW = "Создано"
LABEL_OLD = "Обновлено"
LABELS = f"(?:{LABEL_NEW}|{LABEL_OLD})"

RE_READING = re.compile(r"(?m)^\*\*Время чтения:\*\* .*(?:\r?\n)?")
RE_UPDATED = re.compile(rf"(?m)^\*\*{LABELS}:\*\* .*(?:\r?\n)?")
# Тот же блок, свернутый в одну строку: *11 мин. · Обновлено 25.08.2026*
RE_ONELINE = re.compile(
    rf"(?m)^\*(?:(\d+) мин\. · )?({LABELS}) (\d{{2}}\.\d{{2}}\.\d{{4}})\*.*(?:\r?\n)?"
)
# ...и он же таблицей в одну строку, время чтения и дата — в двух колонках
RE_TABLE = re.compile(
    rf"(?m)^<table><tr>"
    rf"(?:<td><b>Время чтения:</b> (\d+) мин\.</td>)?"
    rf"<td><b>({LABELS}):</b> (\d{{2}}\.\d{{2}}\.\d{{4}})</td>"
    rf"</tr></table>[ \t]*(?:\r?\n)?"
)
# Строку источника забираем вместе с хвостовыми пробелами предыдущей строки:
# иначе там остается висячий перенос там, где ее приклеили к абзацу
RE_SOURCE = re.compile(r"(?m)[ \t]*\r?\n?^<sub>Источник: .*?</sub>[ \t]*")
RE_SOURCE_FIND = re.compile(r"(?m)^<sub>Источник: .*?</sub>")
# Дата последнего обновления отложенного черновика (только для .unpublished в Katya)
RE_DRAFT_UPDATED = re.compile(r"(?m)[ \t]*\r?\n?^<sub>Черновик обновл[её]н: .*?</sub>[ \t]*")
RE_DRAFT_UPDATED_FIND = re.compile(r"(?m)^<sub>Черновик обновл[её]н: (\d{2}\.\d{2}\.\d{4})</sub>")
# Как строка источника выглядела раньше — нужна только при сравнении версий
RE_SOURCE_OLD = re.compile(r"(?m)^\*\*Источник:\*\* .*(?:\r?\n)?")
# Признак переноса со старой базы знаний
RE_SOURCE_SITE = re.compile(r"(?m)^<sub>Источник: https?://(?:www\.)?5systems\.ru/help/")
RE_H1 = re.compile(r"(?m)^# .+$")


def run_git(*args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def body(text: str) -> str:
    """Текст статьи без служебных строк — по нему сравниваем версии.

    Переводы строк приводим к одному виду: в рабочей копии они CRLF, а git
    отдает LF, и без этого любой файл выглядел бы измененным."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for rx in (
        RE_TABLE,
        RE_ONELINE,
        RE_UPDATED,
        RE_READING,
        RE_SOURCE,
        RE_SOURCE_OLD,
        RE_DRAFT_UPDATED,
    ):
        text = rx.sub("", text)
    # Пустые строки и хвостовые пробелы к общему виду: их двигало
    # переоформление шапки, а текст статьи при этом не менялся
    text = "\n".join(ln.rstrip() for ln in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def head_version(rel: str) -> str | None:
    out = run_git("show", f"HEAD:{rel}")
    return out or None


def content_history(rel: str) -> list[date]:
    """Даты коммитов, в которых реально менялся текст материала.

    Служебные строки и строку источника не считаем: их правили разом во всех
    статьях, и без такой фильтрации любой материал выглядел бы обновленным.
    Путь берем на момент каждого коммита — до переименования он был другим."""
    out = run_git(
        "log", "--follow", "--diff-filter=AM", "--format=%x00%H %cI", "--name-only",
        "--", rel,
    )
    commits: list[tuple[str, str, str]] = []
    for chunk in out.split("\x00"):
        lines = [ln for ln in chunk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        sha, iso = lines[0].split(" ", 1)
        commits.append((sha, iso, lines[1]))

    dates: list[date] = []
    prev: str | None = None
    for sha, iso, path in reversed(commits):  # от старых к новым
        blob = run_git("show", f"{sha}:{path}")
        current = body(blob)
        if current != prev:
            try:
                dates.append(datetime.fromisoformat(iso).date())
            except ValueError:
                pass
            prev = current
    return dates


def git_content_date(rel: str) -> date | None:
    """Дата последней правки содержимого."""
    dates = content_history(rel)
    return dates[-1] if dates else None


def estimate_minutes(text: str) -> int:
    images = len(re.findall(r"!\[[^\]]*\]\(", text))
    plain = re.sub(r"```.*?```", " ", text, flags=re.S)
    plain = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", plain)
    plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", plain)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = re.sub(r"[#*_>`|]", " ", plain)
    words = len(plain.split())
    return max(1, math.ceil(words / 150 + images * 10 / 60))


RE_TWOLINE = re.compile(rf"(?m)^\*\*({LABELS}):\*\* (\d{{2}}\.\d{{2}}\.\d{{4}})")


def current_date_and_label(text: str) -> tuple[str | None, str | None]:
    for rx in (RE_ONELINE, RE_TABLE):
        m = rx.search(text)
        if m:
            return m.group(3), m.group(2)
    m = RE_TWOLINE.search(text)
    return (m.group(2), m.group(1)) if m else (None, None)


def current_reading(text: str) -> str | None:
    for rx in (RE_ONELINE, RE_TABLE):
        m = rx.search(text)
        if m and m.group(1):
            return f"{m.group(1)} мин."
    m = RE_READING.search(text)
    return m.group(0).strip().split("**Время чтения:**")[-1].strip() if m else None


def layout_of(text: str, rel: str) -> str:
    """Оформление блока: какое стоит в файле, такое и сохраняем.

    Для новых материалов — вид по умолчанию: таблица. В статьях в ней две
    колонки (время чтения и дата), в советах одна — только дата."""
    if RE_TABLE.search(text):
        return "table"
    if RE_ONELINE.search(text):
        return "one"
    if RE_UPDATED.search(text) or RE_READING.search(text):
        return "two"
    return "table"


def build_block(reading: str | None, updated: str, label: str, layout: str) -> str:
    if layout == "one":
        head = f"{reading} · " if reading else ""
        return f"*{head}{label} {updated}*"
    if layout == "table":
        cells = ""
        if reading:
            cells += f"<td><b>Время чтения:</b> {reading}</td>"
        cells += f"<td><b>{label}:</b> {updated}</td>"
        return f"<table><tr>{cells}</tr></table>"
    lines = []
    if reading:
        # два пробела на конце — иначе markdown склеит строки в одну
        lines.append(f"**Время чтения:** {reading}  ")
    lines.append(f"**{label}:** {updated}")
    return "\n".join(lines)


_HEAD_IDS: set[tuple[str, str]] | None = None


def head_ids() -> set[tuple[str, str]]:
    """Материалы (корень, id), которые уже есть в ветке – по index.json в HEAD.

    По id, а не по пути: перенос материала в другую папку меняет путь, но
    это не новая публикация."""
    global _HEAD_IDS
    if _HEAD_IDS is None:
        _HEAD_IDS = set()
        raw = run_git("show", "HEAD:index.json")
        try:
            for m in json.loads(raw).get("materials", []) if raw else []:
                if m.get("type") and m.get("id"):
                    _HEAD_IDS.add((m["type"], m["id"]))
        except ValueError:
            pass
    return _HEAD_IDS


def existed_before(root: str, mid: str) -> bool:
    """Был ли материал с таким id в этом корне когда-либо в истории ветки.

    Нужен, чтобы отличать возврат из архива (ветка archive) от первой
    публикации: у возвращенного материала остается его прежняя дата."""
    return bool(run_git("log", "-1", "--format=%H", "HEAD", "--", f":(glob){root}/**/{mid}.md"))


def load_unpublished() -> set[str]:
    """Папки черновиков из .unpublished: они ещё не выходили на сайт."""
    path = ROOT / ".unpublished"
    if not path.exists():
        return set()
    return {
        line.strip().strip("/")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }


def apply(
    path: Path,
    today: date,
    keep_dates: bool = False,
    from_git: bool = False,
    write: bool = True,
    unpublished: set[str] | None = None,
) -> str | None:
    rel = path.relative_to(ROOT).as_posix()
    text = path.read_text(encoding="utf-8")

    old = head_version(rel)
    changed = old is None or body(old) != body(text)

    # У статьи, перенесенной со старой базы знаний, своя история: там ее уже
    # правили. Поэтому подпись всегда "Обновлено", а дата — сайтовая, пока мы
    # текст не тронули
    transferred = bool(RE_SOURCE_SITE.search(text))

    updated, label = current_date_and_label(text)
    draft_match = RE_DRAFT_UPDATED_FIND.search(text)
    draft_updated = draft_match.group(1) if draft_match else None
    today_str = today.strftime("%d.%m.%Y")
    if unpublished is None:
        unpublished = load_unpublished()
    is_draft = Path(rel).parent.as_posix() in unpublished
    same_day_creation = label == LABEL_NEW and updated == today_str
    if not updated and old is not None:
        old_updated, old_label = current_date_and_label(old)
        same_day_creation = old_label == LABEL_NEW and old_updated == today_str

    # первый коммит перенесенной статьи — не наша правка, а перенос:
    # дату оставляем сайтовую, ее проставили руками при переносе
    first_transfer = transferred and old is None and bool(updated)

    # Первая публикация материала в ветке (его id еще нет в index.json HEAD):
    # всегда «Создано: сегодня», даже с KEEP_DATES и старой датой черновика –
    # иначе на сайте он попадет в «Что нового» как «Перенесена» или «Дополнена»
    # (Катя, 30.10.2026). Перенесенные со старой базы сохраняют сайтовую дату
    root_id = (rel.split("/", 1)[0], path.stem)
    new_in_branch = old is None and not transferred and bool(head_ids()) and root_id not in head_ids()
    # Возврат из архива – материал уже был в ветке раньше: дату из шапки
    # не трогаем (Катя, 30.10.2026)
    returned = new_in_branch and bool(updated) and existed_before(*root_id)
    first_publish = new_in_branch and not returned

    if returned and not from_git:
        pass
    elif first_publish and not from_git:
        updated = today_str
        label = LABEL_NEW
        draft_updated = None
    elif from_git:
        history = content_history(rel)
        if is_draft and not transferred:
            first_date = history[0] if history else today
            last_date = history[-1] if history else today
            updated = first_date.strftime("%d.%m.%Y")
            label = LABEL_NEW
            draft_updated = last_date.strftime("%d.%m.%Y") if last_date > first_date else None
        else:
            updated = (history[-1] if history else today).strftime("%d.%m.%Y")
            label = LABEL_NEW if len(set(history)) <= 1 else LABEL_OLD
            draft_updated = None
    elif changed and not (keep_dates and updated) and not first_transfer:
        if is_draft and not transferred:
            if old is None or not updated:
                updated = today_str
                label = LABEL_NEW
                draft_updated = None
            else:
                label = LABEL_NEW
                if updated != today_str or draft_updated is not None:
                    draft_updated = today_str
        else:
            updated = today_str
            # Если материал создан сегодня или впервые добавляется, сохраняем «Создано»
            label = LABEL_NEW if (old is None or same_day_creation) else LABEL_OLD
            draft_updated = None
    elif not updated:
        history = content_history(rel)
        if is_draft and not transferred:
            first_date = history[0] if history else today
            last_date = history[-1] if history else today
            updated = first_date.strftime("%d.%m.%Y")
            label = LABEL_NEW
            draft_updated = last_date.strftime("%d.%m.%Y") if last_date > first_date else None
        else:
            updated = (history[-1] if history else today).strftime("%d.%m.%Y")
            label = LABEL_NEW if len(set(history)) <= 1 else LABEL_OLD
            draft_updated = None

    if not is_draft or transferred:
        draft_updated = None

    label = LABEL_OLD if transferred else (label or LABEL_NEW)

    reading = None
    if rel.startswith(READING_TIME_ROOTS) and not rel.startswith(NO_READING_TIME):
        reading = current_reading(text) or f"{estimate_minutes(text)} мин."

    layout = layout_of(text, rel)

    # Строку источника всегда держим на одном месте — сразу под блоком,
    # где бы она ни лежала до этого
    src = RE_SOURCE_FIND.search(text)
    source = src.group(0) if src else None

    # Вырезаем старые строки и вставляем блок сразу после заголовка
    stripped = text
    for rx in (RE_SOURCE, RE_DRAFT_UPDATED, RE_TABLE, RE_ONELINE, RE_UPDATED, RE_READING):
        stripped = rx.sub("", stripped)
    # После вырезания строк остаются лишние пустые строки — схлопываем,
    # иначе абзацы разъезжаются при каждом прогоне
    stripped = re.sub(r"\n{3,}", "\n\n", stripped)

    h1 = RE_H1.search(stripped)
    if not h1:
        return None

    block = build_block(reading, updated, label, layout)
    if source:
        block = f"{block}\n\n{source}"
    if draft_updated:
        block = f"{block}\n\n<sub>Черновик обновлен: {draft_updated}</sub>"
    head = stripped[: h1.end()].rstrip()
    tail = stripped[h1.end() :].lstrip("\r\n")
    new = f"{head}\n\n{block}\n\n{tail}"

    if new != text:
        if write:
            path.write_text(new, encoding="utf-8", newline="")
        return f"{label} {updated}  {rel}"
    return None


def relevant_staged(names: list[str]) -> list[Path]:
    """Какие из перечисленных путей — материалы, которым нужна шапка."""
    result = []
    for name in names:
        name = name.strip()
        if not name.endswith(".md") or Path(name).name == "README.md":
            continue
        if name.split("/", 1)[0] not in CONTENT_ROOTS:
            continue
        path = ROOT / name
        if path.exists():
            result.append(path)
    return result


def staged_materials() -> list[Path]:
    """Материалы, подготовленные к коммиту — чтобы не читать все 683 файла."""
    return relevant_staged(
        run_git("diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines()
    )


def main() -> int:
    # Массовая косметическая правка (переоформили строку, поправили опечатку
    # разом во всех статьях) — не повод поднимать дату обновления везде
    keep_dates = "--keep-dates" in sys.argv or os.environ.get("KEEP_DATES") == "1"
    # Обслуживание: заново проставить даты по истории git, что бы ни лежало
    # в файлах сейчас
    from_git = "--from-git" in sys.argv
    # Проверка без записи: показать, какие шапки скрипт поправил бы
    check = "--check" in sys.argv
    # Хук: правим только файлы текущего коммита, а не все материалы
    staged_only = "--staged" in sys.argv
    if staged_only and check and (ROOT / ".scripts" / "git_snapshot.py").exists():
        from git_snapshot import check_staged
        try:
            check_staged()
        except subprocess.CalledProcessError as exc:
            return exc.returncode
        return 0

    today = date.today()
    unpublished = load_unpublished()
    touched = []
    if staged_only:
        candidates = staged_materials()
    else:
        candidates = [
            path
            for root in CONTENT_ROOTS
            for path in sorted((ROOT / root).rglob("*.md"))
        ]
    for path in candidates:
        if path.name == "README.md":
            continue
        # Папка с файлом .nometa — материалы без строки «Время чтения /
        # Обновлено» (тесты на проверку знаний; Катя, 14.09.2026)
        if any((parent / ".nometa").exists() for parent in path.parents):
            continue
        line = apply(path, today, keep_dates, from_git, write=not check, unpublished=unpublished)
        if line:
            touched.append(line)
    for line in touched:
        print(line)
    if check:
        if touched:
            print(
                "Шапки требуют обновления — запустите .scripts/update-meta.py",
                file=sys.stderr,
            )
            return 1
        print("Шапки актуальны")
        return 0
    print(f"Обновлено файлов: {len(touched)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
