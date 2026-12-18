"""Общие функции редакторских инструментов."""
import hashlib
import importlib.util
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".scripts" / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


checks = module("check-content")
meta = module("update-meta")


def material(path):
    p = Path(path).resolve()
    if p.is_dir():
        p, = p.glob("*.md")
    if not p.is_file() or p.suffix != ".md":
        raise ValueError(f"Нужен Markdown-файл: {p}")
    return p


def head(path):
    if not path.is_relative_to(ROOT):
        return None
    proc = subprocess.run(["git", "show", "HEAD:" + path.relative_to(ROOT).as_posix()],
                          cwd=ROOT, capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def pictures(md, text):
    lines = text.splitlines()
    masked = checks.mask_code(text)
    refs = [(n, url) for n, url, img in checks.iter_links(masked) if img]
    for match in re.finditer(r"""<img\b[^>]*?\bsrc=["']([^"']+)["']""", masked, re.I):
        refs.append((masked.count("\n", 0, match.start())+1, match[1]))
    for n, url in sorted(refs):
        parts = urlsplit(url)
        if parts.scheme or parts.netloc:
            continue
        path = (md.parent / unquote(parts.path)).resolve()
        if not path.is_relative_to(ROOT if md.is_relative_to(ROOT) else md.parent):
            raise ValueError(f"Внешний путь: {url}")
        context = "\n".join(lines[max(0, n-5):n+3])
        yield n, path, context


def fingerprint(path, context):
    h = hashlib.sha256(context.encode())
    h.update(path.read_bytes())
    return h.hexdigest()


def status(text):
    link = re.search(r"Опубликовано[^\n]*?(https://kb\.5systems\.ru/[^\s\])]+)", text)
    return link[1] if link else "нет отметки о публикации"
