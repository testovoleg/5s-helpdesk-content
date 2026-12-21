"""Тесты вспомогательных функций скриптов обслуживания.

Запуск из корня репозитория:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load_script(filename: str):
    spec = importlib.util.spec_from_file_location(
        filename.replace("-", "_").removesuffix(".py"), ROOT / ".scripts" / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gi = load_script("generate-index.py")
um = load_script("update-meta.py")
cc = load_script("check-content.py")


class EstimateMinutesTest(unittest.TestCase):
    def test_minutes_by_words(self):
        text = " ".join(["слово"] * 150)
        self.assertEqual(um.estimate_minutes(text), 1)
        self.assertEqual(um.estimate_minutes(text + " ещё"), 2)

    def test_screenshot_adds_ten_seconds(self):
        text = " ".join(["слово"] * 150) + " ![подпись](attachments/a.png)"
        self.assertEqual(um.estimate_minutes(text), 2)

    def test_markdown_markup_is_not_words(self):
        text = "**Жирный** текст [ссылка](https://example.com) `<b>`"
        self.assertEqual(um.estimate_minutes(text), 1)


class BuildBlockTest(unittest.TestCase):
    def test_table_with_reading_time(self):
        self.assertEqual(
            um.build_block("11 мин.", "25.08.2026", "Обновлено", "table"),
            "<table><tr><td><b>Время чтения:</b> 11 мин.</td>"
            "<td><b>Обновлено:</b> 25.08.2026</td></tr></table>",
        )

    def test_one_line_without_reading_time(self):
        self.assertEqual(
            um.build_block(None, "24.08.2026", "Обновлено", "one"),
            "*Обновлено 24.08.2026*",
        )

    def test_two_lines(self):
        self.assertEqual(
            um.build_block(None, "24.08.2026", "Создано", "two"),
            "**Создано:** 24.08.2026",
        )


class ExtractMetaTest(unittest.TestCase):
    def write(self, text: str) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "a.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_table(self):
        path = self.write(
            "# Заголовок\n\n<table><tr><td><b>Время чтения:</b> 11 мин.</td>"
            "<td><b>Обновлено:</b> 25.08.2026</td></tr></table>\n"
        )
        meta = gi.extract_meta(path)
        self.assertEqual(meta["updated_at"], "2026-08-25")
        self.assertEqual(meta["reading_time"], 11)
        self.assertEqual(meta["date_kind"], "updated")

    def test_one_line(self):
        path = self.write("# Заголовок\n\n*5 мин. · Создано 01.02.2026*\n")
        meta = gi.extract_meta(path)
        self.assertEqual(meta["updated_at"], "2026-02-01")
        self.assertEqual(meta["reading_time"], 5)
        self.assertEqual(meta["date_kind"], "created")

    def test_two_lines(self):
        path = self.write(
            "# Заголовок\n\n**Время чтения:** 3 мин.  \n**Обновлено:** 07.09.2026\n"
        )
        meta = gi.extract_meta(path)
        self.assertEqual(meta["updated_at"], "2026-09-07")
        self.assertEqual(meta["reading_time"], 3)

    def test_test_time(self):
        path = self.write(
            "# Тест\n\n"
            "<table><tr><td><b>Время прохождения:</b> 30 мин.</td></tr></table>\n"
        )
        self.assertEqual(gi.extract_meta(path)["test_time"], 30)

        unlimited = self.write(
            "# Тест\n\n"
            "<table><tr><td><b>Время прохождения:</b> не ограничено</td></tr></table>\n"
        )
        self.assertIsNone(gi.extract_meta(unlimited)["test_time"])


class HistoryTest(unittest.TestCase):
    def test_new_date_is_added(self):
        old = [{"date": "2026-10-27", "kind": "updated"}]
        self.assertEqual(
            gi.merge_history(old, "2026-10-29", "updated"),
            [
                {"date": "2026-10-27", "kind": "updated"},
                {"date": "2026-10-29", "kind": "updated"},
            ],
        )

    def test_rolled_back_date_drops_later_entries(self):
        old = [
            {"date": "2026-10-27", "kind": "updated"},
            {"date": "2026-10-29", "kind": "updated"},
        ]
        self.assertEqual(
            gi.merge_history(old, "2026-10-27", "created"),
            [{"date": "2026-10-27", "kind": "created"}],
        )


class FileHelpersTest(unittest.TestCase):
    def test_blob_sha_normalizes_crlf(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "a.md"
        path.write_bytes(b"hello\r\n")
        expected = hashlib.sha1(b"blob 6\0hello\n").hexdigest()
        self.assertEqual(gi.blob_sha(path), expected)

    def test_read_order_skips_comments_hidden_and_preserves_paths(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        order = Path(folder.name) / ".order"
        order.write_text("# id: section\n\nA\n- B\n../c\n", encoding="utf-8")
        self.assertEqual(gi.read_order(Path(folder.name)), ["A", "../c"])


class LinkParserTest(unittest.TestCase):
    def test_balanced_parentheses_in_path(self):
        url = "../Ошибка%20код%209%20(служба%20Dual)/file.md"
        links = list(cc.iter_links(f"[текст]({url})"))
        self.assertEqual(links, [(1, url, False)])

    def test_title_is_dropped(self):
        self.assertEqual(list(cc.iter_links('[x](a.md "заголовок")'))[0][1], "a.md")

    def test_images_are_marked(self):
        self.assertEqual(list(cc.iter_links("![alt](a.png)"))[0][2], True)

    def test_code_is_masked(self):
        text = "```\n[x](missing.md)\n```\n[y](ok.md)"
        masked = cc.mask_code(text)
        self.assertNotIn("missing.md", masked)
        self.assertIn("ok.md", masked)

    def test_anchor_slug_keeps_double_hyphen(self):
        found = cc.anchors('## Работа с документами "Приобретение товаров / в пути"')
        self.assertIn("работа-с-документами-приобретение-товаров--в-пути", found)

    def test_duplicate_heading_gets_suffix(self):
        found = cc.anchors("# Печать этикеток\n\n## Печать этикеток")
        self.assertIn("печать-этикеток", found)
        self.assertIn("печать-этикеток-1", found)

    def test_explicit_anchor(self):
        self.assertIn("param_serv", cc.anchors('<a id="param_serv"></a>\n## Раздел'))

    def test_poster_image_inside_link(self):
        links = cc.iter_links("[![подпись](attachments/video-1.png)](https://x/y.mp4)")
        self.assertIn((1, "attachments/video-1.png", True), links)
        self.assertIn((1, "https://x/y.mp4", False), links)


class StagedMaterialsTest(unittest.TestCase):
    def test_only_existing_materials_are_kept(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "tips" / "A").mkdir(parents=True)
        (root / "tips" / "A" / "a.md").write_text("# A\n", encoding="utf-8")
        old_root = um.ROOT
        um.ROOT = root
        self.addCleanup(lambda: setattr(um, "ROOT", old_root))
        result = um.relevant_staged(
            ["tips/A/a.md", "README.md", "lessons/b.md", "other/x.md"]
        )
        self.assertEqual(
            [p.relative_to(root).as_posix() for p in result], ["tips/A/a.md"]
        )


class IndexContentTest(unittest.TestCase):
    def test_generated_at_is_ignored(self):
        self.assertTrue(
            gi.same_content(
                {"generated_at": "2026-11-25T10:00:00+03:00", "count": 1},
                {"generated_at": "2026-11-25T11:00:00+03:00", "count": 1},
            )
        )

    def test_content_change_is_detected(self):
        self.assertFalse(
            gi.same_content(
                {"generated_at": "2026-11-25T10:00:00+03:00", "count": 1},
                {"generated_at": "2026-11-25T10:00:00+03:00", "count": 2},
            )
        )

    def test_non_dict_is_not_equal(self):
        self.assertFalse(gi.same_content([], {"count": 1}))

    def test_borrowed_order_is_independent_of_directory_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tips/Main/Tip").mkdir(parents=True)
            files = []
            for section, prefix in [("Z", "First\n"), ("A", "")]:
                order = root / "tips" / section / ".order"
                order.parent.mkdir()
                order.write_text(prefix + "../Main/Tip\n", encoding="utf-8")
                files.append(order)
            with mock.patch.multiple(gi, ROOT=root, CONTENT_ROOTS=("tips",)), \
                    mock.patch.object(Path, "rglob", return_value=files):
                self.assertEqual(gi.collect_borrowed(), {"tips/Main/Tip": [
                    {"path": "tips/A", "order": 0}, {"path": "tips/Z", "order": 1},
                ]})


class IndexStructureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = self.root / "index.json"
        scripts = self.root / ".scripts"
        scripts.mkdir()
        for name in ("generate-index.py", "check-content.py"):
            shutil.copyfile(ROOT / ".scripts" / name, scripts / name)

    def run_script(self, script, *flags, code=0):
        result = subprocess.run([sys.executable, "-X", "utf8", ".scripts/" + script, *flags],
                                cwd=self.root, capture_output=True, encoding="utf-8")
        output = result.stdout + result.stderr
        self.assertNotIn("Traceback", output)
        self.assertEqual(result.returncode, code, output)
        return output

    def test_invalid_index_is_reported_without_overwriting_it(self):
        for raw in ("[", "[]", "null", "{}", '{"materials": null}', '{"materials": [42]}'):
            with self.subTest(raw=raw):
                self.index.write_text(raw, encoding="utf-8")
                for flags in (("--check",), ()):
                    output = self.run_script("generate-index.py", *flags, code=1)
                    self.assertIn("index.json", output)
                    self.assertEqual(self.index.read_text(encoding="utf-8"), raw)

    def test_invalid_nested_fields_are_identified(self):
        self.run_script("generate-index.py")
        index = json.loads(self.index.read_text(encoding="utf-8"))
        item = dict(path="tips/A", file="a.md", type="tips", id="a", sha="abc", title="A",
                    order=0, added_at="2026-12-01", updated_at="2026-12-02")
        section = dict(path="tips/G", name="G", order=0)
        for changes, field in [
            ({"materials": [{}]}, "materials[0].path"),
            ({"materials": [dict(item, sha=[])]}, "materials[0].sha"),
            ({"materials": [dict(item, updated_at="2026-02-30")]}, "materials[0].updated_at"),
            ({"materials": [dict(item, history=[None])]}, "materials[0].history[0]"),
            ({"materials": [dict(item, history=[{"date": []}])]}, "history[0].date"),
            ({"materials": [dict(item, history=[{"date": "2026-12-01"}])]}, "history[0].kind"),
            ({"materials": [dict(item, also_in=[{}])]}, "also_in[0].path"),
            ({"sections": {"tips": [dict(section, sections=1)]}}, "sections.tips[0].sections"),
            ({"redirects": [{"from": "a"}]}, "redirects[0].to"),
            ({"count": False}, "count"),
            ({"count": 1}, "count"),
        ]:
            with self.subTest(field=field):
                if "materials" in changes:
                    changes["count"] = len(changes["materials"])
                self.index.write_text(json.dumps({**index, **changes}), encoding="utf-8")
                self.assertIn(field, self.run_script("generate-index.py", "--check", code=1))

    def test_content_check_reports_bad_sections_without_traceback(self):
        self.run_script("generate-index.py")
        index = json.loads(self.index.read_text(encoding="utf-8"))
        index["sections"]["tips"] = [None]
        self.index.write_text(json.dumps(index), encoding="utf-8")
        output = self.run_script("check-content.py", "--stats", "--see-also", code=1)
        self.assertIn("sections.tips[0]", output)

    def test_missing_then_current_then_stale(self):
        self.run_script("generate-index.py", "--check", code=1)
        self.assertFalse(self.index.exists())
        self.run_script("generate-index.py")
        original = self.index.read_bytes()
        self.run_script("generate-index.py", "--check")
        self.run_script("generate-index.py")
        self.assertEqual(self.index.read_bytes(), original)
        (self.root / "tips/New").mkdir(parents=True)
        self.assertIn("устарел", self.run_script("generate-index.py", "--check", code=1))
        self.assertEqual(self.index.read_bytes(), original)
        self.run_script("generate-index.py")
        self.run_script("generate-index.py", "--check")

    def test_rebuild_keeps_history_and_rejects_invalid_dates(self):
        doc = self.root / "articles/A/a.md"
        doc.parent.mkdir(parents=True)
        doc.write_text("# A\n**Создано:** 01.12.2026\n", encoding="utf-8")
        self.run_script("generate-index.py")
        first = json.loads(self.index.read_text(encoding="utf-8"))["materials"][0]
        doc.write_text("# A\n**Обновлено:** 02.12.2026\n", encoding="utf-8")
        self.run_script("generate-index.py")
        saved = self.index.read_bytes()
        item = json.loads(saved)["materials"][0]
        self.assertEqual(item["added_at"], first["added_at"])
        self.assertEqual(item["history"], [{"date": "2026-12-01", "kind": "created"},
                                          {"date": "2026-12-02", "kind": "updated"}])
        doc.write_text("# A\n**Обновлено:** 32.12.2026\n", encoding="utf-8")
        self.assertIn("updated_at", self.run_script("generate-index.py", code=1))
        self.assertEqual(self.index.read_bytes(), saved)


class TipSectionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        old_root = cc.ROOT
        cc.ROOT = self.root
        self.addCleanup(lambda: setattr(cc, "ROOT", old_root))

        for rel in (
            "tips/G/tip-a/tip-a.md",
            "tips/G/tip-b/tip-b.md",
            "articles/G/art-1/art-1.md",
            "lessons/C/les-1/les-1.md",
        ):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# Заголовок\n", encoding="utf-8")

    def test_valid_sections_pass(self):
        tip_a = self.root / "tips/G/tip-a/tip-a.md"
        tip_a.write_text(
            "# Совет A\n\n## См. также\n\n- [B](../tip-b/tip-b.md)\n\n"
            "## Материалы для изучения\n\n- [S](../../../articles/G/art-1/art-1.md)\n"
            "- [L](../../../lessons/C/les-1/les-1.md)\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        cc.check_tip_sections(tip_a, errors)
        self.assertEqual(errors, [])

    def test_wrong_section_types_and_overlap_fail(self):
        tip_a = self.root / "tips/G/tip-a/tip-a.md"
        tip_a.write_text(
            "# Совет A\n\n## См. также\n\n"
            "- [A](tip-a.md)\n"
            "- [B](../tip-b/tip-b.md)\n"
            "- [Art](../../../articles/G/art-1/art-1.md)\n\n"
            "## Материалы для изучения\n\n"
            "- [B](../tip-b/tip-b.md)\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        cc.check_tip_sections(tip_a, errors)
        joined = "\n".join(errors)
        self.assertIn("ссылка на самого себя", joined)
        self.assertIn("только советы", joined)
        self.assertIn("только статьи и уроки", joined)
        self.assertIn("указан и в «См. также», и в «Материалах для изучения»", joined)

    def test_see_also_candidates_respect_unpublished(self):
        for name in ("art-rare", "art-2"):
            p = self.root / f"articles/G/{name}/{name}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# Статья\n", encoding="utf-8")
        for extra in ("tip-c", "tip-d", "tip-draft"):
            p = self.root / f"tips/G/{extra}/{extra}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"# {extra}\n", encoding="utf-8")

        (self.root / "tips/G/tip-a/tip-a.md").write_text(
            "# Совет A\n\n## Материалы для изучения\n\n"
            "- [R](../../../articles/G/art-rare/art-rare.md)\n\n"
            "## Теги\n\nуникальный-тег\n",
            encoding="utf-8",
        )
        (self.root / "tips/G/tip-b/tip-b.md").write_text(
            "# Совет B\n\n## См. также\n\n- [A](../tip-a/tip-a.md)\n\n"
            "## Материалы для изучения\n\n"
            "- [R](../../../articles/G/art-rare/art-rare.md)\n\n"
            "## Теги\n\nуникальный-тег\n",
            encoding="utf-8",
        )
        (self.root / "tips/G/tip-draft/tip-draft.md").write_text(
            "# Черновик\n\n## См. также\n\n- [A](../tip-a/tip-a.md)\n\n"
            "## Материалы для изучения\n\n"
            "- [R](../../../articles/G/art-rare/art-rare.md)\n\n"
            "## Теги\n\nуникальный-тег\n",
            encoding="utf-8",
        )
        (self.root / ".unpublished").write_text("tips/G/tip-draft\n", encoding="utf-8")

        materials = list(cc.material_dirs())
        results = cc.find_see_also_candidates(materials, only_missing=True, min_score=5.0)
        by_path = {path: cands for path, _, cands in results}
        self.assertIn("tips/G/tip-a/tip-a.md", by_path)
        titles = [t for _, t, _ in by_path["tips/G/tip-a/tip-a.md"]]
        self.assertIn("Совет B", titles)
        self.assertNotIn("Черновик", titles)

    def test_exclusions_filter_only_the_reviewed_pair_before_ranking(self):
        for name in ("tip-b", "tip-c"):
            md = self.root / f"tips/G/{name}/{name}.md"
            md.parent.mkdir(exist_ok=True)
            md.write_text(f"# {name}\n\n## См. также\n\n- [A](../tip-a/tip-a.md)\n", encoding="utf-8")
        materials = list(cc.material_dirs())
        path = self.root / ".see-also-exclusions"

        def candidates():
            result = cc.find_see_also_candidates(materials, min_score=5.0, limit=1)
            return [title for _, _, group in result for _, title, _ in group]

        self.assertEqual(candidates(), ["tip-b"])
        path.write_text("# причина\n\ntip-b | tip-a # проверено\n", encoding="utf-8-sig")
        self.assertEqual(candidates(), ["tip-c"])
        for name in ("tip-a", "tip-b"):
            # При нулевом пороге видны все пары, кроме уже связанных и исключённых.
            direct = cc.find_see_also_candidates(
                materials, only_missing=False, target_filter=name, min_score=0,
            )
            reverse = cc.find_reverse_see_also_for_new_tips(
                materials, target_filter=name, min_score=0,
            )
            self.assertEqual([title for _, title, _ in direct[0][2]], ["tip-c"])
            expected = [] if name == "tip-a" else ["tip-c"]
            self.assertEqual([r[1] for _, _, group in reverse for r in group], expected)
        reverse = cc.find_reverse_see_also_for_new_tips(
            materials, new_tip_paths={self.root / "tips/G/tip-b/tip-b.md"}, min_score=5.0,
        )
        self.assertEqual(reverse, [])
        path.write_text("# tip-b | tip-a\n", encoding="utf-8")
        self.assertEqual(candidates(), ["tip-b"])

    def test_exclusions_report_bad_lines_and_keep_valid_pairs(self):
        (self.root / ".see-also-exclusions").write_text(
            "tip-a | tip-b\ntip-b | tip-a\ntip-a | tip-a\ntip-a | art-1\ntip-a |\ntip-a tip-b\n",
            encoding="utf-8",
        )
        warnings = []
        pairs = cc.load_see_also_exclusions(list(cc.material_dirs()), warnings)
        a, b = [(self.root / f"tips/G/{name}/{name}.md").resolve() for name in ("tip-a", "tip-b")]
        self.assertEqual(pairs, {(a, b), (b, a)})
        self.assertEqual([w.split(":")[1] for w in warnings], ["2", "3", "4", "5", "6"])
        self.assertIn("art-1", warnings[2])

    def test_reverse_see_also_checks_existing_tips_even_with_see_also(self):
        art = self.root / "articles/G/art-rare/art-rare.md"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_text("# Статья\n", encoding="utf-8")
        for extra in ("tip-c", "tip-d", "tip-new"):
            p = self.root / f"tips/G/{extra}/{extra}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"# {extra}\n", encoding="utf-8")

        # Совет B уже имеет «См. также» (на C), но ещё не ссылается на новый Совет New
        tip_b = self.root / "tips/G/tip-b/tip-b.md"
        tip_b.write_text(
            "# Совет B\n\n## См. также\n\n- [C](../tip-c/tip-c.md)\n\n"
            "## Материалы для изучения\n\n"
            "- [R](../../../articles/G/art-rare/art-rare.md)\n\n"
            "## Теги\n\nуникальный-тег\n",
            encoding="utf-8",
        )
        tip_new = self.root / "tips/G/tip-new/tip-new.md"
        tip_new.write_text(
            "# Новый совет\n\n## См. также\n\n- [B](../tip-b/tip-b.md)\n\n"
            "## Материалы для изучения\n\n"
            "- [R](../../../articles/G/art-rare/art-rare.md)\n\n"
            "## Теги\n\nуникальный-тег\n",
            encoding="utf-8",
        )

        materials = list(cc.material_dirs())
        rev = cc.find_reverse_see_also_for_new_tips(
            materials, new_tip_paths={tip_new}, min_score=5.0
        )
        self.assertEqual(len(rev), 1)
        targets = [title for _, title, _, _ in rev[0][2]]
        self.assertIn("Совет B", targets)


class CheckContentModesTest(unittest.TestCase):
    def test_reports_are_optional_and_broken_links_still_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / ".scripts"
            scripts.mkdir()
            for name in ("check-content.py", "generate-index.py"):
                shutil.copyfile(ROOT / ".scripts" / name, scripts / name)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            folder = root / "articles" / "example"
            attachments = folder / "attachments"
            attachments.mkdir(parents=True)
            (folder / "example.md").write_text("# Example\n\n**Создано:** 01.12.2026\n", encoding="utf-8")
            (attachments / "tracked.txt").touch()
            (attachments / "local.txt").touch()
            subprocess.run(["git", "add", "--", "articles/example/attachments/tracked.txt"],
                           cwd=root, check=True)
            subprocess.run([sys.executable, scripts / "generate-index.py"],
                           cwd=root, check=True, capture_output=True)

            def check(*flags):
                return subprocess.run([sys.executable, scripts / "check-content.py", *flags],
                                      cwd=root, capture_output=True, encoding="utf-8")

            for flags in ((), ("--stats",), ("--see-also",), ("--stats", "--see-also")):
                with self.subTest(flags=flags):
                    result = check(*flags)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("вложение без ссылок: articles/example/attachments/tracked.txt", result.stdout)
                    self.assertEqual("вложений без ссылок вне git: 1" in result.stdout, "--stats" in flags)
                    self.assertEqual("Кандидаты для «См. также»" in result.stdout, "--see-also" in flags)
                    self.assertIn("ошибок — 0, предупреждений — 1", result.stdout)

            notes = root / "whats-new"
            notes.mkdir()
            (notes / "note.md").write_text("[Example](missing.md)\n", encoding="utf-8")
            result = check()
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("whats-new/note.md:1: ссылка ведёт в никуда: missing.md", result.stdout)
            self.assertIn("ошибок — 1, предупреждений — 1", result.stdout)


class UpdateMetaLabelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        old_root = um.ROOT
        um.ROOT = self.root
        self.addCleanup(lambda: setattr(um, "ROOT", old_root))
        um._HEAD_IDS = None

    def _write_article(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_same_day_edit_keeps_created_label(self):
        rel = "articles/G/art-1/art-1.md"
        old_text = (
            "# Статья\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Создано:</b> 04.12.2026</td></tr></table>\n\n"
            "Первый текст.\n"
        )
        new_text = old_text + "\nДополнение в тот же день.\n"
        path = self._write_article(rel, new_text)

        with mock.patch.object(um, "head_version", return_value=old_text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "art-1")}):
            um.apply(path, date(2026, 12, 4))

        self.assertIn("<b>Создано:</b> 04.12.2026", path.read_text(encoding="utf-8"))

    def test_next_day_edit_switches_published_article_to_updated(self):
        rel = "articles/G/art-1/art-1.md"
        old_text = (
            "# Статья\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Создано:</b> 04.12.2026</td></tr></table>\n\n"
            "Первый текст.\n"
        )
        path = self._write_article(rel, old_text + "\nДополнение на следующий день.\n")

        with mock.patch.object(um, "head_version", return_value=old_text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "art-1")}):
            um.apply(path, date(2026, 12, 5))

        self.assertIn("<b>Обновлено:</b> 05.12.2026", path.read_text(encoding="utf-8"))

    def test_unpublished_draft_keeps_created_label_across_days(self):
        (self.root / ".unpublished").write_text("articles/G/draft-1\n", encoding="utf-8")
        rel = "articles/G/draft-1/draft-1.md"
        old_text = (
            "# Черновик\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Создано:</b> 03.12.2026</td></tr></table>\n\n"
            "Первый текст.\n"
        )
        path = self._write_article(rel, old_text + "\nДоработка черновика.\n")

        with mock.patch.object(um, "head_version", return_value=old_text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "draft-1")}):
            um.apply(path, date(2026, 12, 4))

        result = path.read_text(encoding="utf-8")
        self.assertIn("<b>Создано:</b> 03.12.2026", result)
        self.assertIn("<sub>Черновик обновлен: 04.12.2026</sub>", result)

    def test_new_unpublished_draft_has_no_draft_updated_line(self):
        (self.root / ".unpublished").write_text("articles/G/draft-new\n", encoding="utf-8")
        rel = "articles/G/draft-new/draft-new.md"
        text = "# Новый черновик\n\nПервый текст.\n"
        path = self._write_article(rel, text)

        with mock.patch.object(um, "head_version", return_value=None), \
             mock.patch.object(um, "head_ids", return_value={("articles", "other")}):
            um.apply(path, date(2026, 12, 4))

        result = path.read_text(encoding="utf-8")
        self.assertIn("<b>Создано:</b> 04.12.2026", result)
        self.assertNotIn("Черновик обновлен", result)

    def test_published_article_drops_draft_updated_line(self):
        rel = "articles/G/art-1/art-1.md"
        old_text = (
            "# Статья\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Создано:</b> 03.12.2026</td></tr></table>\n\n"
            "<sub>Черновик обновлен: 04.12.2026</sub>\n\n"
            "Первый текст.\n"
        )
        path = self._write_article(rel, old_text + "\nПравка при выходе.\n")

        with mock.patch.object(um, "head_version", return_value=old_text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "art-1")}):
            um.apply(path, date(2026, 12, 5))

        result = path.read_text(encoding="utf-8")
        self.assertIn("<b>Обновлено:</b> 05.12.2026", result)
        self.assertNotIn("Черновик обновлен", result)

    def test_from_git_unpublished_draft_sets_draft_updated_line(self):
        (self.root / ".unpublished").write_text("articles/G/draft-1\n", encoding="utf-8")
        rel = "articles/G/draft-1/draft-1.md"
        text = (
            "# Черновик\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Обновлено:</b> 04.12.2026</td></tr></table>\n\n"
            "Текст.\n"
        )
        path = self._write_article(rel, text)

        with mock.patch.object(um, "head_version", return_value=text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "draft-1")}), \
             mock.patch.object(um, "content_history", return_value=[date(2026, 12, 3), date(2026, 12, 4)]):
            um.apply(path, date(2026, 12, 4), from_git=True)

        result = path.read_text(encoding="utf-8")
        self.assertIn("<b>Создано:</b> 03.12.2026", result)
        self.assertIn("<sub>Черновик обновлен: 04.12.2026</sub>", result)

    def test_transferred_unpublished_draft_stays_updated(self):
        (self.root / ".unpublished").write_text("articles/G/draft-old\n", encoding="utf-8")
        rel = "articles/G/draft-old/draft-old.md"
        old_text = (
            "# Перенос\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Обновлено:</b> 10.09.2026</td></tr></table>\n\n"
            "<sub>Источник: https://www.5systems.ru/help/draft-old</sub>\n\n"
            "Текст.\n"
        )
        path = self._write_article(rel, old_text + "\nПравка.\n")

        with mock.patch.object(um, "head_version", return_value=old_text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "draft-old")}):
            um.apply(path, date(2026, 12, 4))

        result = path.read_text(encoding="utf-8")
        self.assertIn("<b>Обновлено:</b> 04.12.2026", result)
        self.assertNotIn("Черновик обновлен", result)

    def test_from_git_same_day_commits_keep_created(self):
        rel = "articles/G/art-1/art-1.md"
        text = (
            "# Статья\n\n"
            "<table><tr><td><b>Время чтения:</b> 3 мин.</td><td><b>Обновлено:</b> 04.12.2026</td></tr></table>\n\n"
            "Текст.\n"
        )
        path = self._write_article(rel, text)

        with mock.patch.object(um, "head_version", return_value=text), \
             mock.patch.object(um, "head_ids", return_value={("articles", "art-1")}), \
             mock.patch.object(um, "content_history", return_value=[date(2026, 12, 4), date(2026, 12, 4)]):
            um.apply(path, date(2026, 12, 4), from_git=True)

        self.assertIn("<b>Создано:</b> 04.12.2026", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
