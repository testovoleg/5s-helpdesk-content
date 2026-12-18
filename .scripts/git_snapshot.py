"""Проверка дерева Git без чтения незаписанных правок и без смены ветки."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ("tips/", "articles/", "lessons/")
INDEX = "index.json"


def git(*args, data=None, env=None):
    return subprocess.run(["git", "-c", "core.longpaths=true", *args], cwd=ROOT,
                          env=env, input=data, stdout=subprocess.PIPE, check=True).stdout


def oid(*args, env=None):
    return git(*args, env=env).decode().strip()


def paths(*args, env=None):
    return git(*args, "-z", env=env).decode().split("\0")[:-1]


def head():
    if subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=ROOT,
                      stdout=subprocess.DEVNULL).returncode == 0:
        return oid("rev-parse", "HEAD")
    return git("mktree", data=b"").decode().strip()


def changes(base, tree):
    """Новый путь → прежний путь. Для удалений значение None."""
    fields = iter(paths("diff", "--name-status", "-M", base, tree))
    result = {}
    for status in fields:
        if not status:
            continue
        name = next(fields)
        if status.startswith("R"):
            result[name] = None
            result[next(fields)] = name
        else:
            result[name] = None if status == "D" else name
    return result


def article(name):
    return (name.startswith(CONTENT) and name.endswith(".md")
            and not name.endswith("/README.md") and "/attachments/" not in name)


def affects_index(name):
    return (name in ("redirects.txt", ".scripts/generate-index.py") or
            name.startswith(CONTENT) and not name.endswith("/README.md"))


def run(folder, env, script, *args):
    subprocess.run([sys.executable, "-X", "utf8", str(folder / ".scripts" / script), *args],
                   cwd=folder, env=env, check=True)


@contextmanager
def snapshot(tree, full=False, extra=()):
    # Отдельный индекс и окружение только для дочерних процессов. git init не нужен.
    with tempfile.TemporaryDirectory(prefix="5s-") as tmp:
        folder = Path(tmp).resolve() / "files"
        folder.mkdir()
        env = dict(os.environ, GIT_DIR=oid("rev-parse", "--absolute-git-dir"),
                   GIT_INDEX_FILE=str(folder.parent / "index"), GIT_WORK_TREE=str(folder),
                   PYTHONDONTWRITEBYTECODE="1")
        env.pop("GIT_PREFIX", None)
        git("read-tree", tree, env=env)
        selected = []
        for entry in paths("ls-files", "--stage", env=env):
            if not entry:
                continue
            mode, name = entry.split("\t", 1)
            if not (name.startswith(CONTENT + ("whats-new/",)) or
                    name in (INDEX, "redirects.txt", ".unpublished", ".gitattributes",
                             ".see-also-exclusions") or name in extra):
                continue
            if not mode.startswith("100"):
                raise ValueError(f"Нужен обычный файл: {name}")
            if full or "/attachments/" not in name or name in extra:
                selected.append(name)
        if selected:
            git("checkout-index", "-z", "--stdin", env=env,
                data=("\0".join(selected) + "\0").encode())
        # Не выполняем код из отправляемой ветки.
        scripts = folder / ".scripts"
        scripts.mkdir()
        for name in ("update-meta.py", "generate-index.py", "check-content.py"):
            shutil.copyfile(ROOT / ".scripts" / name, scripts / name)
        yield folder, env


def sync_generated(folder, env, tree, names):
    # Подготовить только допустимые файлы в частном индексе.
    for name in names:
        git("--literal-pathspecs", "add", "-f", "--", name, env=env)
    final = oid("write-tree", env=env)
    changed = set(changes(tree, final))
    if not changed <= set(names):
        raise ValueError("Генератор изменил посторонние пути")
    if not changed:
        return
    records = bytearray()
    clean = {}
    receipt = {}
    for name in sorted(changed):
        records.extend(git("--literal-pathspecs", "ls-files", "-s", "-z", "--", name, env=env))
        path = ROOT / name
        receipt[name] = git("--literal-pathspecs", "ls-files", "-s", "-z", "--", name).decode()
        if path.is_file() and not path.is_symlink():
            if receipt[name] and oid("hash-object", "--", name) == receipt[name].split()[1]:
                clean[name] = path.read_bytes()
        elif not path.exists() and not path.is_symlink() and not git(
                "--literal-pathspecs", "ls-files", "--", name):
            clean[name] = None
    if oid("write-tree") != tree:
        raise ValueError("Во время проверки состав коммита изменился. Повторите проверку.")
    git("update-index", "-z", "--index-info", data=bytes(records))
    if oid("write-tree") != final:
        raise ValueError("Неожиданный состав коммита. Проверьте git diff --cached.")
    # При commit --only Git после хука возвращает основной индекс.
    # Обновлять его до завершения коммита нельзя.
    if Path(os.environ.get("GIT_INDEX_FILE", "")).name.startswith("next-index-"):
        receipt_path().write_text(json.dumps([final, receipt]), encoding="utf-8")
    for name in sorted(changed):
        path = ROOT / name
        if name in clean and not path.is_symlink() and (
                (clean[name] is None and not path.exists()) or
                (path.is_file() and path.read_bytes() == clean[name])):
            git("checkout-index", "-f", "--", name)
        else:
            print(f"{name}: сохранены отдельные рабочие правки. Сверьте git diff перед следующим git add.")
    print("Автоматически подготовлены:", ", ".join(sorted(changed)))


def receipt_path():
    return Path(oid("rev-parse", "--absolute-git-dir")) / "5s-generated.json"


def post_commit():
    marker = receipt_path()
    if not marker.exists():
        return
    tree, previous = json.loads(marker.read_text(encoding="utf-8"))
    marker.unlink()
    if tree != oid("rev-parse", "HEAD^{tree}"):
        return
    records = bytearray()
    for name, old in previous.items():
        if name != INDEX and not article(name):
            continue
        current = git("--literal-pathspecs", "ls-files", "-s", "-z", "--", name).decode()
        if current != old:
            continue
        entry = git("--literal-pathspecs", "ls-tree", "-z", tree, "--", name)
        if entry:
            records.extend(entry.replace(b" blob ", b" ", 1))
    if records:
        git("update-index", "-z", "--index-info", data=bytes(records))


def check_staged():
    if not any(article(name) for name in paths("diff", "--cached", "--name-only")):
        print("Шапки актуальны — нет подготовленных материалов")
        return
    tree = oid("write-tree")
    with snapshot(tree) as (folder, env):
        run(folder, env, "update-meta.py", "--check", "--staged")
