"""Сборка PNG из плана JSON."""
import argparse
from screens import add_crop_option, crop_permissions, plan, render, save


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("plan")
    parser.add_argument("--only", help="Имя итогового PNG")
    parser.add_argument("--replace", action="store_true", help="Пересобрать существующие результаты")
    add_crop_option(parser)
    args = parser.parse_args()
    try:
        style, rows = plan(args.plan, args.only)
        permitted = crop_permissions(rows, args.allow_crop)
        for row in rows:
            for key in ("clean", "output"):
                if key in row and row[key].exists() and not args.replace:
                    parser.error(f"Файл существует: {row[key]}")
            render(row, style, allow_crop=row["output"].name in permitted)
    except ValueError as exc:
        parser.error(str(exc))
    for row in rows:
        clean, out, _ = render(row, style, allow_crop=row["output"].name in permitted)
        if "clean" in row:
            save(clean, row["clean"])
        save(out, row["output"])
        print(row["output"], out.size)


if __name__ == "__main__":
    main()
