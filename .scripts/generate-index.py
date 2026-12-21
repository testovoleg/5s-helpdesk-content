#!/usr/bin/env python3
"""Generate index.json with materials and their last update dates."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT_ROOTS = ("tips", "articles", "lessons")
INDEX_PATH = ROOT / "index.json"


def run_git(*args: str) -> str:
    # core.quotepath=false: иначе git отдаёт кириллические пути экранированными
    # и в кавычках, и подставить их обратно в git log уже нельзя
    return subprocess.check_output(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=ROOT,
        stderr=subprocess.DEVNULL,
        text=True,
        # git отдаёт пути в UTF-8; на Windows без этого Python декодирует их
        # системной кодировкой (cp1251) и падает на кириллице
        encoding="utf-8",
    ).strip()


def is_dirty(path: str) -> bool:
    """Есть ли незакоммиченные правки содержимого. Переименования и удаления
    не в счёт: при переезде раздела содержимое статьи не меняется, а дата
    обновления не должна прыгать на сегодня."""
    try:
        for args in (
            ("diff", "--cached", "--diff-filter=AM", "--name-only"),
            ("diff", "--diff-filter=AM", "--name-only"),
            ("ls-files", "--others", "--exclude-standard"),
        ):
            if run_git(*args, "--", path):
                return True
        return False
    except subprocess.CalledProcessError:
        return False


def git_added_date(rel_file: str) -> str | None:
    """Когда материал появился в репозитории.

    Берем самый первый коммит, где файл был добавлен; --follow не дает дате
    сброситься при переименовании папки. По ней сортируем индекс: дата в самой
    статье может быть сайтовой и уводить свежий перенос в конец списка."""
    try:
        out = run_git(
            "log", "--follow", "--diff-filter=A", "--format=%cI", "--", rel_file
        )
    except subprocess.CalledProcessError:
        return None
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return lines[-1] if lines else None


def git_last_commit_date(path: str) -> str | None:
    """Дата последней правки содержимого материала.

    Считаем по каждому файлу отдельно с --follow, чтобы история не обрывалась
    на переименовании, и с --diff-filter=AM, чтобы сам коммит переименования
    не выдавался за обновление статьи."""
    try:
        files = run_git("ls-files", "--", path).splitlines()
    except subprocess.CalledProcessError:
        return None

    newest: str | None = None
    for rel in files:
        try:
            out = run_git(
                "log", "--follow", "--diff-filter=AM", "-1", "--format=%cI", "--", rel
            )
        except subprocess.CalledProcessError:
            continue
        if out and (newest is None or sort_ts(out) > sort_ts(newest)):
            newest = out
    return newest


def fs_mtime_iso(path: Path) -> str | None:
    newest = 0.0
    for fp in path.rglob("*"):
        if fp.is_file():
            newest = max(newest, fp.stat().st_mtime)
    if not newest:
        return None
    return (
        datetime.fromtimestamp(newest, tz=timezone.utc)
        .astimezone()
        .isoformat(timespec="seconds")
    )


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sort_ts(value: str | None) -> datetime:
    """Дата для сортировки. Разбираем строку, а не сравниваем её посимвольно:
    иначе даты с разными часовыми поясами встанут не в том порядке."""
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    # Даты из статей идут без времени и часового пояса, из git — с ними:
    # без общего знаменателя сравнение падает
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def blob_sha(path: Path) -> str:
    """git blob hash файла — тот же, что у GitHub в дереве репозитория и у
    `git hash-object`. Сайт использует его как ключ кэша статьи: меняется при
    любой правке файла, даже если дату в шапке не тронули."""
    # в репозитории файлы хранятся с LF (core.autocrlf=true отдаёт в рабочую
    # копию CRLF): считаем хэш от того, что лежит в git
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob %d" % len(data) + b"\0" + data).hexdigest()


def pick_main_file(article_mds: list[str]) -> str:
    if "ARTICLE.md" in article_mds:
        return "ARTICLE.md"
    return sorted(article_mds)[0]


def extract_title(md_path: Path, fallback: str) -> str:
    try:
        text = md_path.read_text(encoding="utf-8")
    except OSError:
        return fallback
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def read_order(dir_path: Path) -> list[str]:
    order_file = dir_path / ".order"
    if not order_file.exists():
        return []
    names = []
    for line in order_file.read_text(encoding="utf-8").splitlines():
        name = line.strip()
        if name and not name.startswith("#") and not name.startswith("-"):
            names.append(name)
    return names


RE_ID = re.compile(r"(?m)^# id: (\S+)")


def read_id(dir_path: Path) -> str | None:
    """Идентификатор раздела — строка `# id: <латиница>` в его .order.

    Из него сайт делает короткий адрес раздела (пожелание разработчика,
    18.09.2026): kb.5systems.ru/articles/5s-auto/procenka-zapchastey-i-rabot/…
    У материалов идентификатор не хранится: это имя md-файла без .md."""
    order_file = dir_path / ".order"
    if not order_file.exists():
        return None
    m = RE_ID.search(order_file.read_text(encoding="utf-8"))
    return m.group(1) if m else None


RE_UUID = re.compile(r"(?m)^# uuid: (\S+)")


def read_uuid(dir_path: Path) -> str | None:
    """Постоянный UUID раздела — строка `# uuid: …` в его .order (пожелание
    разработчика, 30.09.2026). В отличие от id, не меняется при переименовании
    раздела. Новому разделу UUID выдается один раз и дальше не трогается."""
    order_file = dir_path / ".order"
    if not order_file.exists():
        return None
    m = RE_UUID.search(order_file.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def read_hidden(dir_path: Path) -> set[str]:
    """Материалы раздела, которых не должно быть в навигации.

    Строка в .order с дефисом в начале: "-Обзор интерфейса Онлайн-каталога".
    Такая статья лежит в разделе как обычно и открывается по ссылке из другого
    материала, но в списке раздела не показывается."""
    order_file = dir_path / ".order"
    if not order_file.exists():
        return set()
    hidden = set()
    for line in order_file.read_text(encoding="utf-8").splitlines():
        name = line.strip()
        if name.startswith("-") and not name.startswith("- "):
            hidden.add(name[1:].strip())
    return hidden


def is_material(dir_path: Path) -> bool:
    """Папка статьи, а не раздела: в ней лежат .md, кроме README."""
    return any(
        f.suffix == ".md" and f.name != "README.md"
        for f in dir_path.iterdir()
        if f.is_file()
    )


def collect_sections(dir_path: Path) -> list[dict]:
    """Дерево разделов в порядке из файлов .order.

    Порядок задается вручную, потому что он смысловой, а не алфавитный:
    он повторяет порядок разделов на сайте. Разделы, которых нет в .order,
    дописываются в конец по алфавиту — чтобы новая папка попала в индекс,
    даже если про список забыли."""
    if not dir_path.exists():
        return []

    present = {
        d.name: d
        for d in sorted(dir_path.iterdir(), key=lambda d: d.name)
        if d.is_dir() and d.name not in ("attachments", ".git") and not is_material(d)
    }

    wanted = read_order(dir_path)
    # Подраздел из другого раздела — строкой с путем ("../Маркировка/Интеграция
    # с ТС ПИоТ"), как и заимствованная статья: папка одна, показывается в двух
    # местах. Узел получает настоящий путь и признак borrowed.
    borrowed_dirs = {}
    for n in wanted:
        if "/" in n:
            target = (dir_path / n).resolve()
            if target.is_dir() and not is_material(target):
                borrowed_dirs[n] = target
    names = [n for n in wanted if n in present or n in borrowed_dirs]
    names += [n for n in present if n not in wanted]

    sections = []
    for name in names:
        folder = present[name] if name in present else borrowed_dirs[name]
        node: dict = {
            "name": folder.name,
            "path": folder.relative_to(ROOT).as_posix(),
            # Латинский идентификатор раздела из его .order — для адреса
            "id": read_id(folder),
            # Постоянный UUID раздела из его .order
            "uuid": read_uuid(folder),
            # Позиция в .order родителя — той же нумерацией, что и order у
            # статей раздела: статьи и подразделы в списке перемешаны, и сайт
            # должен ставить подраздел между статьями, как на старом сайте.
            # Неперечисленные — после списка
            "order": wanted.index(name) if name in wanted else len(wanted),
        }
        if name in borrowed_dirs:
            node["borrowed"] = True
        children = collect_sections(folder)
        if children:
            node["sections"] = children
        sections.append(node)
    return sections


# "Создано" — материал с момента создания не правили, "Обновлено" — правили
LABELS = "(?:Создано|Обновлено)"

RE_READING = re.compile(r"(?m)^\*\*Время чтения:\*\*\s*(\d+)")
RE_UPDATED = re.compile(rf"(?m)^\*\*({LABELS}):\*\*\s*(\d{{2}})\.(\d{{2}})\.(\d{{4}})")
# Тот же блок в одну строку: *11 мин. · Обновлено 25.08.2026*
RE_ONELINE = re.compile(
    rf"(?m)^\*(?:(\d+) мин\. · )?({LABELS}) (\d{{2}})\.(\d{{2}})\.(\d{{4}})\*"
)
# ...и он же таблицей: время чтения и дата в двух колонках
RE_TABLE = re.compile(
    rf"(?m)^<table><tr>"
    rf"(?:<td><b>Время чтения:</b> (\d+) мин\.</td>)?"
    rf"<td><b>({LABELS}):</b> (\d{{2}})\.(\d{{2}})\.(\d{{4}})</td>"
    rf"</tr></table>"
)


# У тестов на проверку знаний вместо времени чтения — время прохождения
# (Катя, 14.09.2026): <b>Время прохождения:</b> 30 мин. | не ограничено
RE_TEST = re.compile(
    r"(?m)^<table><tr><td><b>Время прохождения:</b> (.+?)</td></tr></table>"
)


def extract_meta(md_path: Path) -> dict:
    """Служебные строки под заголовком: время чтения и дата обновления.
    Их ведет .scripts/update-meta.py."""
    try:
        text = md_path.read_text(encoding="utf-8")
    except OSError:
        return {}

    meta: dict = {}

    m = RE_TEST.search(text)
    if m:
        mins = re.match(r"(\d+) мин", m.group(1))
        # None — время прохождения не ограничено
        meta["test_time"] = int(mins.group(1)) if mins else None

    one = RE_ONELINE.search(text) or RE_TABLE.search(text)
    if one:
        mins, label, d, mo, y = one.groups()
        meta["updated_at"] = f"{y}-{mo}-{d}"
        meta["date_kind"] = "created" if label == "Создано" else "updated"
        if mins:
            meta["reading_time"] = int(mins)
        return meta

    m = RE_UPDATED.search(text)
    if m:
        label, d, mo, y = m.groups()
        meta["updated_at"] = f"{y}-{mo}-{d}"
        meta["date_kind"] = "created" if label == "Создано" else "updated"
    m = RE_READING.search(text)
    if m:
        meta["reading_time"] = int(m.group(1))
    return meta


def collect_borrowed() -> dict[str, list[dict]]:
    """Статьи, показываемые не только в своем разделе.

    В .order раздела можно указать путь к статье из другого раздела —
    строкой со слэшем, например "../Сообщения/Чаты клиента". Файл при этом
    остается один: копия неизбежно разошлась бы с оригиналом при первой
    же правке."""
    borrowed: dict[str, list[dict]] = {}
    for root in CONTENT_ROOTS:
        for order_file in sorted((ROOT / root).rglob(".order"), key=Path.as_posix):
            section = order_file.parent
            names = read_order(section)
            for pos, name in enumerate(names):
                if "/" not in name:
                    continue
                target = (section / name).resolve()
                if not target.is_dir():
                    print(f"  .order: не найден материал {name} ({section})")
                    continue
                key = target.relative_to(ROOT).as_posix()
                borrowed.setdefault(key, []).append(
                    {"path": section.relative_to(ROOT).as_posix(), "order": pos}
                )
    return borrowed


def validate_index(index: dict) -> None:
    """Проверяем структуру до чтения дат, истории и путей из прежнего индекса."""
    def objects(value, path):
        if not isinstance(value, list):
            raise ValueError(f"{path} — нужен список")
        for i, item in enumerate(value):
            if not isinstance(item, dict):
                raise ValueError(f"{path}[{i}] — нужен объект")
            yield item, f"{path}[{i}]"

    def strings(item, path, *keys):
        for key in keys:
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError(f"{path}.{key} — нужна непустая строка")

    def check_order(item, path):
        if type(item.get("order")) is not int or item["order"] < 0:
            raise ValueError(f"{path}.order — нужно неотрицательное целое число")

    def check_date(item, path, key, parser):
        strings(item, path, key)
        try:
            parser(item[key])
        except ValueError as exc:
            raise ValueError(f"{path}.{key} — неверная дата") from exc

    def sections(nodes, path):
        for node, location in objects(nodes, path):
            strings(node, location, "path", "name")
            check_order(node, location)
            for key in ("id", "uuid"):
                if node.get(key) is not None:
                    strings(node, location, key)
            if "sections" in node:
                sections(node["sections"], location + ".sections")

    if not isinstance(index, dict):
        raise ValueError("в корне нужен объект JSON")
    for item, path in objects(index.get("materials"), "materials"):
        strings(item, path, "path", "file", "type", "id", "sha", "title")
        check_order(item, path)
        for key in ("added_at", "updated_at"):
            check_date(item, path, key, datetime.fromisoformat)
        for entry, location in objects(item.get("history", []), path + ".history"):
            check_date(entry, location, "date", date.fromisoformat)
            if entry.get("kind") not in ("created", "updated"):
                raise ValueError(f"{location}.kind — ожидается created или updated")
        for link, location in objects(item.get("also_in", []), path + ".also_in"):
            strings(link, location, "path")
            check_order(link, location)
    if type(index.get("count")) is not int or index["count"] != len(index["materials"]):
        raise ValueError("count — должно совпадать с количеством материалов")
    if not isinstance(index.get("sections"), dict):
        raise ValueError("sections — нужен объект")
    for root, nodes in index["sections"].items():
        sections(nodes, f"sections.{root}")
    for redirect, path in objects(index.get("redirects", []), "redirects"):
        strings(redirect, path, "from", "to")


def read_index() -> dict:
    index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    validate_index(index)
    return index


def cached_added_dates(materials: list[dict]) -> dict:
    """Даты появления материалов из прежнего index.json.

    Дата появления у пути не меняется, а git log --follow по каждому из
    ~450 материалов — это 5–8 минут на каждый коммит (хук pre-commit).
    Берём готовое значение, если оно с временем и поясом: от git или,
    для материала, который добавляется текущим коммитом, — текущее время
    (см. «or now_iso()» ниже). Старые даты-заглушки вида ГГГГ-ММ-ДД
    пересчитываются."""
    dates = {}
    for m in materials:
        if isinstance(m.get("added_at"), str) and "T" in m["added_at"]:
            dates[m["path"]] = m["added_at"]
            # Запасной ключ — id в своем корне (он уникален, см. проверку
            # дублей): при переносе в другую папку путь меняется, а git
            # в хуке pre-commit новый путь еще не знает, и дата сбросилась
            # бы на текущую — материал попал бы в «Что нового» (16.10.2026)
            if m.get("type") and m.get("id"):
                dates[(m["type"], m["id"])] = m["added_at"]
    return dates


def cached_histories(materials: list[dict]) -> dict:
    """История дат материалов из прежнего index.json (поле history).

    Для «Что нового» сайту нужна не только последняя дата из шапки, но и
    прежние: материал, обновленный 27.10 и 29.10, должен остаться и в ленте
    за 27.10 (Катя, 29.10.2026). Историю копим от генерации к генерации, как
    и added_at; начальное заполнение — .scripts/backfill-history.py по git."""
    hist = {}
    for m in materials:
        if isinstance(m.get("history"), list):
            hist[m["path"]] = m["history"]
            if m.get("type") and m.get("id"):
                hist[(m["type"], m["id"])] = m["history"]
    return hist


def merge_history(old: list[dict] | None, date: str, kind: str) -> list[dict]:
    """Добавить текущую дату из шапки к истории материала.

    Одна запись на дату (вид — последний). Если дату в шапке вернули назад
    (исправление ошибочно сдвинутой даты), более поздние записи отбрасываем:
    правка, которую отменили, в ленте показываться не должна."""
    day = date[:10]
    entries = {e["date"]: e["kind"] for e in (old or []) if e.get("date")}
    entries = {d: k for d, k in entries.items() if d <= day}
    entries[day] = kind
    return [{"date": d, "kind": entries[d]} for d in sorted(entries)]


def cached_updated(materials: list[dict]) -> dict:
    """updated_at материалов из прежнего index.json – для материалов без даты
    в шапке (тесты с .nometa): при KEEP_DATES=1 их дата не должна сдвигаться
    от служебной правки (Катя, 06.11.2026: тесты попали в «Что нового»
    после замены WhatsApp на MAX)."""
    res = {}
    for m in materials:
        if m.get("updated_at"):
            res[m["path"]] = m["updated_at"]
            if m.get("type") and m.get("id"):
                res[(m["type"], m["id"])] = m["updated_at"]
                # Дата технического коммита может отличаться от даты материала.
                # Сохраняем её для той же версии теста даже без KEEP_DATES.
                res[(m["type"], m["id"], m.get("sha"))] = m["updated_at"]
    return res


def collect_materials(previous: list[dict]) -> list[dict]:
    borrowed = collect_borrowed()
    cached = cached_added_dates(previous)
    histories = cached_histories(previous)
    prev_updated = cached_updated(previous)
    keep_dates = os.environ.get("KEEP_DATES") == "1"
    materials: list[dict] = []

    for root in CONTENT_ROOTS:
        root_path = ROOT / root
        if not root_path.exists():
            continue

        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [d for d in dirnames if d not in ("attachments", ".git")]
            p = Path(dirpath)
            rel = p.relative_to(ROOT).as_posix()
            if rel in CONTENT_ROOTS:
                continue

            article_mds = [
                f for f in filenames if f.endswith(".md") and f != "README.md"
            ]
            if not article_mds:
                continue

            main_file = pick_main_file(article_mds)
            md_path = p / main_file
            title = extract_title(md_path, p.name)
            meta = extract_meta(md_path)

            # Дату берем из строки "**Обновлено:**" в самой статье: ее ведет
            # .scripts/update-meta.py и не поднимает на служебных правках,
            # тогда как git любую правку файла считает изменением
            sha = blob_sha(md_path)
            updated_at = meta.get("updated_at")
            if not updated_at and (keep_dates or (
                    any((parent / ".nometa").exists() for parent in md_path.parents)
                    and prev_updated.get((root, main_file[:-3], sha)))):
                # мелкая правка материала без даты в шапке – дату не двигаем
                updated_at = prev_updated.get(rel) or prev_updated.get((root, main_file[:-3]))
            if not updated_at:
                if is_dirty(rel):
                    updated_at = now_iso()
                else:
                    updated_at = git_last_commit_date(rel) or fs_mtime_iso(p)

            # Порядок статей внутри раздела задается тем же .order, что и
            # порядок самих разделов. Неперечисленные идут после
            siblings = read_order(p.parent)
            order = siblings.index(p.name) if p.name in siblings else len(siblings)

            material = {
                "path": rel,
                # Имя md-файла статьи и его blob hash — чтобы сайт обходился
                # одним index.json и не ходил за деревом репозитория в GitHub
                # API (пожелание разработчика, 11.09.2026). Из имени файла без
                # .md сайт делает адрес страницы, поэтому здесь тот же файл,
                # из которого взят title
                "file": main_file,
                # Идентификатор материала для адреса — имя файла без .md;
                # у разделов он лежит в .order строкой "# id: …"
                "id": main_file[:-3],
                "sha": sha,
                "title": title,
                "type": root,
                "order": order,
                # Дата из самой статьи — ее и показываем. У перенесенных
                # со старой базы она сайтовая, пока мы текст не правили
                "updated_at": updated_at,
                # created — материал с момента создания не правили
                "date_kind": meta.get("date_kind", "updated"),
                # Когда материал появился у нас — по ней порядок в индексе
                "added_at": cached.get(rel)
                or cached.get((root, main_file[:-3]))
                or git_added_date(md_path.relative_to(ROOT).as_posix())
                # Материал добавляется этим самым коммитом (хук pre-commit),
                # git его еще не знает — берем текущее время с поясом: оно
                # совпадет с датой коммита, а формат будет как у остальных
                # (раньше здесь стояла дата из статьи без времени)
                or now_iso(),
            }
            # Все даты из шапки, которые материал имел на сайте: created — первая
            # («Создано»), updated — каждое значимое обновление («Обновлено»)
            material["history"] = merge_history(
                histories.get(rel) or histories.get((root, main_file[:-3])),
                updated_at,
                material["date_kind"],
            )
            if meta.get("reading_time"):
                material["reading_time"] = meta["reading_time"]
            if "test_time" in meta:
                # тест: минуты на прохождение, null — не ограничено
                material["test_time"] = meta["test_time"]
            if p.name in read_hidden(p.parent):
                material["hidden"] = True
            if rel in borrowed:
                material["also_in"] = borrowed[rel]
            materials.append(material)

    # Сначала по пути, затем — устойчивой сортировкой — по дате появления
    # в репозитории (свежие вверху). Материалы с одинаковой датой остаются
    # упорядоченными по пути, поэтому порядок не «прыгает» между генерациями.
    materials.sort(key=lambda m: m["path"])
    materials.sort(key=lambda m: sort_ts(m["added_at"]), reverse=True)
    return materials


def find_duplicate_ids(materials: list[dict]) -> list[str]:
    """Повторы id внутри одного корня.

    Сайт находит перенесенный материал по последней части старого адреса
    (README-site.md, п. 6), поэтому id материала обязан быть уникальным во
    всем корне (articles, tips, lessons), а не только внутри раздела."""
    seen: dict[tuple[str, str], str] = {}
    problems = []
    for m in materials:
        key = (m["type"], m["id"])
        if key in seen:
            problems.append(f"{m['type']}/{m['id']}: {seen[key]} и {m['path']}")
        else:
            seen[key] = m["path"]
    return problems


def read_redirects(materials: list[dict]) -> list[dict]:
    """Строки "корень/старый-id -> корень/новый-id" из redirects.txt.

    Цель должна быть действующим материалом, а старый адрес — не совпадать
    с действующим, иначе перенаправление перекрыло бы живую страницу.
    Ошибочные строки пропускаем с предупреждением, коммит не останавливаем."""
    path = ROOT / "redirects.txt"
    if not path.exists():
        return []
    current = {f"{m['type']}/{m['id']}" for m in materials}
    result = []
    for num, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("->")]
        if len(parts) != 2 or not all("/" in p for p in parts):
            print(f"redirects.txt:{num}: не разобрана строка «{line}»", file=sys.stderr)
            continue
        src, dst = parts
        if dst not in current:
            print(f"redirects.txt:{num}: нет материала {dst}", file=sys.stderr)
            continue
        if src in current:
            print(f"redirects.txt:{num}: {src} — действующий материал", file=sys.stderr)
            continue
        result.append({"from": src, "to": dst})
    return result


def check_index(index: dict, old: dict) -> int:
    """Сверка собранного индекса с файлом — без записи.

    `generated_at` исключаем: он меняется при каждом запуске и к содержимому
    отношения не имеет."""
    if same_content(old, index):
        print(f"{INDEX_PATH.name} актуален ({index['count']} материалов)")
        return 0

    print(
        f"{INDEX_PATH.name} устарел — запустите .scripts/generate-index.py",
        file=sys.stderr,
    )
    old_m = {m["path"]: m for m in old.get("materials", [])}
    new_m = {m["path"]: m for m in index["materials"]}
    for path in sorted(new_m.keys() - old_m.keys()):
        print(f"  добавлен: {path}", file=sys.stderr)
    for path in sorted(old_m.keys() - new_m.keys()):
        print(f"  удалён: {path}", file=sys.stderr)
    for path in sorted(new_m.keys() & old_m.keys()):
        if new_m[path] != old_m[path]:
            print(f"  изменён: {path}", file=sys.stderr)
    if old.get("sections") != index["sections"]:
        print("  изменилось дерево разделов", file=sys.stderr)
    if old.get("redirects") != index["redirects"]:
        print("  изменились redirects", file=sys.stderr)
    return 1


def same_content(old: dict, new: dict) -> bool:
    """Совпадает ли содержимое индекса — без учёта времени сборки."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    left = dict(old)
    right = dict(new)
    left.pop("generated_at", None)
    right.pop("generated_at", None)
    return left == right


def main() -> int:
    try:
        old = read_index()
    except FileNotFoundError:
        if "--check" in sys.argv:
            print(f"{INDEX_PATH.name} отсутствует — запустите .scripts/generate-index.py", file=sys.stderr)
            return 1
        old = None
    except (OSError, ValueError, RecursionError) as exc:
        print(f"{INDEX_PATH.name} не читается ({exc}). Исправьте файл или восстановите его из Git.",
              file=sys.stderr)
        return 1
    materials = collect_materials(old["materials"] if old is not None else [])
    duplicates = find_duplicate_ids(materials)
    if duplicates:
        print("Повторяются id материалов (имена md-файлов):", file=sys.stderr)
        for d in duplicates:
            print(f"  {d}", file=sys.stderr)
        return 1
    index = {
        "generated_at": now_iso(),
        "count": len(materials),
        "sections": {root: collect_sections(ROOT / root) for root in CONTENT_ROOTS},
        "materials": materials,
        # Старые адреса материалов, у которых сменился id или корень
        # (README-site.md, п. 6); источник — redirects.txt
        "redirects": read_redirects(materials),
    }
    try:
        validate_index(index)
    except ValueError as exc:
        print(f"Не удалось собрать {INDEX_PATH.name} ({exc}).", file=sys.stderr)
        return 1
    if "--check" in sys.argv:
        return check_index(index, old)
    if old is not None and same_content(old, index):
        # Только время сборки и отличалось — файл не переписываем,
        # чтобы не создавать пустой дифф на каждом запуске
        print(f"{INDEX_PATH.name} не изменился ({len(materials)} материалов)")
        return 0
    INDEX_PATH.write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {INDEX_PATH.relative_to(ROOT)} ({len(materials)} materials)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
