"""Локальный поиск совпадений. Не изменяет индекс и материалы."""
import argparse
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

from editorial import ROOT, status, checks


def words(text):
    text = re.sub(r"\]\([^)]*\)", "]", text.casefold().replace("ё", "е"))
    return Counter(w[:7] for w in re.findall(r"[\w]+", text)
                   if (len(w) >= 4 or w.isdigit() or w in {"эдо", "упд", "ккт", "ккм", "1с"})
                   and w not in {"этого", "чтобы", "если", "также", "нужно", "теги", "вопрос", "ответ"})


def search(query, source=None, extra=None):
    terms = words(query)
    pending = checks.load_unpublished_dirs()
    docs = [folder / md for folder, files in checks.material_dirs() for md in files]
    if extra:
        docs.append(extra)
    for md in docs:
        if md == source:
            continue
        text = md.read_text(encoding="utf-8-sig")
        incoming = source and re.search(r"/" + re.escape(source.stem) + r"(?:\.md)?(?=[#\s)>?]|$)",
                                        unquote(text))
        lines = text.splitlines()
        if not lines:
            continue
        score = len(terms.keys() & words(lines[0]).keys()) * 3
        matches = []
        title = lines[0]
        for n, line in enumerate(lines, 1):
            if line.startswith("#"):
                title = line
            weight = len(terms.keys() & words(line).keys())
            if incoming and source.stem in unquote(line):
                weight += 50
            if query and query.casefold() in line.casefold():
                weight += 10
            if weight:
                matches.append((weight, n, title, line))
        if matches:
            matches.sort(key=lambda x: -x[0])
            label = "отложено" if md.parent in pending else status(text)
            yield score + matches[0][0], md, label, matches, bool(incoming)


def report(query, source=None, extra=None, limit=6, compare=False):
    results = sorted(search(query, source, extra), key=lambda x: -x[0])
    for i, (_, md, label, matches, incoming) in enumerate(results):
        if i >= limit and not incoming:
            continue
        print("\n", md, label, "← входящая ссылка" if incoming else "")
        for _, n, section, line in matches[:4 if compare else 1]:
            print(f"  {n} · {section[:100]} · {line[:320]}")
    if not results:
        print("Совпадений нет")


def main(compare=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("--md", type=Path)
    parser.add_argument("--questions", type=Path, help="Локальная выгрузка вопросов UTF-8")
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    source = args.md.resolve() if args.md else None
    query = args.query
    if source:
        text = source.read_text(encoding="utf-8-sig")
        query = query or text.splitlines()[0] + " " + text.splitlines()[-1]
        if compare:
            for i, line in enumerate(text.splitlines(), 1):
                if words(query).keys() & words(line).keys():
                    print(f"{i} · {line[:320]}")
    if not query:
        parser.error("Нужен запрос или --md")
    report(query, source, args.questions, args.limit, compare)
