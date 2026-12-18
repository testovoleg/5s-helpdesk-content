"""Редакторские проверки для Git-хуков."""
import re
from collections import Counter
from editorial_checks import INTERNAL, SITE, layout_findings, mask, wording

from editorial import checks


def audit(text, tip=False, publish=False):
    errors, notes = [], []
    masked = mask(text)
    sections = checks.split_h2_sections(masked)
    if tip:
        names = [m.strip() for m in re.findall(r"^##[ \t]+(.+)$", masked, re.M)]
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
    for row, message, key, strict in layout_findings(text, masked):
        notes.append(f"{row} · {message}")
    captions = set()
    source = checks.mask_code(text).splitlines()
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
        if wording(line, raw):
            notes.append(f"{n} · Проверьте термин, пробелы или повтор")
        if INTERNAL.search(source[n-1]):
            (errors if publish else notes).append(f"{n} · {raw.strip()}")
        elif publish and SITE.search(source[n-1]):
            errors.append(f"{n} · Проверьте внутренний адрес сайта")
        for cap in re.findall(r"!\[(.*?)\]\(", line):
            if not cap.strip() or cap in captions:
                notes.append(f"{n} · Пустая или повторная подпись")
            captions.add(cap)
    return errors, notes
