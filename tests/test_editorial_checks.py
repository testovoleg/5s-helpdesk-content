"""Парные примеры для замечаний аудита и ошибок, которые нельзя скрывать."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".scripts"))
from hook_checks import layout, publication
from review import audit


def notes(text):
    return audit(text + "\n\n**Теги:** тест")[1]


class EditorialChecks(unittest.TestCase):
    def test_draft_comments(self):
        sample = "> 🛠 Комментарий для черновика: *Проверить в программе.*"
        for good in (sample, "   " + sample, sample.replace("🛠", "🛠️"),
                     sample.replace("программе", "**программе**")):
            with self.subTest(good=good):
                text = good + "\n\n**Теги:** тест"
                self.assertFalse(audit(text)[0])
                self.assertTrue(audit(text, publish=True)[0])
                self.assertTrue(list(publication(text, "a.md", set())))
        for bad in (sample[2:], sample.replace("🛠 ", ""), sample.replace(">", "-"),
                    sample.replace("Комментарий для черновика:", "**Комментарий для черновика:**"),
                    sample.replace("*", ""), sample.replace("*", "**"), sample.replace(" в ", "* в *"),
                    sample.split(":")[0] + ": **", "> *Комментарий: проверить*",
                    "🛠 Проверить настройки", "<!-- " + sample + " -->",
                    "<!--\nДля редакции. Нужен снимок.\n-->", "<!-- TODO: уточнить -->",
                    "Текст <!-- 🛠 Комментарий для черновика: проверить -->", "<!--\n" + sample):
            with self.subTest(bad=bad):
                text = "# Тест\n\n" + bad + "\n\n**Теги:** тест"
                errors, _ = audit(text)
                self.assertEqual(len(errors), 1)
                self.assertTrue(errors[0].startswith("3 · "))
                self.assertIn(sample, errors[0])
                self.assertTrue(list(publication(text, "a.md", set())))

    def test_draft_exceptions(self):
        text = ("<!-- раздел -->\n`<!-- TODO -->`\n```md\n> Комментарий для черновика: текст\n```\n"
                "Заполните поле «Комментарий».\n🛠️ Также в релиз вошли исправления.\n**Теги:** тест")
        self.assertFalse(audit(text, publish=True)[0])
        self.assertFalse(list(publication(text, "a.md", set())))
        for line in ("<sub>Тикет: пример</sub>", "<sub>Источник: пример</sub>", "###### *Опубликовано*"):
            self.assertFalse(audit(line + "\n" + text)[0])

    def test_release_and_internal(self):
        release = "🛠️ Также в релиз вошел ряд небольших усовершенствований."
        for line, blocked in [(release, False), ("🛠 Обновили справочник", False),
                              ("> 🛠️ Комментарий для черновика: проверить", True),
                              ("Комментарий для черновика: сверить", True),
                              ("🛠 Проверить настройки", True),
                              ("<!-- TODO: заменить -->", True),
                              ("<!-- Для редакции. Нужен новый снимок. -->", True),
                              ("<!-- <sub>Тикет: пример</sub> -->", True),
                              ("<sub>Источник: пример</sub>", True),
                              ("<sub>Тикет: пример</sub>", True),
                              ("[Тема](https://kb.5systems.ru/tips/a)", True),
                              ("```\n🛠 Комментарий для черновика\n```", False)]:
            with self.subTest(line=line):
                text = line + "\n\n**Теги:** тест"
                self.assertEqual(bool(audit(text, publish=True)[0]), blocked)
                self.assertEqual(bool(list(publication(text, "a.md", set()))), blocked)

    def test_legend_and_action(self):
        legend = "Значок показывает направление: зеленый плюс – поступление, красный минус – списание."
        self.assertFalse(notes(legend))
        for action in ("Нажмите зелёный плюс.", "Нажмите на зеленый плюс.", "Дата ведения ведения учета."):
            self.assertTrue(notes(legend + " " + action))

    def test_auxiliary_cell(self):
        one = '<table border="0"><tr><td>\n\n```\nhttps://example.org/a\n```\n\n</td></tr></table>'
        self.assertFalse(notes(one))
        self.assertTrue(notes(one.replace("</table>", "")))
        self.assertTrue(notes(one.replace("https://example.org/a", "Значение")))
        self.assertTrue(notes(one.replace("</td>", "</td><td>Значение</td>")))
        more = one + "\n<table><tr><th>А</th><td>1</td></tr></table>"
        self.assertTrue(notes(more))
        self.assertTrue(list(layout(more)))

    def test_real_table_after_header(self):
        t = "# Текст\n\n<table><tr><td>Создано: вчера</td></tr></table>\n\n|А|Б|\n|---|---|\n|1|2|"
        self.assertEqual(len(list(layout(t))), 1)
        self.assertEqual(len(notes(t)), 1)

    def test_visible_caption_keeps_punctuation_and_link_destination(self):
        text = "## Содержание\n- [1\\) Ввод\u00a0данных](#1-ввод-данных)\n## 1) Ввод данных"
        self.assertFalse(notes(text))
        self.assertFalse(list(layout(text)))
        for altered in ("1. Ввод данных", "1) ввод данных", "1) Ввод сведений"):
            wrong = text.replace("1\\) Ввод\u00a0данных", altered)
            self.assertTrue(notes(wrong))
            self.assertTrue(list(layout(wrong)))
        self.assertTrue(notes(text.replace("#1-ввод", "#другой-ввод")))

    def test_nonstandard_list_and_wrong_child(self):
        text = "## Содержание\n[Раздел](#раздел)\n- 1\\. [Шаг](#шаг)\n## Раздел\n### Шаг"
        self.assertFalse(notes(text))
        self.assertTrue(notes(text.replace("[Шаг]", "[Ошибка]")))
        self.assertTrue(notes(text.replace("### Шаг", "#### Шаг")))

    def test_explicit_anchor_and_typo(self):
        t = '## Содержание\n- [Тема](#тема)\n  - [Поле](#field)\n## Тема\n<a id="field"></a>\nПоле'
        self.assertFalse(notes(t))
        self.assertTrue(notes(t.replace("#field", "#other")))
        self.assertTrue(notes(t.replace("[Тема]", "[Другое]")))

    def test_missing_nested_and_duplicate(self):
        t = "## Содержание\n- [А](#а)\n## А\n### Б\n#### В"
        self.assertTrue(any("H3" in x for x in notes(t)))
        self.assertTrue(any("Охват" in x and "H4" in x for x in notes(t)))
        self.assertTrue(notes(t.replace("## А", "- [А](#а)\n## А")))
        self.assertTrue(any("якорь" in s for s in notes("# А\n" + t)))

    def test_tip_tags_are_required_but_their_toc_link_is_optional(self):
        text = ("## Содержание\n- [Вопрос](#вопрос)\n- [Ответ](#ответ)\n"
                "## Вопрос\nЧто выбрать?\n## Ответ\nОтчет.\n## Теги\nотчеты")
        self.assertEqual(audit(text, tip=True), ([], []))
        self.assertFalse(list(layout(text)))
        self.assertTrue(list(layout(text.replace("[Ответ]", "[Ошибка]"))))
        self.assertTrue(audit(text.split("## Теги")[0], tip=True)[0])
        self.assertTrue(audit(text.removesuffix("отчеты"), tip=True)[0])

        linked = text.replace("## Вопрос", "- [Теги](#теги)\n## Вопрос")
        self.assertEqual(audit(linked, tip=True), ([], []))
        self.assertTrue(list(layout(linked.replace("[Теги]", "[Ошибка]"))))
        self.assertTrue(audit(linked.replace("#теги", "#ошибка"), tip=True)[1])

    def test_optional_tags_do_not_hide_other_missing_toc_links(self):
        text = ("## Содержание\n- [Ответ](#ответ)\n## Ответ\n### Теги\n"
                "## См. также\n## Материалы для изучения\n## Теги\nтест")
        self.assertEqual([msg.split("нет ссылки на ")[-1] for msg in notes(text)],
                         ["H3 «Теги»", "H2 «См. также»", "H2 «Материалы для изучения»"])

    def test_shifted_levels(self):
        t = "## Содержание\n- [А](#а)\n   - [Б](#б)\n#### А\n##### Б"
        self.assertEqual(len(notes(t)), 1)
        self.assertTrue(list(layout(t)))
        self.assertTrue(any("вложенность" in x for x in notes(t.replace("##### Б", "#### Б"))))
