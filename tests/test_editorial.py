import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / ".scripts"
sys.path.insert(0, str(SCRIPTS))
import review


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
        text = "> 🛠 Комментарий для черновика: проверить\n**Теги:** тест"
        self.assertFalse(review.audit(text)[0])
        self.assertTrue(review.audit(text, publish=True)[0])

    def test_optional_questions(self):
        text = "## Вопрос\nЧто?\n## Ответ\nДа.\n## Похожие вопросы\n- Что?\n- Как?\n## Теги\nтег"
        self.assertEqual(review.audit(text, True), ([], []))
        self.assertTrue(review.audit(text.replace("Как?", "Что?"), True)[1])
        self.assertTrue(review.audit(text.replace("Как?", "`.epf`?"), True)[1])
