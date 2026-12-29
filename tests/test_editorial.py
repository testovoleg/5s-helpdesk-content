import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / ".scripts"
sys.path.insert(0, str(SCRIPTS))
import editorial
import review
import screens


class Editing(unittest.TestCase):
    def test_tip(self):
        question = "# Что?\n## Вопрос\nЧто?\n## Ответ\nДа.\n## Теги\nтег"
        self.assertFalse(review.audit(question, True)[0])
        self.assertTrue(review.audit(question.replace("## Ответ", "## Причина\nПроверка\n## Ответ"), True)[0])
        problem = question.replace("Вопрос", "Проблема").replace("Ответ", "Решение")
        self.assertTrue(review.audit(problem, True)[0])
        self.assertFalse(review.audit(problem.replace("## Решение", "## Причина\nТекст\n## Решение"), True)[0])
        self.assertTrue(review.audit(question.split("## Теги")[0], True)[0])
        self.assertTrue(review.audit("# Только текст")[0])

    def test_toc(self):
        text = "# Статья\n## Содержание\n1. [А](#а)\n   - [Б](#б)\n## А\n### Б\n**Теги:** тест"
        self.assertEqual(review.audit(text), ([], []))
        for bad in ["- [Б](#б)", "   - [В](#б)", "   - [Б](#в)"]:
            self.assertTrue(review.audit(text.replace("   - [Б](#б)", bad))[1])

    def test_code(self):
        self.assertEqual(review.audit("Загрузите файл `.epf` или другой.\n**Теги:** тест"), ([], []))

    def test_publication(self):
        text = "> 🛠 Комментарий для черновика: *проверить*\n**Теги:** тест"
        self.assertFalse(review.audit(text)[0])
        self.assertTrue(review.audit(text, publish=True)[0])

    def test_optional_questions(self):
        text = "## Вопрос\nЧто?\n## Ответ\nДа.\n## Похожие вопросы\n- Что?\n- Как?\n## Теги\nтег"
        self.assertEqual(review.audit(text, True), ([], []))
        self.assertTrue(review.audit(text.replace("Как?", "Что?"), True)[1])
        self.assertTrue(review.audit(text.replace("Как?", "`.epf`?"), True)[1])


class Screens(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.src = self.folder / "оригинал.png"
        Image.new("RGB", (180, 130), "blue").save(self.src)
        self.item = dict(source=self.src.name, sha256=screens.digest(self.src),
                         clean="clean.png", output="frame.png",
                         redact=[dict(bounds=[10, 10, 30, 24], text="Тест", size=10)],
                         highlights=[dict(type="rectangle", bounds=[30, 40, 25, 20]),
                                     dict(type="arrow", bounds=[55, 35, 80, 50], points=[[60, 50], [115, 60]]),
                                     dict(type="number", bounds=[75, 10, 20, 20], value=1)])
        self.plan = self.folder / "plan.json"
        self.md = self.folder / "пример.md"
        self.md.write_text("# Статья\n1. Выберите\n\n   ![Пример](frame.png)", encoding="utf-8")
        self.write()

    def write(self):
        self.plan.write_text(json.dumps(dict(screens=[self.item])), encoding="utf-8")

    def cli(self, name, *args, fail=False):
        result = subprocess.run([sys.executable, "-X", "utf8", SCRIPTS / (name+".py"), *args],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(bool(result.returncode), fail, result.stderr)
        return result

    def test_build_and_compare(self):
        self.cli("prepare-screenshots", self.plan, "--only", "frame.png")
        self.cli("prepare-screenshots", self.plan, fail=True)
        self.assertEqual(screens.digest(self.src), self.item["sha256"])
        with Image.open(self.folder / "clean.png") as clean:
            self.assertEqual(clean.size, (180, 130))
            self.assertEqual(clean.getpixel((39, 33)), (255, 255, 255, 255))
        report = self.folder / "ok.html"
        self.cli("review-screenshots", report, "--plan", self.plan, "--md", self.md)
        self.assertIn("Выберите", report.read_text(encoding="utf-8"))
        out = self.folder / "frame.png"
        with Image.open(out) as im:
            self.assertEqual(im.size, (180, 130))
            changed = im.copy()
        changed.putpixel((149, 99), (0, 0, 0, 255))
        changed.save(out)
        bad = self.folder / "bad.html"
        self.cli("review-screenshots", bad, "--plan", self.plan, fail=True)
        self.assertIn("за пределами", bad.read_text(encoding="utf-8"))

    def test_crop_requires_explicit_permission_each_run(self):
        self.item.update(crop=[10, 10, 150, 100], allow_crop=True)
        self.write()
        result = self.cli("prepare-screenshots", self.plan, "--only", "frame.png", fail=True)
        self.assertIn("обрезка запрещена", result.stderr)
        self.assertFalse((self.folder / "clean.png").exists())
        self.assertFalse((self.folder / "frame.png").exists())
        permission = ("--allow-crop", "frame.png")
        self.cli("prepare-screenshots", self.plan, *permission)
        with Image.open(self.folder / "clean.png") as clean, Image.open(self.folder / "frame.png") as out:
            self.assertEqual(clean.size, (180, 130))
            self.assertEqual(out.size, (150, 100))
        self.cli("review-screenshots", self.folder / "allowed.html", "--plan", self.plan, *permission)
        bad = self.folder / "blocked.html"
        self.cli("review-screenshots", bad, "--plan", self.plan, fail=True)
        self.assertIn("обрезка запрещена", bad.read_text(encoding="utf-8"))
        self.assertEqual(screens.digest(self.src), self.item["sha256"])

    def test_crop_permission_is_per_file_and_precedes_writes(self):
        self.item["crop"] = [0, 0, 180, 130]
        self.write()
        self.cli("prepare-screenshots", self.plan)
        paths = [self.folder / name for name in ("clean.png", "frame.png")]
        original = [screens.digest(p) for p in paths]
        self.item.update(crop=[10, 10, 150, 100], redact=[])
        other = dict(self.item, clean="other-clean.png", output="other.png")
        self.plan.write_text(json.dumps(dict(screens=[self.item, other])), encoding="utf-8")
        result = self.cli("prepare-screenshots", self.plan, "--replace", "--allow-crop", "frame.png", fail=True)
        self.assertIn("обрезка запрещена", result.stderr)
        self.assertEqual(original, [screens.digest(p) for p in paths])
        self.assertFalse((self.folder / "other.png").exists())
        self.cli("prepare-screenshots", self.plan, "--replace", "--allow-crop", "missing.png", fail=True)
        other["output"] = "subdir/frame.png"
        self.plan.write_text(json.dumps(dict(screens=[self.item, other])), encoding="utf-8")
        result = self.cli("prepare-screenshots", self.plan, "--replace", "--allow-crop", "frame.png", fail=True)
        self.assertIn("уникальное имя", result.stderr)

    def test_review_rejects_shortened_marked_copy(self):
        Image.new("RGB", (180, 130), "blue").save(self.folder / "clean.png")
        Image.new("RGB", (170, 120), "blue").save(self.folder / "frame.png")
        row = dict(clean="clean.png", output="frame.png")
        self.plan.write_text(json.dumps(dict(style=dict(profile="mark-1c"), screens=[row])), encoding="utf-8")
        report = self.folder / "shortened.html"
        self.cli("review-screenshots", report, "--plan", self.plan, fail=True)
        self.assertIn("меньше чистой копии", report.read_text(encoding="utf-8"))

    def test_review_requests_edge_check_for_scaled_copy(self):
        Image.new("RGB", (180, 130), "blue").save(self.folder / "clean.png")
        Image.new("RGB", (90, 65), "blue").save(self.folder / "frame.png")
        row = dict(clean="clean.png", output="frame.png")
        self.plan.write_text(json.dumps(dict(screens=[row])), encoding="utf-8")
        report = self.folder / "scaled.html"
        self.cli("review-screenshots", report, "--plan", self.plan)
        self.assertIn("Сверьте все четыре края", report.read_text(encoding="utf-8"))

    def test_plan(self):
        for key, value in [("sha256", "bad"), ("crop", [-1, 0, 2, 2]),
                           ("output", self.src.name), ("clean", "frame.png"),
                           ("redact", [dict(bounds=[0, 0, 5, 5], fill="#FFFFFF00")])]:
            with self.subTest(key=key):
                row = {**self.item, key: value}
                self.plan.write_text(json.dumps(dict(screens=[row])), encoding="utf-8")
                with self.assertRaises(ValueError):
                    style, rows = screens.plan(self.plan)
                    screens.render(rows[0], style)

    def test_cache(self):
        key = editorial.fingerprint(self.src, "Текст")
        self.assertNotEqual(key, editorial.fingerprint(self.src, "Другой"))
        Image.new("RGB", (10, 10), "red").save(self.src)
        self.assertNotEqual(key, editorial.fingerprint(self.src, "Текст"))

    def test_local(self):
        with self.assertRaises(ValueError):
            screens.local(SCRIPTS / "report.html")

    def test_wrong_clean_copy(self):
        self.cli("prepare-screenshots", self.plan)
        Image.new("RGB", (180, 130), "blue").save(self.folder / "clean.png")
        report = self.folder / "clean-check.html"
        self.cli("review-screenshots", report, "--plan", self.plan, fail=True)
        self.assertIn("Чистая копия отличается", report.read_text(encoding="utf-8"))
