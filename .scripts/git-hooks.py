"""Обязательные проверки подготовленного дерева и отправляемых коммитов."""
import os
import subprocess
import sys
from pathlib import Path

from git_snapshot import (INDEX, ROOT, affects_index, article, changes, git, head,
                          oid, post_commit, receipt_path, run, snapshot, sync_generated)
from hook_checks import check_materials, image, image_checks


def ensure_valid(errors):
    if errors:
        raise ValueError("\n".join(errors))


def pre_commit():
    receipt_path().unlink(missing_ok=True)
    base = head()
    tree = oid("write-tree")
    changed = changes(base, tree)
    if not any(affects_index(n) or n == INDEX or image(n) for n in changed):
        return
    merging = Path(oid("rev-parse", "--git-path", "MERGE_HEAD"))
    with snapshot(tree, extra={n for n in changed if image(n)}) as (folder, env):
        docs = [n for n, old in changed.items() if old and article(n)]
        if docs and not merging.exists():
            run(folder, env, "update-meta.py", "--staged")
        ensure_valid(check_materials(folder, base, changed) + image_checks(folder, changed, env))
        if merging.exists() or not any(map(affects_index, changed)):
            run(folder, env, "generate-index.py", "--check")
            return
        run(folder, env, "generate-index.py")
        sync_generated(folder, env, tree, [*docs, INDEX])
        print("Проверенный состав коммита:")
        print(git("-c", "core.quotepath=false", "diff", "--cached", "--name-status").decode().rstrip())


def pre_push():
    for line in sys.stdin:
        local, commit, target, remote = line.split()
        if not commit.strip("0") or not target.startswith("refs/heads/"):
            continue
        if remote.strip("0"):
            base = remote
        else:
            base = git("mktree", data=b"").decode().strip()
        print(f"Проверка {target} ({commit[:10]})", flush=True)
        changed = changes(base, commit)
        with snapshot(commit, full=True) as (folder, env):
            run(folder, env, "check-content.py")
            ensure_valid(check_materials(folder, base, changed, target) + image_checks(folder, changed, env))


if __name__ == "__main__":
    try:
        os.chdir(ROOT)
        {"pre-commit": pre_commit, "post-commit": post_commit, "pre-push": pre_push}[sys.argv[1]]()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"{sys.argv[1]}: проверка не пройдена. {exc}")
