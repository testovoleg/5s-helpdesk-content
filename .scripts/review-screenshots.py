"""Локальный отчёт PNG по статье или плану."""
import argparse
import base64
import io
from html import escape
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

from editorial import material, pictures, head
from screens import add_crop_option, crop_permissions, plan, render, difference, local


def figure(im, label):
    data = io.BytesIO()
    im.save(data, "PNG")
    url = base64.b64encode(data.getvalue()).decode()
    return (f"<figure><label><input type=checkbox> 100%</label> · {escape(label)} · {im.width}×{im.height}"
            f"<details open><summary>Показать / скрыть</summary>"
            f"<img src='data:image/png;base64,{url}'></details></figure>")


def delta(a, b):
    bands = ImageChops.difference(a.convert("RGBA"), b.convert("RGBA")).split()
    mask = ImageChops.lighter(ImageChops.lighter(*bands[:2]), ImageChops.lighter(*bands[2:]))
    return mask.point(lambda x: 255 if x else 0)


def inspect(rows, style, limit, permitted):
    known = []
    failed = False
    for row in rows:
        p = row["output"]
        yield f"<h2>{escape(p.name)}</h2><pre>{escape(row.get('description',''))}</pre>"
        try:
            with Image.open(p) as src:
                im = src.convert("RGBA")
            im.info.clear()
            if p.stat().st_size > limit:
                yield "<p>Проверьте размер файла</p>"
            thumb = ImageOps.grayscale(im).resize((32, 32))
            for other, small, size, signature in known:
                if im.size == size and signature == hash(im.tobytes()):
                    yield "<p>Дубликат " + escape(other.name) + "</p>"
                elif sum(ImageChops.difference(thumb, small).tobytes()) / 1024 < 3:
                    yield "<p>Возможно, похож на " + escape(other.name) + "</p>"
            known.append((p, thumb, im.size, hash(im.tobytes())))
            figures = []
            if "source" in row:
                clean, expected, allowed = render(row, style, allow_crop=p.name in permitted)
                figures.append(figure(clean, "После обезличивания по плану"))
                if "clean" in row:
                    with Image.open(row["clean"]) as copy:
                        if difference(clean, copy):
                            failed = True
                            yield "<strong>Чистая копия отличается от плана</strong>"
                if im.size != expected.size:
                    failed = True
                    yield "<strong>Размеры не совпадают с планом</strong>"
                elif difference(im, expected):
                    failed = True
                    changes = delta(im, expected)
                    figures.append(figure(changes, "Отличия от плана"))
                    if ImageChops.subtract(changes, allowed).getbbox():
                        yield "<strong>Изменения за пределами выделений</strong>"
            elif "clean" in row:
                # Планы mark-1c могут содержать только чистую копию без source.
                with Image.open(row["clean"]) as clean:
                    if (im.width < clean.width or im.height < clean.height) and p.name not in permitted:
                        figures.append(figure(clean.convert("RGBA"), "Чистая копия"))
                        if (style.get("profile") == "mark-1c" or "crop" in row
                                or im.width == clean.width or im.height == clean.height):
                            failed = True
                            yield "<strong>Итог меньше чистой копии. Обрезка допустима только по прямой просьбе автора.</strong>"
                        else:
                            yield "<p>Изображение уменьшено. Сверьте все четыре края с чистой копией.</p>"
            figures.append(figure(im, "Итог"))
            old = row.get("previous")
            if old or (old := head(p)):
                with Image.open(io.BytesIO(old) if isinstance(old, bytes) else old) as src:
                    prior = src.convert("RGBA")
                prior.info.clear()
                if prior.size != im.size:
                    yield "<p>Изменились размеры или пропорции. Сверьте все четыре края окна с исходником.</p>"
                    figures.append(figure(prior, "До изменения"))
                elif difference(prior, im):
                    figures += [figure(prior, "До изменения"), figure(delta(prior, im), "Изменённые пиксели")]
            yield "<section>" + "".join(figures) + "</section>"
        except (ValueError, OSError, KeyError) as exc:
            failed = True
            yield "<strong>Ошибка " + escape(str(exc)) + "</strong>"
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("report", type=Path)
    parser.add_argument("--plan")
    parser.add_argument("--md")
    parser.add_argument("--max-mb", default=5, type=float)
    add_crop_option(parser)
    args = parser.parse_args()
    target = local(args.report)
    if target.suffix != ".html" or not (args.plan or args.md):
        parser.error("Нужны отчёт .html и --md или --plan")
    style, rows = plan(args.plan) if args.plan else ({}, [])
    if args.md:
        md = material(args.md)
        lookup = {row["output"].name: row for row in rows}
        if len(rows) != len(lookup):
            parser.error("Для сопоставления нужны уникальные имена PNG")
        ordered = []
        for n, path, context in pictures(md, md.read_text(encoding="utf-8")):
            row = lookup.get(path.name, {"output": path})
            ordered.append(dict(row, description=f"Строка {n}\n{context}\n{row.get('description','')}"))
        rows = ordered + [r for k, r in lookup.items() if not any(a["output"].name == k for a in ordered)]
    if not rows:
        parser.error("Нет локальных изображений")
    try:
        permitted = crop_permissions(rows, args.allow_crop)
    except ValueError as exc:
        parser.error(str(exc))
    with target.open("x", encoding="utf-8") as f:
        f.write("""<!doctype html><meta charset=utf-8><title>Сверка экранов</title>
        <style>body{font:16px system-ui;margin:3%}section{display:flex;overflow:auto}
        figure{margin:6px;min-width:32%;flex:1}img{width:100%}
        figure:has(input:checked){min-width:max-content}figure:has(input:checked) img{width:auto}
        pre{white-space:pre-wrap}strong{color:#a00}</style><h1>Сверка экранов</h1>
        <p>Проверьте заголовок, оба края и нижнюю панель каждого окна.
        Обрезка допустима только по прямой просьбе автора для конкретного снимка.</p>""")
        stream = inspect(rows, style, args.max_mb*1024**2, permitted)
        while True:
            try:
                f.write(next(stream))
            except StopIteration as end:
                print(target)
                return int(end.value)


if __name__ == "__main__":
    raise SystemExit(main())
