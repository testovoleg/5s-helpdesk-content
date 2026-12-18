"""Редакторская проверка одного материала без изменения контента."""
import argparse
import difflib
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import unquote

from editorial import ROOT, checks, meta, material, status, pictures, fingerprint, head


def audit(text, tip=False, publish=False):
    errors, notes = [], []
    masked = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m[0]),
                    checks.mask_code(text), flags=re.S)
    sections = checks.split_h2_sections(masked)
    headings = []
    seen = Counter()
    for m in re.finditer(r"^(#{1,6})[ \t]+(.+)$", masked, re.M):
        level, name = len(m[1]), m[2].strip()
        key = checks.slug(name)
        anchor = key + (f"-{seen[key]}" if seen[key] else "")
        seen[key] += 1
        if level > 1 and not name.startswith("*Опубликовано"):
            headings.append((level, name, anchor))
    if tip:
        names = [name for level, name, _ in headings if level == 2]
        base = ["Вопрос", "Ответ"] if "Вопрос" in names else ["Проблема", "Причина", "Решение"]
        tail = ["См. также", "Материалы для изучения", "Похожие вопросы"]
        expected = (["Содержание"] if "Содержание" in names else []) + base + [
            x for x in tail if x in names] + ["Теги"]
        if names != expected:
            for missing in (Counter(expected) - Counter(names)).elements():
                errors.append(f"Добавьте H2 «{missing}»")
            for extra in (Counter(names) - Counter(expected)).elements():
                errors.append(f"Лишний H2 «{extra}»")
            present = [x for x in expected if x in names]
            if sorted(present, key=names.index) != present:
                errors.append("Проверьте порядок H2 — " + " → ".join(present))
        for name in names:
            if not sections.get(name, (0, ""))[1].strip(" \r\n\t-*"):
                errors.append(f"Пустой раздел «{name}»")
        questions = checks.split_h2_sections(text).get("Похожие вопросы", (0, ""))[1]
        items = re.findall(r"^\s*(?:[-*+]|\d+\.)\s+(.+)", questions, re.M)
        if questions and (len(items) < 2 or chr(96) in questions or
                          len(set(q.casefold().strip() for q in items)) < len(items)):
            notes.append("Сверьте список, основной вопрос, повторы и разметку похожих вопросов")
    elif not re.search(r"^\*\*Теги:\*\*[ \t]+\S", masked, re.M):
        errors.append("Нет заполненной строки тегов")
    if "Содержание" in sections:
        toc = sections["Содержание"][1]
        links = re.findall(r"^([ \t]*)(?:[-*+]|\d+\.)\s+\[(.*?)\]\(#([^)]+)\)", toc, re.M)
        levels = sorted(set(len(x.expandtabs(4)) for x, _, _ in links))
        got = [(2+levels.index(len(x.expandtabs(4))), name, unquote(anchor)) for x, name, anchor in links]
        wanted = [h for h in headings if h[1] != "Содержание"]
        if got != wanted:
            for line in difflib.ndiff(list(map(str, got)), list(map(str, wanted))):
                if line.startswith(("+", "-")):
                    notes.append("Содержание " + line)
    captions = set()
    wrapped = False
    original = text.splitlines()
    indent = None
    for n, line in enumerate(masked.splitlines(), 1):
        raw = original[n-1]
        step = re.match(r"^(\s*\d+\.\s+)", line)
        if step:
            indent = len(step[1])
        elif line.lstrip().startswith("![") and indent and len(line)-len(line.lstrip()) < indent:
            notes.append(f"{n} · Проверьте отступ иллюстрации внутри пункта")
        elif line and not line.startswith(" "):
            indent = None
        if re.search(r'<div style="display: inline-block; max-width: 100%">', line):
            wrapped = True
        if not wrapped and (re.search(r"<table\b", line) and not re.search(
                "Время чтения|Время прохождения|Создано|Обновлено", line)
                or re.match(r"^\s*\|?\s*:?-{3,}:?\s*\|", line)):
            notes.append(f"{n} · Проверьте обёртку таблицы")
        if "</div>" in line:
            wrapped = False
        if re.search(r"зел[её]н\w* плюс|осуществите переход|произведите выбор|как видно на скриншоте|"
                     r"\b([а-яё]{3,})\s+\1\b", line, re.I) or (
                         line.strip() and re.search(r"[а-яё]  +[а-яё]", raw, re.I)):
            notes.append(f"{n} · Проверьте термин, пробелы или повтор")
        if re.search(r"🛠|Комментарий для черновика|<!--.*(?:провер|уточн|замен|TODO)|<sub>Тикет", raw, re.I):
            (errors if publish else notes).append(f"{n} · {raw.strip()}")
        for cap in re.findall(r"!\[(.*?)\]\(", line):
            if not cap.strip() or cap in captions:
                notes.append(f"{n} · Пустая или повторная подпись")
            captions.add(cap)
        if publish and ("https://kb.5systems.ru/" in line or
                        re.search(r"<sub>Источник|^###### .*Опубликовано", line)):
            errors.append(f"{n} · Проверьте служебную строку или внутренний адрес сайта")
    return errors, notes


def main(editorial_only=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material")
    modes = parser.add_mutually_exclusive_group()
    for mode in ("quick", "changed", "full", "publish"):
        modes.add_argument("--"+mode, action="store_true")
    parser.add_argument("--cache", type=Path, help="Локальный журнал ручной сверки JSON")
    parser.add_argument("--verified", nargs="+", type=int, help="Строки открытых и проверенных изображений")
    parser.add_argument("--version", default="")
    parser.add_argument("--note", default="")
    args = parser.parse_args()
    md = material(args.material)
    rel = md.relative_to(ROOT)
    text = md.read_text(encoding="utf-8-sig")
    previous = head(md)
    tip = rel.parts[0] == "tips"
    print(rel, status(text))
    if not tip and not any((p / ".nometa").exists() for p in md.parents):
        print("Время чтения", meta.current_reading(text), "· оценка", meta.estimate_minutes(text), "мин.")
    errors, notes = audit(text, tip, args.publish)
    if not editorial_only:
        checks.check_links(md, set(), errors, notes)
        checks.check_tip_sections(md, errors)
        checks.check_callouts(md, notes)
        print("Разделы", " / ".join(checks.split_h2_sections(text)))
        if args.changed or args.full or args.publish:
            old = (previous or b"").decode("utf-8-sig")
            print("\n".join(difflib.unified_diff(old.splitlines(), text.splitlines(), "HEAD", "Черновик", lineterm="")))
        if not args.quick:
            from screens import local, digest
            cache = local(args.cache) if args.cache else None
            if cache and cache.suffix != ".json":
                parser.error("Журнал должен иметь расширение .json")
            log = json.loads(cache.read_text(encoding="utf-8")) if cache and cache.exists() else {"checks": {}}
            if set(log) != {"checks"} or not isinstance(log["checks"], dict):
                parser.error("Нужен отдельный журнал сверки")
            verified = set(args.verified or [])
            for n, path, context in pictures(md, text):
                if not path.is_file():
                    continue
                key = f"{md}:{path}:{fingerprint(path, context)}"
                record = log["checks"].get(key)
                if n in verified:
                    log["checks"][key] = dict(date=str(date.today()), version=args.version,
                                              note=args.note, sha256=digest(path))
                    verified.remove(n)
                if (not args.changed or not record or not args.version or
                        record["version"] != args.version):
                    print(n, path.name, record or "нет записи о сверке")
            if args.verified:
                if not cache or verified:
                    parser.error("Нужны --cache и точные номера строк изображений")
                cache.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
            if args.full or args.publish:
                from related import report
                report(text.splitlines()[0], md, limit=3)
    for entries, label in ((errors, "Ошибка"), (notes, "Сверить")):
        for entry in entries:
            print(label, entry)
    print("Ошибок", len(errors), "· рекомендаций", len(notes))
    return int(bool(errors))
