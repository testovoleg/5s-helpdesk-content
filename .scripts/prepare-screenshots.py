"""Сборка PNG из плана JSON."""
import argparse
from screens import plan, render, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan")
    parser.add_argument("--only", help="Имя итогового PNG")
    parser.add_argument("--replace", action="store_true", help="Пересобрать существующие результаты")
    args = parser.parse_args()
    style, rows = plan(args.plan, args.only)
    for row in rows:
        for key in ("clean", "output"):
            if key in row and row[key].exists() and not args.replace:
                parser.error(f"Файл существует: {row[key]}")
        render(row, style)
    for row in rows:
        clean, out, _ = render(row, style)
        if "clean" in row:
            save(clean, row["clean"])
        save(out, row["output"])
        print(row["output"], out.size)


if __name__ == "__main__":
    main()
