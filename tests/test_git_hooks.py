"""Настоящие хуки только в одноразовом репозитории, без сетевых запросов."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".scripts"))
from hook_checks import layout, publication
DOC = "articles/Раздел/Первая/a.md"
OTHER = "articles/Раздел/Вторая/b.md"
TIP = "tips/Раздел/Совет/help.md"
TEXT = "# Заголовок\n\nТекст\n\n**Теги:** пример\n"
ANSWER = "# Совет\n\n## Вопрос\n\nЧто?\n\n## Ответ\n\nДа.\n\n## Теги\n\nтест\n"


class Formats(unittest.TestCase):
    def test_table(self):
        table = "| А | Б |\n| --- | --- |\n| в | г |"
        self.assertTrue(list(layout(table)))
        self.assertFalse(list(layout('<div style="display: inline-block; max-width: 100%">\n'
                                     + table + "\n</div>")))
        self.assertFalse(list(layout("# Тест\n\n<table><tr><td>Создано: вчера</td></tr></table>")))

    def test_toc(self):
        text = "# Тест\n## Содержание\n1. [А](#а)\n   - [Б](#б)\n## А\n### Б"
        self.assertFalse(list(layout(text)))
        self.assertTrue(list(layout(text.replace("[А]", "[АА]"))))
        self.assertTrue(list(layout(text.replace("   -", "-"))))
        self.assertTrue(list(layout(text.replace("## А\n### Б", "## Б\n### А"))))

    def test_private(self):
        text = "<sub>Тикет: текст</sub>\n[А](https://kb.5systems.ru/tips/a)\n[Б](../Б/b.md)"
        pending = {(Path(DOC).parent / "../Б").resolve()}
        self.assertEqual([n for n, _, _ in publication(text, DOC, pending)], [1, 2, 3])


class Hooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "KEEP_DATES"}
        self.env.update(GIT_HOOK_PYTHON=sys.executable, PYTHONUTF8="1")
        self.git("init", "-q", "-b", "Katya")
        for key, value in [("user.name", "Test"), ("user.email", "test@example.invalid"),
                           ("core.hooksPath", ".githooks"), ("core.autocrlf", "false"),
                           ("commit.gpgsign", "false")]:
            self.git("config", key, value)
        shutil.copytree(ROOT / ".githooks", self.root / ".githooks")
        for hook in ("pre-commit", "post-commit", "pre-push"):
            (self.root / ".githooks" / hook).chmod(0o755)
        (self.root / ".scripts").mkdir()
        for src in (ROOT / ".scripts").glob("*.py"):
            if src.name != "weekly-report.py":
                shutil.copyfile(src, self.root / ".scripts" / src.name)
        self.write(DOC, TEXT)
        self.write(OTHER, TEXT)
        self.write(TIP, ANSWER)
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def git(self, *args, fail=False):
        result = subprocess.run(["git", *args], cwd=self.root, env=self.env,
                                capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(bool(result.returncode), fail, result.stderr + result.stdout)
        return result.stdout + result.stderr if fail else result.stdout

    def test_partial_and_dirty_index(self):
        a = self.write(DOC, TEXT.replace("Текст", "Подготовлено"))
        self.git("add", DOC)
        self.write(DOC, TEXT.replace("Текст", "Частная правка"))
        b = self.write(OTHER, "НЕ ВКЛЮЧАТЬ")
        index = self.write("index.json", "локальная незавершённая работа")
        self.git("commit", "-qm", "partial")
        self.assertIn("Подготовлено", self.git("show", "HEAD:"+DOC))
        self.assertIn("Частная правка", a.read_text(encoding="utf-8"))
        self.assertEqual(b.read_text(encoding="utf-8"), "НЕ ВКЛЮЧАТЬ")
        self.assertEqual(index.read_text(encoding="utf-8"), "локальная незавершённая работа")
        self.assertEqual(set(self.git("-c", "core.quotePath=false", "diff", "--name-only",
                                      self.base, "HEAD").splitlines()), {DOC, "index.json"})
        data = json.loads(self.git("show", "HEAD:index.json"))
        for item in data["materials"]:
            name = item["path"] + "/" + item["file"]
            self.assertEqual(item["sha"], self.git("rev-parse", "HEAD:"+name).strip())

    def test_readme_only(self):
        index = self.write("index.json", "черновик")
        self.write("tips/README.md", "# Правила")
        self.git("add", "tips/README.md")
        self.git("commit", "-qm", "docs")
        self.assertEqual(self.git("diff", "--name-only", self.base, "HEAD").strip(), "tips/README.md")
        self.assertEqual(index.read_text(encoding="utf-8"), "черновик")

    def test_only_preserves_other_staged(self):
        self.write(OTHER, TEXT.replace("Текст", "На потом"))
        self.git("add", OTHER)
        staged = self.git("rev-parse", ":" + OTHER)
        self.write(DOC, TEXT.replace("Текст", "Выбрано"))
        self.git("commit", "-qm", "only", "--only", "--", DOC)
        self.assertEqual(self.git("rev-parse", ":" + OTHER), staged)
        self.assertNotIn("На потом", self.git("show", "HEAD:" + OTHER))
        self.assertIn("Выбрано", self.git("show", "HEAD:" + DOC))
        self.assertEqual(self.git("rev-parse", ":index.json"), self.git("rev-parse", "HEAD:index.json"))

    def test_staged_check(self):
        self.write(DOC, "# Нет шапки\n\n**Теги:** тест")
        self.git("add", DOC)
        self.write(DOC, self.git("show", "HEAD:" + DOC))
        before = self.git("write-tree")
        proc = subprocess.run([sys.executable, ".scripts/update-meta.py", "--check", "--staged"],
                              cwd=self.root, env=self.env, capture_output=True, encoding="utf-8")
        self.assertIn("Шапки требуют", proc.stdout + proc.stderr)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.git("write-tree"), before)

    def test_invalid_staged_good_worktree(self):
        self.write(TIP, ANSWER.replace("## Ответ", "## Причина\n\nX\n\n## Ответ"))
        self.git("add", TIP)
        before = self.git("write-tree")
        self.write(TIP, ANSWER)
        self.assertIn("H2", self.git("commit", "-m", "bad", fail=True))
        self.assertEqual(self.git("write-tree"), before)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base)

    def test_corrupt_png(self):
        name = "articles/Раздел/Первая/attachments/bad.png"
        self.write(name, "broken")
        self.git("add", name)
        self.assertIn("bad.png", self.git("commit", "-m", "bad picture", fail=True))

    def test_legacy(self):
        text = TEXT.replace("**Теги:** пример", "")
        self.write(DOC, text)
        self.git("add", DOC)
        # Воспроизвести материал, который существовал до ввода правила.
        self.git("-c", "core.hooksPath=.empty", "commit", "-qm", "legacy")
        self.write(DOC, text.replace("Текст", "Новый текст"))
        self.git("add", DOC)
        self.git("commit", "-qm", "keep legacy")
        self.write(DOC, text + "\n| A | B |\n| --- | --- |\n| c | d |")
        self.git("add", DOC)
        self.assertIn("обёртку", self.git("commit", "-m", "new issue", fail=True))

    def test_draft_comment_in_index(self):
        hidden = "<!-- 🛠 Комментарий для черновика: проверить -->"
        visible = "> 🛠 Комментарий для черновика: *Проверить в программе.*"
        current = self.git("show", "HEAD:" + TIP)
        self.write(TIP, current + "\n" + hidden + "\n")
        self.git("add", TIP)
        self.write(TIP, current + "\n" + visible + "\n")
        output = self.git("commit", "-m", "hidden", fail=True)
        self.assertIn(f"{TIP}:{len(current.splitlines())+2}:", output)
        self.assertIn(visible, output)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base)
        self.git("add", TIP)
        self.git("commit", "-qm", "visible")

    def test_existing_draft_comment(self):
        bad = "> 🛠 Комментарий для черновика: проверить"
        self.write(DOC, TEXT + bad + "\n")
        self.git("add", DOC)
        self.git("-c", "core.hooksPath=.empty", "commit", "-qm", "legacy")
        shifted = TEXT + "Новый абзац.\n\n" + bad + "\n"
        self.write(DOC, shifted)
        self.git("add", DOC)
        self.git("commit", "-qm", "shift")
        for text in (shifted + bad + "\n", shifted.replace("проверить", "уточнить")):
            self.write(DOC, text)
            self.git("add", DOC)
            self.assertIn("курсивом", self.git("commit", "-m", "bad", fail=True))

    def test_push_checks_committed_files_and_destination(self):
        self.git("init", "--bare", "-q", "remote.git")
        self.write(DOC, TEXT + "\n> 🛠 Комментарий для черновика: *проверить*\n")
        self.git("add", DOC)
        self.git("commit", "-qm", "draft")
        self.write(DOC, TEXT)
        self.write("index.json", "сломанный локальный индекс")
        self.git("push", "./remote.git", "Katya")
        self.assertIn("служебную пометку", self.git("push", "./remote.git", "Katya:master", fail=True))
        self.write(DOC, TEXT + "\n[Нет](missing.md)\n")
        self.git("add", DOC)
        self.git("commit", "-qm", "broken link")
        self.write(DOC, TEXT)
        self.assertIn("missing.md", self.git("push", "./remote.git", "Katya", fail=True))

    def test_nometa(self):
        name = "lessons/Tests/Test/test.md"
        self.write("lessons/Tests/.nometa", "")
        self.write(name, TEXT)
        self.git("add", "lessons")
        self.git("commit", "-qm", "test")
        index = self.root / "index.json"
        data = json.loads(index.read_text(encoding="utf-8"))
        item = next(m for m in data["materials"] if m["id"] == "test")
        item["updated_at"] = "2020-01-01T10:00:00+03:00"
        index.write_text(json.dumps(data), encoding="utf-8")
        def generate():
            subprocess.run([sys.executable, ".scripts/generate-index.py"], cwd=self.root,
                           env=self.env, check=True, capture_output=True)
            materials = json.loads(index.read_text(encoding="utf-8"))["materials"]
            return next(m for m in materials if m["id"] == "test")["updated_at"]
        self.assertEqual(generate(), item["updated_at"])
        self.write(name, TEXT.replace("Текст", "Другой текст"))
        self.assertNotEqual(generate(), item["updated_at"])
