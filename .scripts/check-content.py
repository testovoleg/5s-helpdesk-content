#!/usr/bin/env python3
"""Проверка материалов базы знаний без правок.

Что проверяется:
  * относительные ссылки и якоря, картинки и вложения;
  * разделы «См. также» (только советы) и «Материалы для изучения» (только статьи и уроки, без пересечений);
  * цели строк в .order;
  * пути в .unpublished;
  * повторы id материалов;
  * адреса в строках «Опубликовано»;
  * актуальность index.json.

Ошибки дают код возврата 1. Предупреждения, в том числе об отслеживаемых
вложениях без ссылок, выводятся при каждом запуске.

    python3 .scripts/check-content.py                 # проверка
    python3 .scripts/check-content.py --stats         # статистика ссылок и вложений, включая локальные
    python3 .scripts/check-content.py --see-also      # подбор советов для «См. также»
    python3 .scripts/check-content.py --see-also текст  # фильтр по пути или заголовку
"""

from __future__ import annotations

import math
import os
import re
import runpy
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
CONTENT_ROOTS = ("articles", "tips", "lessons")

SKIP_PREFIXES = ("http://", "https://", "//", "mailto:", "tel:", "data:", "ftp://")
CALLOUTS = {"note", "tip", "important", "warning", "caution"}

# Ссылка на сайт базы знаний в тексте: по правилам должна быть относительной
SITE_HOST = "kb.5systems.ru"


def setup_streams() -> None:
    # На Windows консоль по умолчанию cp1251 и падает на кириллице
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def run_git(*args: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
    except (OSError, subprocess.CalledProcessError):
        return None


def mask_code(text: str) -> str:
    """Заменить код пробелами, сохранив переносы строк: ссылки в примерах
    кода проверять не нужно, а номера строк должны остаться прежними."""

    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    text = re.sub(
        r"(?ms)^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[^\n]*$", blank, text
    )
    return re.sub(r"`[^`\n]*`", blank, text)


def _close_bracket(text: str, start: int) -> int | None:
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "\\":
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i
        elif ch == "\n" and depth == 0:
            return None
    return None


def _parse_destination(text: str, open_paren: int) -> tuple[str | None, int]:
    """Адрес внутри (...) с учётом вложенных скобок — они встречаются
    в именах папок, например «Ошибка авторизации код 9 (…)»."""
    depth = 1
    i = open_paren + 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "\n":
            return None, i
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    else:
        return None, i

    inner = text[open_paren + 1 : i].strip()
    if not inner:
        return "", i + 1
    if inner.startswith("<") and ">" in inner:
        return inner[1 : inner.index(">")], i + 1
    return inner.split()[0], i + 1


def iter_links(text: str) -> list[tuple[int, str, bool]]:
    """Ссылки и картинки: (номер строки, адрес, это картинка).

    Картинки разбираем отдельным проходом: постер видео оформлен вложенной
    ссылкой `[![подпись](постер.png)](ролик.mp4)`, и разбор «снаружи внутрь»
    пропустил бы картинку."""
    images: list[tuple[int, str, bool]] = []
    i = 0
    while i < len(text):
        if text[i] == "!" and i + 1 < len(text) and text[i + 1] == "[":
            close = _close_bracket(text, i + 1)
            if close is not None and close + 1 < len(text) and text[close + 1] == "(":
                url, end = _parse_destination(text, close + 1)
                if url is not None:
                    images.append((text.count("\n", 0, i) + 1, url, True))
                    i = end
                    continue
        i += 1

    links: list[tuple[int, str, bool]] = []
    i = 0
    while i < len(text):
        if text[i] == "[" and (i == 0 or text[i - 1] != "!"):
            close = _close_bracket(text, i)
            if close is not None and close + 1 < len(text) and text[close + 1] == "(":
                url, end = _parse_destination(text, close + 1)
                if url is not None:
                    links.append((text.count("\n", 0, i) + 1, url, False))
                    i = end
                    continue
        i += 1
    return images + links


def slug(heading: str) -> str:
    """Якорь заголовка по правилам GitHub: пунктуация убирается, каждый
    пробел становится дефисом (два пробела — два дефиса)."""
    value = heading.strip().lower()
    value = re.sub(r"[^\w\- ]", "", value, flags=re.UNICODE)
    return value.replace(" ", "-")


def anchors(text: str) -> set[str]:
    """Якоря файла: заголовки и явные `<a id="…">`.

    Повторяющийся заголовок получает суффикс, как на GitHub: второй —
    `-1`, третий — `-2`; на такие якоря ссылается «Содержание»."""
    found: set[str] = set()
    seen: dict[str, int] = {}
    for line in text.splitlines():
        match = re.match(r"^#{1,6}\s+(.*)$", line)
        if not match:
            continue
        base = slug(match.group(1))
        if base in seen:
            seen[base] += 1
            found.add(f"{base}-{seen[base]}")
        else:
            seen[base] = 0
            found.add(base)
    found |= set(re.findall(r'<a\s+(?:id|name)="([^"]+)"', text))
    return found


def material_dirs():
    """Папки материалов: в них есть .md, кроме README."""
    for root in CONTENT_ROOTS:
        root_path = ROOT / root
        if not root_path.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [d for d in dirnames if d not in ("attachments", ".git")]
            mds = [
                f for f in filenames if f.endswith(".md") and f != "README.md"
            ]
            if not mds:
                continue
            yield Path(dirpath), mds


def check_links(
    md: Path, referenced: set[Path], errors: list[str], warnings: list[str]
) -> dict:
    """Ссылки и картинки одного материала."""
    stats = {"folder_links": 0, "site_links": 0}
    try:
        text = md.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"{md.relative_to(ROOT)}: не читается ({exc})")
        return stats

    masked = mask_code(text)
    own = anchors(text)
    base = md.parent
    rel_md = md.relative_to(ROOT).as_posix()

    links = list(iter_links(masked))
    # HTML-ссылки и картинки
    for match in re.finditer(r'(?:src|href)="([^"]+)"', masked):
        links.append((masked.count("\n", 0, match.start()) + 1, match.group(1), match.group(0).startswith("src=")))

    for line, url, is_image in links:
        url = url.strip()
        if not url or url.startswith("#"):
            if url.startswith("#") and len(url) > 1:
                if unquote(url[1:]) not in own:
                    errors.append(f"{rel_md}:{line}: нет якоря {url}")
            continue
        if url.startswith(SKIP_PREFIXES):
            if SITE_HOST in url and not is_image:
                source_line = text.splitlines()[line - 1] if line <= len(text.splitlines()) else ""
                if "Опубликовано" not in source_line:
                    stats["site_links"] += 1
            continue

        path_part, _, fragment = url.partition("#")
        target = (base / unquote(path_part))
        try:
            target.resolve().relative_to(ROOT)
        except ValueError:
            errors.append(f"{rel_md}:{line}: ссылка выходит за пределы репозитория: {url}")
            continue

        if path_part.endswith("/"):
            stats["folder_links"] += 1
            if not target.is_dir():
                errors.append(f"{rel_md}:{line}: нет раздела {path_part}")
            continue

        if not target.exists():
            kind = "картинка" if is_image else "ссылка"
            errors.append(f"{rel_md}:{line}: {kind} ведёт в никуда: {path_part}")
            continue

        referenced.add(target.resolve())

        if is_image and target.is_dir():
            errors.append(f"{rel_md}:{line}: картинка указывает на папку: {path_part}")
            continue

        if fragment and target.is_file():
            try:
                target_text = target.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if unquote(fragment) not in anchors(target_text):
                errors.append(
                    f"{rel_md}:{line}: нет якоря #{unquote(fragment)} "
                    f"в {target.relative_to(ROOT).as_posix()}"
                )
    return stats


SEE_ALSO_SECTION = "См. также"
STUDY_MATERIALS_SECTION = "Материалы для изучения"


def split_h2_sections(masked_text: str) -> dict[str, tuple[int, str]]:
    """Разбить замаскированный markdown по заголовкам H2: {заголовок: (первая_строка, текст)}."""
    sections: dict[str, list[str]] = {}
    starts: dict[str, int] = {}
    current: str | None = None
    for idx, line in enumerate(masked_text.splitlines(), 1):
        match = re.match(r"^##\s+(.*)$", line)
        if match:
            current = match.group(1).strip()
            sections.setdefault(current, [])
            starts.setdefault(current, idx + 1)
        elif current is not None:
            sections[current].append(line)
    return {name: (starts[name], "\n".join(lines)) for name, lines in sections.items()}


def _section_internal_links(
    md: Path, start_line: int, body: str
) -> list[tuple[int, Path]]:
    """Относительные ссылки на файлы внутри репозитория из текста раздела."""
    results: list[tuple[int, Path]] = []
    root_resolved = ROOT.resolve()
    raw_links = list(iter_links(body))
    for match in re.finditer(r'href="([^"]+)"', body):
        raw_links.append((body.count("\n", 0, match.start()) + 1, match.group(1), False))
    for rel_line, url, is_image in raw_links:
        url = url.strip()
        if is_image or not url or url.startswith("#") or url.startswith(SKIP_PREFIXES):
            continue
        path_part = url.partition("#")[0]
        if not path_part or path_part.endswith("/"):
            continue
        target = (md.parent / unquote(path_part)).resolve()
        try:
            target.relative_to(root_resolved)
        except ValueError:
            continue
        if target.exists():
            results.append((start_line + rel_line - 1, target))
    return results


def check_tip_sections(md: Path, errors: list[str]) -> set[Path]:
    """Проверить в совете разделение «См. также» (tips) и «Материалы для изучения» (articles/lessons)."""
    root_resolved = ROOT.resolve()
    rel_parts = md.resolve().relative_to(root_resolved).parts
    if rel_parts[0] != "tips":
        return set()
    try:
        text = md.read_text(encoding="utf-8")
    except OSError:
        return set()

    rel_md = md.resolve().relative_to(root_resolved).as_posix()
    sections = split_h2_sections(mask_code(text))

    see_targets: set[Path] = set()
    if SEE_ALSO_SECTION in sections:
        start_line, body = sections[SEE_ALSO_SECTION]
        for line, target in _section_internal_links(md, start_line, body):
            target_rel = target.relative_to(root_resolved).as_posix()
            top = target.relative_to(root_resolved).parts[0]
            if target == md.resolve():
                errors.append(
                    f"{rel_md}:{line}: в «{SEE_ALSO_SECTION}» ссылка на самого себя"
                )
                continue
            see_targets.add(target)
            if top != "tips":
                errors.append(
                    f"{rel_md}:{line}: в «{SEE_ALSO_SECTION}» должны быть только советы (tips/), "
                    f"найдена ссылка на {target_rel}"
                )

    mat_targets: set[Path] = set()
    if STUDY_MATERIALS_SECTION in sections:
        start_line, body = sections[STUDY_MATERIALS_SECTION]
        for line, target in _section_internal_links(md, start_line, body):
            target_rel = target.relative_to(root_resolved).as_posix()
            top = target.relative_to(root_resolved).parts[0]
            mat_targets.add(target)
            if top not in ("articles", "lessons"):
                errors.append(
                    f"{rel_md}:{line}: в «{STUDY_MATERIALS_SECTION}» должны быть только статьи "
                    f"и уроки (articles/ или lessons/), найдена ссылка на {target_rel}"
                )

    for overlap in sorted(see_targets & mat_targets):
        overlap_rel = overlap.relative_to(root_resolved).as_posix()
        errors.append(
            f"{rel_md}: материал {overlap_rel} указан и в «{SEE_ALSO_SECTION}», "
            "и в «Материалах для изучения»"
        )

    return see_targets


def load_unpublished_dirs() -> set[Path]:
    path = ROOT / ".unpublished"
    if not path.exists():
        return set()
    dirs: set[Path] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        name = raw.strip()
        if name and not name.startswith("#"):
            dirs.add((ROOT / name).resolve())
    return dirs


def load_see_also_exclusions(
    materials: list[tuple[Path, list[str]]], warnings: list[str],
) -> set[tuple[Path, Path]]:
    """Развернуть каждую проверенную пару в два направления подбора."""
    path = ROOT / ".see-also-exclusions"
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return set()
    except (OSError, UnicodeError) as exc:
        warnings.append(f"{path.name}: не удалось прочитать исключения: {exc}")
        return set()

    tips = {}
    for folder, mds in materials:
        if folder.relative_to(ROOT).parts[0] == "tips":
            main = "ARTICLE.md" if "ARTICLE.md" in mds else min(mds)
            tips[Path(main).stem] = folder / main

    pairs: set[tuple[Path, Path]] = set()
    for num, raw in enumerate(lines, 1):
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        ids = [part.strip() for part in line.split("|")]
        where = f"{path.name}:{num}"
        if len(ids) != 2 or not all(ids) or ids[0] == ids[1]:
            warnings.append(f"{where}: укажите два разных id советов через |")
            continue
        missing = [tip_id for tip_id in ids if tip_id not in tips]
        if missing:
            warnings.append(f"{where}: неизвестные id советов: {', '.join(missing)}")
            continue
        a, b = (tips[tip_id].resolve() for tip_id in ids)
        if (a, b) in pairs:
            warnings.append(f"{where}: пара уже есть в списке исключений")
            continue
        pairs.update(((a, b), (b, a)))
    return pairs


def _collect_tip_graph(
    materials: list[tuple[Path, list[str]]],
) -> tuple[dict[Path, dict], Counter[Path], Counter[str]]:
    """Собрать граф ссылок и тегов всех советов для подбора «См. также»."""
    root_resolved = ROOT.resolve()
    unpublished = load_unpublished_dirs()
    tips: dict[Path, dict] = {}

    for folder, mds in materials:
        rel_parts = folder.resolve().relative_to(root_resolved).parts
        if rel_parts[0] != "tips":
            continue
        main_file = "ARTICLE.md" if "ARTICLE.md" in mds else sorted(mds)[0]
        md = (folder / main_file).resolve()
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            continue
        masked = mask_code(text)
        sections = split_h2_sections(masked)
        title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), folder.name)

        see: set[Path] = set()
        if SEE_ALSO_SECTION in sections:
            start_line, body = sections[SEE_ALSO_SECTION]
            see = {t for _, t in _section_internal_links(md, start_line, body) if t != md}

        all_refs = {
            t
            for _, t in _section_internal_links(md, 1, masked)
            if t.is_file() and t != md
        }
        tags_raw = sections.get("Теги", (1, ""))[1]
        tags = {tag.strip().lower() for tag in tags_raw.split(",") if tag.strip()}

        tips[md] = {
            "folder": folder.relative_to(root_resolved).as_posix(),
            "path": md.relative_to(root_resolved).as_posix(),
            "title": title,
            "is_unpublished": folder.resolve() in unpublished,
            "see": see,
            "refs": all_refs - see,
            "tags": tags,
        }

    ref_df = Counter(ref for info in tips.values() for ref in info["refs"])
    tag_df = Counter(tag for info in tips.values() for tag in info["tags"])
    return tips, ref_df, tag_df


def _score_tip_pair(
    target_path: Path,
    target_info: dict,
    cand_path: Path,
    cand_info: dict,
    total: int,
    ref_df: Counter[Path],
    tag_df: Counter[str],
) -> tuple[float, list[str]]:
    """Оценить, насколько cand подходит для добавления в «См. также» совета target."""
    score = 0.0
    reasons: list[str] = []
    if target_path in cand_info["see"]:
        score += 5.0
        reasons.append("обратная ссылка")

    for ref in target_info["refs"] & cand_info["refs"]:
        weight = math.log(total / max(1, ref_df[ref]))
        if weight >= 1.5:
            score += weight
            reasons.append(f"общая ссылка: {ref.stem}")

    for tag in target_info["tags"] & cand_info["tags"]:
        weight = math.log(total / max(1, tag_df[tag]))
        if weight >= 2.0:
            score += weight * 0.7
            reasons.append(f"тег «{tag}»")

    return score, reasons


def find_see_also_candidates(
    materials: list[tuple[Path, list[str]]],
    *,
    exclusions: set[tuple[Path, Path]] | None = None,
    only_missing: bool = True,
    min_score: float = 8.0,
    target_filter: str | None = None,
    limit: int = 3,
) -> list[tuple[str, str, list[tuple[float, str, list[str]]]]]:
    """Подобрать подходящие советы для «См. также» по обратным ссылкам, общим статьям и тегам."""
    if exclusions is None:
        exclusions = load_see_also_exclusions(materials, [])
    tips, ref_df, tag_df = _collect_tip_graph(materials)
    total = len(tips)
    if total < 2:
        return []

    results: list[tuple[str, str, list[tuple[float, str, list[str]]]]] = []
    for md_path, info in sorted(tips.items(), key=lambda item: item[1]["path"]):
        if target_filter:
            needle = target_filter.lower()
            if needle not in info["path"].lower() and needle not in info["title"].lower():
                continue
        if only_missing and info["see"]:
            continue

        scored: list[tuple[float, str, list[str]]] = []
        for other_path, other in tips.items():
            if md_path == other_path or other_path in info["see"]:
                continue
            if (md_path, other_path) in exclusions:
                continue
            if not info["is_unpublished"] and other["is_unpublished"]:
                continue

            score, reasons = _score_tip_pair(
                md_path, info, other_path, other, total, ref_df, tag_df
            )
            if score >= min_score:
                scored.append((score, other["title"], reasons))

        if scored:
            scored.sort(key=lambda item: (-item[0], item[1]))
            results.append((info["path"], info["title"], scored[:limit]))

    return results


def detect_new_tips(tips: dict[Path, dict], index: dict | None = None) -> set[Path]:
    """Определить новые советы: добавленные локально, отсутствующие в origin/master или за 3 дня."""
    root_resolved = ROOT.resolve()
    new_paths: set[Path] = set()

    # 1. Локально добавленные / неотслеживаемые в git
    status_out = run_git("-c", "core.quotepath=false", "status", "--porcelain", "--", "tips")
    if status_out:
        for line in status_out.splitlines():
            if len(line) < 4:
                continue
            code = line[:2]
            rel = line[3:].strip().strip('"')
            if ("A" in code or "?" in code) and rel.endswith(".md"):
                new_paths.add((root_resolved / rel).resolve())

    # 2. Советы текущей ветки, которых ещё нет в origin/master
    master_out = run_git("-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", "origin/master", "tips")
    if master_out is not None:
        master_files = {ln.strip() for ln in master_out.splitlines() if ln.strip()}
        for md_path, info in tips.items():
            if info["path"] not in master_files:
                new_paths.add(md_path)

    # 3. Недавно добавленные в index.json (последние 3 дня)
    if index:
        cutoff = (date.today() - timedelta(days=3)).isoformat()
        added_by_folder = {
            m.get("path"): m.get("added_at", "")
            for m in index.get("materials", [])
            if m.get("added_at")
        }
        for md_path, info in tips.items():
            if added_by_folder.get(info["folder"], "")[:10] >= cutoff:
                new_paths.add(md_path)

    return new_paths & set(tips)


def find_reverse_see_also_for_new_tips(
    materials: list[tuple[Path, list[str]]],
    index: dict | None = None,
    *,
    exclusions: set[tuple[Path, Path]] | None = None,
    new_tip_paths: set[Path] | None = None,
    target_filter: str | None = None,
    min_score: float = 7.5,
    limit: int = 5,
) -> list[tuple[str, str, list[tuple[float, str, str, list[str]]]]]:
    """Проверить, не подходят ли новые (или выбранные) советы в «См. также» уже существующих."""
    if exclusions is None:
        exclusions = load_see_also_exclusions(materials, [])
    tips, ref_df, tag_df = _collect_tip_graph(materials)
    total = len(tips)
    if total < 2:
        return []

    if target_filter:
        needle = target_filter.lower()
        selected = {
            p
            for p, info in tips.items()
            if needle in info["path"].lower() or needle in info["title"].lower()
        }
    elif new_tip_paths is not None:
        selected = {p.resolve() for p in new_tip_paths} & set(tips)
    else:
        selected = detect_new_tips(tips, index)

    results: list[tuple[str, str, list[tuple[float, str, str, list[str]]]]] = []
    for new_path in sorted(selected, key=lambda p: tips[p]["path"]):
        new_info = tips[new_path]
        if new_info["is_unpublished"] and not target_filter:
            continue

        targets: list[tuple[float, str, str, list[str]]] = []
        for existing_path, existing_info in tips.items():
            if existing_path == new_path or new_path in existing_info["see"]:
                continue
            if (existing_path, new_path) in exclusions:
                continue
            if existing_info["is_unpublished"] and not new_info["is_unpublished"]:
                continue

            score, reasons = _score_tip_pair(
                existing_path, existing_info, new_path, new_info, total, ref_df, tag_df
            )
            if score >= min_score:
                targets.append((score, existing_info["title"], existing_info["path"], reasons))

        if targets:
            targets.sort(key=lambda item: (-item[0], item[1]))
            results.append((new_info["path"], new_info["title"], targets[:limit]))

    return results


def check_orders(errors: list[str], warnings: list[str]) -> None:
    for order in ROOT.rglob(".order"):
        if ".git" in order.parts:
            continue
        if order.relative_to(ROOT).parts[0] not in CONTENT_ROOTS:
            continue
        rel = order.relative_to(ROOT).as_posix()
        for num, raw in enumerate(order.read_text(encoding="utf-8").splitlines(), 1):
            name = raw.strip()
            if not name or name.startswith("#"):
                continue
            hidden = name.startswith("-") and not name.startswith("- ")
            if hidden:
                name = name[1:].strip()
            target = order.parent / name
            if target.exists():
                continue
            message = f"{rel}:{num}: нет цели «{name}»"
            # В уроках .order — ещё и план переноса: отсутствующий урок нормален
            if order.relative_to(ROOT).parts[0] == "lessons":
                warnings.append(message)
            else:
                errors.append(message)


def check_unpublished(errors: list[str]) -> None:
    path = ROOT / ".unpublished"
    if not path.exists():
        return
    for num, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        name = raw.strip()
        if not name or name.startswith("#"):
            continue
        if not (ROOT / name).is_dir():
            errors.append(f".unpublished:{num}: нет папки «{name}»")


def check_duplicate_ids(errors: list[str]) -> None:
    seen: dict[tuple[str, str], str] = {}
    for folder, mds in material_dirs():
        main = "ARTICLE.md" if "ARTICLE.md" in mds else sorted(mds)[0]
        key = (folder.relative_to(ROOT).parts[0], main[:-3])
        rel = folder.relative_to(ROOT).as_posix()
        if key in seen:
            errors.append(f"повторяется id {key[0]}/{key[1]}: {seen[key]} и {rel}")
        else:
            seen[key] = rel


def section_paths(index: dict) -> dict[str, str]:
    """Путь раздела → цепочка id (для проверки адресов «Опубликовано»)."""

    def walk(nodes: list[dict], prefix: list[str], result: dict[str, str]) -> None:
        for node in nodes:
            chain = prefix + [node.get("id") or ""]
            result[node["path"]] = "/".join(chain)
            if node.get("sections"):
                walk(node["sections"], chain, result)

    result: dict[str, str] = {}
    for root, nodes in index.get("sections", {}).items():
        walk(nodes, [root], result)
    return result


PUBLISHED = re.compile(r"Опубликовано[^\n]*?\((https://kb\.5systems\.ru/[^)\s]+)\)")


def check_published(index: dict, errors: list[str]) -> None:
    chains = section_paths(index)
    for material in index.get("materials", []):
        folder = material["path"]
        chain = chains.get(folder)
        if not chain or "//" in chain:
            continue
        md = ROOT / folder / material["file"]
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            continue
        match = PUBLISHED.search(text)
        if not match:
            continue
        expected = f"/{chain}/{material['id']}"
        actual = urlparse(match.group(1)).path.rstrip("/")
        if actual != expected:
            errors.append(
                f"{folder}: адрес «Опубликовано» {actual} не совпадает с текущим "
                f"{expected}"
            )


def check_index(errors: list[str]) -> None:
    script = ROOT / ".scripts" / "generate-index.py"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    if proc.returncode != 0:
        detail = (proc.stdout + proc.stderr).strip()
        errors.append("index.json: " + detail.replace("\n", "\n  "))


def check_callouts(md: Path, warnings: list[str]) -> int:
    try:
        text = md.read_text(encoding="utf-8")
    except OSError:
        return 0
    count = 0
    for match in re.finditer(r"(?m)^>\s*\[!([A-Za-z]+)\]", text):
        count += 1
        if match.group(1).lower() not in CALLOUTS:
            line = text.count("\n", 0, match.start()) + 1
            warnings.append(
                f"{md.relative_to(ROOT).as_posix()}:{line}: неизвестный тип выноски "
                f"[!{match.group(1)}]"
            )
    return count


def unused_attachments(referenced: set[Path]) -> list[Path]:
    unused = []
    for folder in ROOT.rglob("attachments"):
        if ".git" in folder.parts:
            continue
        if folder.relative_to(ROOT).parts[0] not in CONTENT_ROOTS:
            continue
        for path in folder.rglob("*"):
            if path.is_file() and path.resolve() not in referenced:
                unused.append(path)
    return unused


def print_stats(
    index: dict,
    stats: dict,
    unused: list[Path],
    callouts: int,
) -> None:
    by_type: dict[str, int] = {}
    for material in index.get("materials", []):
        by_type[material["type"]] = by_type.get(material["type"], 0) + 1
    print("Сводка:")
    print(f"  материалов: {index.get('count', 0)} ({', '.join(f'{k} — {v}' for k, v in by_type.items())})")
    print(f"  ссылок на папки разделов: {stats['folder_links']}")
    print(f"  абсолютных ссылок на {SITE_HOST} в тексте: {stats['site_links']}")
    print(f"  блоков-выносок: {callouts}")
    print(f"  вложений без ссылок: {len(unused)}")
    if unused:
        size = sum(p.stat().st_size for p in unused) / 1024 / 1024
        print(f"  их объем: {size:.1f} МБ")


def main() -> int:
    setup_streams()
    errors: list[str] = []
    warnings: list[str] = []

    materials = list(material_dirs())
    referenced: set[Path] = set()
    stats = {"folder_links": 0, "site_links": 0}
    callouts = 0

    for folder, mds in materials:
        main_file = "ARTICLE.md" if "ARTICLE.md" in mds else sorted(mds)[0]
        md = folder / main_file
        found = check_links(md, referenced, errors, warnings)
        check_tip_sections(md, errors)
        stats["folder_links"] += found["folder_links"]
        stats["site_links"] += found["site_links"]
        callouts += check_callouts(md, warnings)

    # Файл заметок «Что нового» тоже содержит ссылки
    notes_dir = ROOT / "whats-new"
    if notes_dir.is_dir():
        for md in notes_dir.glob("*.md"):
            check_links(md, referenced, errors, warnings)

    check_orders(errors, warnings)
    check_unpublished(errors)
    check_duplicate_ids(errors)

    index: dict = {}
    try:
        # Проверяем структуру тем же кодом, что и генератор, до обхода дерева разделов.
        generator = runpy.run_path(str(ROOT / ".scripts" / "generate-index.py"))
        index = generator["read_index"]()
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"index.json не читается ({exc})")
    else:
        check_published(index, errors)
        check_index(errors)

    unused = unused_attachments(referenced)
    tracked = set()
    listing = run_git("ls-files", "-z")
    if listing:
        tracked = {path for path in listing.split("\0") if path}
    untracked_unused = []
    for path in unused:
        rel = path.relative_to(ROOT).as_posix()
        if rel in tracked:
            warnings.append(f"вложение без ссылок: {rel}")
        else:
            untracked_unused.append(path)
    if "--stats" in sys.argv:
        print_stats(index, stats, unused, callouts)
        size = sum(p.stat().st_size for p in untracked_unused) / 1024 / 1024
        print(f"  вложений без ссылок вне git: {len(untracked_unused)} ({size:.1f} МБ)")
        print()

    if "--see-also" in sys.argv:
        exclusions = load_see_also_exclusions(materials, warnings)
        idx = sys.argv.index("--see-also")
        target_filter = (
            sys.argv[idx + 1]
            if idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("-")
            else None
        )
        suggestions = find_see_also_candidates(
            materials, exclusions=exclusions, only_missing=False, min_score=5.5,
            target_filter=target_filter, limit=5,
        )
        print("Кандидаты для «См. также»:")
        if not suggestions:
            print("  подходящих советов не найдено.")
        for tip_path, tip_title, cands in suggestions:
            print(f"  {tip_title} ({tip_path}):")
            for score, cand_title, reasons in cands:
                print(f"    - {cand_title} [{score:.1f}: {', '.join(reasons[:3])}]")
        reverse = find_reverse_see_also_for_new_tips(
            materials, index, exclusions=exclusions, target_filter=target_filter, min_score=5.5, limit=5
        )
        if reverse:
            print("Подходят в «См. также» других советов:")
            for new_path, new_title, targets in reverse:
                print(f"  {new_title} ({new_path}):")
                for score, target_title, _, reasons in targets:
                    print(f"    - {target_title} [{score:.1f}: {', '.join(reasons[:3])}]")
        print()

    print(f"Проверено материалов: {len(materials)}")
    for message in errors:
        print(f"ОШИБКА: {message}")
    for message in warnings:
        print(f"предупреждение: {message}")
    print(f"Итого: ошибок — {len(errors)}, предупреждений — {len(warnings)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
