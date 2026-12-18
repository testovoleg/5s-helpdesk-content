"""Приблизительный локальный вид статьи и сравнение с Git."""
import argparse
import os
import re
import subprocess
import sys
from html import escape
from pathlib import Path
from urllib.parse import urlsplit, unquote

if os.environ.get("LOCALAPPDATA"):
    sys.path.append(str(Path(os.environ["LOCALAPPDATA"]) / "5s-editorial/python"))
import markdown
from markdown.extensions.toc import TocExtension

from editorial import checks, ROOT, material
from screens import local


def render(md, text):
    text = re.sub(r'(<div style="display: inline-block; max-width: 100%")>', r'\1 markdown="1">', text)
    text = re.sub(r"(?m)^> \[!(NOTE|IMPORTANT|TIP|WARNING|CAUTION)\]\s*$",
                  lambda m: "> **" + dict(NOTE="Примечание", IMPORTANT="Важно", TIP="Совет",
                                           WARNING="Предупреждение", CAUTION="Внимание")[m[1]] + "**  ", text)
    text = re.sub(r"(?m)^( +)(?=\S)", lambda m: " " * (len(m[1])//3*4)
                  if len(m[1]) % 3 == 0 else m[1], text)
    text = re.sub(r"\]\(<([^>\n]+)>\)", lambda m: "](" + m[1].replace(" ", "%20") + ")", text)
    result = markdown.markdown(text, extensions=["tables", "md_in_html", "sane_lists", "fenced_code",
                                                TocExtension(slugify=lambda s, _: checks.slug(s),
                                                             separator="-")])

    def rewrite(m):
        kind, url = m.groups()
        parts = urlsplit(url)
        if parts.scheme or parts.netloc or not parts.path:
            return m[0]
        path = (md.parent / unquote(parts.path)).resolve()
        if not path.is_relative_to(ROOT):
            return f'{kind}="#"'
        return f'{kind}="{escape(path.as_uri())}' + ("#" + escape(parts.fragment) if parts.fragment else "") + '"'
    return re.sub(r'(href|src)="([^"]+)"', rewrite, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("md")
    parser.add_argument("report")
    parser.add_argument("--compare", help="Например, origin/master или HEAD")
    args = parser.parse_args()
    md = material(args.md)
    report = local(args.report)
    if report.suffix != ".html":
        parser.error("Нужен новый файл .html вне репозитория")
    versions = [("Рабочая версия", md.read_text(encoding="utf-8-sig"))]
    if args.compare:
        ref = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options",
                                       args.compare+"^{commit}"], cwd=ROOT, text=True).strip()
        old = subprocess.check_output(["git", "show", ref+":"+md.relative_to(ROOT).as_posix()], cwd=ROOT)
        versions.append((args.compare+" · иллюстрации из рабочей копии", old.decode("utf-8-sig")))
    with report.open("x", encoding="utf-8") as f:
        f.write("""<!DOCTYPE html><meta charset=utf-8><meta name=viewport content="width=device-width">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src file: data:; base-uri 'none'; form-action 'none'">
        <title>Предпросмотр</title><style>body{font:16px/1.55 system-ui;margin:2%;color:#192e42}
        main{display:flex;gap:24px;overflow:auto}article{max-width:920px;min-width:340px;flex:1}
        #narrow:checked~main article{max-width:360px}img{max-width:100%;height:auto}
        article,div,pre{overflow:auto;overflow-wrap:anywhere}blockquote{background:#eff6ff;padding:12px;
        border-left:4px solid #2982bd;margin:1em 0}table{border-collapse:collapse}td,th{padding:6px;
        border:1px solid #ccc}a{color:#065fa5}:target{background:#fff2b8}</style>
        <label for=narrow>Узкий экран</label><input id=narrow type=checkbox><main>""")
        for i, (name, text) in enumerate(versions):
            html = render(md, text)
            if i:
                html = html.replace('id="', 'id="old-').replace('href="#', 'href="#old-')
            f.write(f"<article><b>{escape(name)}</b>{html}</article>")
        f.write("</main>")
    print(report)


if __name__ == "__main__":
    main()
