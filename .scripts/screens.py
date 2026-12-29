"""Локальные планы PNG. Все координаты в пикселях, от левого верхнего угла."""
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageChops, ImageColor

ROOT = Path(__file__).resolve().parents[1]


def local(path):
    path = Path(path).resolve()
    if path.is_relative_to(ROOT):
        raise ValueError(f"Рабочие файлы храните вне репозитория: {path}")
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan(path, only=None):
    path = local(path)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = []
    inputs = {path}
    outputs = set()
    for item in data["screens"]:
        for key in ("source", "previous", "clean", "output"):
            if key not in item:
                continue
            p = (path.parent / item[key]).resolve()
            item[key] = p
            if key in ("source", "previous"):
                inputs.add(p)
            else:
                local(p)
                if p in outputs or p.suffix.lower() != ".png":
                    raise ValueError(f"Повтор или неверное имя PNG: {p}")
                outputs.add(p)
        if not only or item["output"].name == only:
            rows.append(item)
    if inputs & outputs or not rows or (only and len(rows) > 1):
        raise ValueError("Совпадение с исходником или пустая выборка")
    return data.get("style", {}), rows


def box(coords, size, pad=0):
    x, y, w, h = coords
    if not (0 <= x-pad < x+w+pad <= size[0] and 0 <= y-pad < y+h+pad <= size[1]
            and min(w, h) > 0):
        raise ValueError(f"Область {coords} выходит за границы {size}")
    return x-pad, y-pad, x+w+pad-1, y+h+pad-1


def font(style, size):
    name = style.get("font", "arial.ttf" if os.name == "nt" else "DejaVuSans.ttf")
    return ImageFont.truetype(name, size)


def add_crop_option(parser):
    parser.add_argument("--allow-crop", metavar="ИМЯ.png", action="append", default=[],
                        help="Только по прямой просьбе автора. Укажите имя итогового PNG для каждого разрешённого кадра.")


def crop_permissions(rows, names):
    # Разрешение действует только в текущем запуске. Старый план его не даёт.
    outputs = [row["output"].name for row in rows]
    for name in names:
        if outputs.count(name) != 1:
            raise ValueError(f"Для --allow-crop нужно уникальное имя выбранного PNG: {name}")
    return set(names)


def render(item, style, *, allow_crop=False):
    if digest(item["source"]) != item["sha256"].lower():
        raise ValueError(f"Изменён исходник {item['source']}")
    with Image.open(item["source"]) as src:
        if getattr(src, "is_animated", False):
            raise ValueError("Нужен статичный исходник")
        full = (0, 0, *src.size)
        crop = item.get("crop", full)
        if not isinstance(crop, (list, tuple)) or len(crop) != 4 or any(type(v) is not int for v in crop):
            raise ValueError("crop — четыре целых числа")
        left, top, right, bottom = box(crop, src.size)
        if tuple(crop) != full and not allow_crop:
            raise ValueError(f"{item['source']}: обрезка запрещена без прямой просьбы автора. "
                             "Уберите crop и задайте выделения на полном снимке.")
        clean = src.convert("RGBA")
    clean.info.clear()
    if item.get("redact") and "clean" not in item:
        raise ValueError("Укажите путь clean для полноразмерной обезличенной копии")
    draw = ImageDraw.Draw(clean)
    for edit in item.get("redact", []):
        area = box(edit["bounds"], clean.size)
        fill = ImageColor.getrgb(edit.get("fill", "white"))
        if len(fill) != 3:
            raise ValueError("Для обезличивания нужен непрозрачный цвет RGB")
        draw.rectangle(area, fill=fill)
        if edit.get("text"):
            f = font(style, edit.get("size", 14))
            a, b, c, d = draw.textbbox((0, 0), edit["text"], font=f)
            if c-a > area[2]-area[0]+1 or d-b > area[3]-area[1]+1:
                raise ValueError("Замена не помещается в поле")
            draw.text((area[0]-a, area[1]-b), edit["text"], "black", font=f)
    out = clean.copy() if tuple(crop) == full else clean.crop((left, top, right+1, bottom+1))
    mask = Image.new("L", out.size)
    draw = ImageDraw.Draw(out)
    allowed = ImageDraw.Draw(mask)
    color = style.get("color", "#d62728")
    width = style.get("width", 3)
    if width < 1 or style.get("padding", 0) < 0:
        raise ValueError("Проверьте толщину и отступ")
    for mark in item.get("highlights", []):
        kind = mark["type"]
        area = box(mark["bounds"], out.size, style.get("padding", 0))
        left, top, right, bottom = area
        if kind == "rectangle":
            draw.rounded_rectangle(area, radius=style.get("radius", 4), outline=color, width=width)
        elif kind == "number":
            draw.ellipse(area, fill=color)
            draw.text(((left+right)/2, (top+bottom)/2), str(int(mark["value"])),
                      "white", font=font(style, max(1, (bottom-top)//2)), anchor="mm")
        elif kind == "arrow":
            start, end = mark["points"]
            angle = math.atan2(start[1]-end[1], start[0]-end[0])
            wings = [(end[0]+4*width*math.cos(angle+t), end[1]+4*width*math.sin(angle+t))
                     for t in (-0.55, 0.55)]
            if start == end or any(not (left+width <= u <= right-width and
                                        top+width <= v <= bottom-width)
                                   for u, v in [start, end, *wings]):
                raise ValueError("Стрелка выходит за выделенную область")
            draw.line([tuple(start), tuple(end)], fill=color, width=width)
            draw.polygon([tuple(end), *wings], fill=color)
        else:
            raise ValueError(f"Неизвестное выделение {kind}")
        allowed.rectangle(area, fill=255)
    return clean, out, mask


def difference(a, b):
    if a.size != b.size:
        raise ValueError("Изменились размеры изображения")
    diff = ImageChops.difference(a.convert("RGBA"), b.convert("RGBA"))
    return diff.getbbox(alpha_only=False)


def save(image, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        image.save(temp, format="PNG")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
