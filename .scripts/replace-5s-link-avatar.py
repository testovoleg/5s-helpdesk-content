"""Подставляет оригинальную аватарку автовладельца в копию PNG-скриншота."""

import argparse
from pathlib import Path

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Масштабируем оригинал портрета. Вырезка из другого интерфейса теряет детали.
DEFAULT_AVATAR = PROJECT_ROOT / "avatar-avtovladeltsa-park.png"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screen", type=Path, help="PNG до замены")
    parser.add_argument("output", type=Path, help="путь для готовой PNG-копии")
    parser.add_argument("x", type=int, help="левый край аватарки, в пикселях")
    parser.add_argument("y", type=int, help="верхний край аватарки, в пикселях")
    parser.add_argument("size", type=int, help="диаметр аватарки, в пикселях")
    parser.add_argument(
        "--avatar", type=Path, default=DEFAULT_AVATAR,
        help="путь к оригиналу портрета (по умолчанию avatar-avtovladeltsa-park.png в корне проекта)",
    )
    args = parser.parse_args()

    if not args.avatar.is_file():
        parser.error(f"Оригинал аватарки не найден: {args.avatar}. Укажите путь через --avatar.")
    if args.output.resolve() in {args.screen.resolve(), args.avatar.resolve()}:
        parser.error("Для результата укажите отдельный PNG-файл.")

    with Image.open(args.avatar) as source, Image.open(args.screen) as screen:
        if screen.format != "PNG" or args.output.suffix.lower() != ".png":
            parser.error("Для входного и выходного скриншотов нужен формат PNG.")
        x, y, size = args.x, args.y, args.size
        if size <= 0 or x < 0 or y < 0 or x + size > screen.width or y + size > screen.height:
            parser.error("Аватарка должна целиком помещаться в скриншот.")

        portrait = source.convert("RGBA")
        bounds = portrait.getchannel("A").getbbox()
        if bounds is None:
            parser.error("Файл аватарки полностью прозрачен.")
        stamp = portrait.crop(bounds).resize((size, size), Image.Resampling.LANCZOS)
        # В оригинале даже центр портрета слегка прозрачен. Оставляем плавный
        # край, а внутри круга фон предыдущей фотографии просвечивать не должен.
        mask = stamp.getchannel("A").point(lambda alpha: min(255, round(alpha * 255 / 250)))
        result = screen.convert("RGB")
        result.paste(stamp.convert("RGB"), (x, y), mask)
        if screen.has_transparency_data:
            result.putalpha(screen.convert("RGBA").getchannel("A"))
        result.save(args.output, format="PNG", optimize=True)


if __name__ == "__main__":
    main()
