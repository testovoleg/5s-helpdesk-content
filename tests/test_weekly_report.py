"""Регрессии недельного отчёта: переносы, черновики, исходники и формат портала."""
import importlib.util
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / ".scripts" / "weekly-report.py"
spec = importlib.util.spec_from_file_location("weekly_report", SCRIPT)
wr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wr)


class WeeklyReportTests(unittest.TestCase):
    def test_link_renames_do_not_count_as_edits_or_pending_drafts(self):
        blobs = {"link-before": 'См. [Один](a.md) и <a href="b">Два</a>.',
                 "link-after": 'См. [Раз](a.md#x) и <a href="b">Два новых</a>.'}
        with patch.dict(wr.BLOBS, blobs):
            key = ("articles", "p")
            old, new = [wr.Page("М", "p.md", sha, "", frozenset(), frozenset()) for sha in blobs]
            def diff():
                return wr.changes(SimpleNamespace(pages={key: old}), SimpleNamespace(pages={key: new}))[0]
            self.assertFalse(diff())
            self.assertFalse(any(wr.pending_edits(new, old)))
            new.images = frozenset({"pic"})
            self.assertEqual(diff(), {key})
            self.assertEqual(wr.brief_description(old, new), "обновлены иллюстрации.")

    def test_added_link_text_and_image_captions_still_count(self):
        blobs = {"base-link": "См. [А](a)", "extra-link": "См. [А](a) [Б](b)",
                 "new-text": "Откройте [Б](a)", "plain": "См. А",
                 "poster-a": "[![А](a.png)](v)", "poster-b": "[![Б](a.png)](v)"}
        with patch.dict(wr.BLOBS, blobs):
            self.assertEqual(len({wr.reader_text(sha) for sha in blobs}), len(blobs))

    def test_description_uses_changed_section_only(self):
        blobs = {"section-before": "## Вход\nШаг\n## Оплата\nСтарый текст",
                 "section-after": "## Вход\nШаг\n## Оплата\nНовый текст"}
        with patch.dict(wr.BLOBS, blobs):
            old, new = [wr.Page("М", "p.md", sha, "", frozenset(), frozenset()) for sha in blobs]
            self.assertEqual(wr.brief_description(old, new), "обновлён раздел «Оплата».")

    def test_transfer_and_draft_note_are_not_new_reader_work(self):
        source = "# Материал\n[Настройка](../old/page.md)"
        updated = "# Материал\n[Настройка](../../new/page.md)\n   > 🛠 Комментарий для черновика: уточнить"
        with patch.dict(wr.BLOBS, {"test-old": source, "test-new": updated}):
            old = wr.Page("Материал", "articles/a/p.md", "test-old", "", frozenset(), frozenset())
            new = wr.Page("Материал", "articles/b/p.md", "test-new", "", frozenset(), frozenset())
            key = ("articles", "p")
            self.assertEqual(wr.changes(SimpleNamespace(pages={key: old}), SimpleNamespace(pages={key: new})),
                             (set(), {key}))

    def test_later_draft_after_publication(self):
        with patch.dict(wr.BLOBS, {"test-staged": "Общее описание\nЕщё один шаг",
                                   "test-live": "Общее описание"}):
            draft = wr.Page("М", "p.md", "test-staged", "", frozenset({"a"}), frozenset())
            live = wr.Page("М", "p.md", "test-live", "", frozenset(), frozenset())
            added, removed = wr.pending_edits(draft, live)
            self.assertEqual(added, {"Ещё один шаг": 1, "a": 1})
            self.assertFalse(removed)

    def test_source_boundaries_and_overlapping_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "исходники"
            folder.mkdir()
            for name, day in (("до.png", 6), ("начало.png", 7), ("после.png", 14), ("заметка.txt", 8)):
                file = folder / name
                file.touch()
                stamp = datetime(2026, 12, day, tzinfo=wr.MOSCOW).timestamp()
                os.utime(file, (stamp, stamp))
            counts = wr.screenshot_counts([folder, folder.parent], date(2026, 12, 7), date(2026, 12, 14))
            self.assertEqual([n for _, n in counts], [1, 0])

    def test_portal_bold_link_and_escaped_author_text(self):
        self.assertEqual(wr.portable_markup("[**Отчёт**](https://example.org) <текст>"),
                         '<a href="https://example.org"><strong>Отчёт</strong></a> &lt;текст&gt;')
