"""Offline regression tests for data loss, CLI integration and import order."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "webpanel"), str(ROOT / "tests")]

from novelkit import align, glossary, llm, rag, storage  # noqa: E402
from scripts import check, refine, retranslate, split_epub, translate  # noqa: E402
from services import credentials, editor, glossary_edit, import_epub, library, snippets, works  # noqa: E402
from test_local_api import start_server  # noqa: E402
from test_novelkit import FakeClient, FakeResponse  # noqa: E402


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "书"
        self.work.mkdir()
        self.origin = self.work / "1_origin.txt"
        self.english = self.work / "1_translated.txt"
        self.origin.write_text("门开了。\n风吹走了树叶。\n门又开了。", encoding="utf-8")
        self.english.write_bytes(b"The door opened.\r\n\r\nThe wind scattered leaves.\r\nThe door opened.\r\n")
        self.global_file = self.root / "global.json"

    def terms(self):
        return glossary.GlossaryStore(str(self.work), str(self.global_file))


class Persistence(Workspace):
    def test_backup_failure_aborts_edit_and_delete_before_first_unlink(self):
        files = {p: p.read_bytes() for p in self.work.iterdir()}
        with patch.object(storage, "backup", side_effect=OSError("disk full")):
            with self.assertRaises(editor.EditorError):
                editor.save_text(self.work, 1, "origin", "edit")
        with patch.object(storage, "backup", side_effect=["first.bak", OSError("disk full")]):
            with self.assertRaises(editor.EditorError):
                editor.delete_chapter(self.work, 1)
        self.assertEqual({p: p.read_bytes() for p in self.work.iterdir()}, files)

    def test_stale_save_delete_and_model_write(self):
        previous = storage.version(self.work, 1)
        result = editor.save_text(self.work, 1, "translated", "Updated.", expected=previous)
        self.assertNotEqual(previous, result["version"])
        with self.assertRaises(storage.Conflict):
            editor.save_text(self.work, 1, "origin", "old edit", expected=previous)
        with self.assertRaises(storage.Conflict):
            editor.delete_chapter(self.work, 1, expected=previous)
        with self.assertRaises(storage.Conflict):
            with storage.translation_commit(self.work, 1, previous, "Late."):
                self.fail("stale job must not update metadata")
        self.assertEqual(self.english.read_text(), "Updated.")
        self.assertEqual(next((self.root / ".pending").glob("*.txt")).read_text(), "Late.")

    def test_rename_moves_prompts_and_trash_does_not_reuse_them(self):
        with patch.object(snippets, "SNIPPETS_PATH", self.root / "snippets.json"):
            snippets.save("书", "refine", "保留语气")
            works.rename(self.work, "新书", root=self.root)
            self.assertEqual(snippets.get("新书", "refine"), "保留语气")
            self.assertEqual(snippets.get("书", "refine"), "")
            result = works.delete(self.root / "新书", root=self.root)
            self.assertEqual(snippets.get("新书", "refine"), "")
            self.assertEqual(snippets.get(result["trash_path"], "refine"), "保留语气")

    def test_corrupt_prompts_cancel_save_and_roll_back_rename(self):
        path = self.root / "snippets.json"
        path.write_bytes(b'{"incomplete"')
        with patch.object(snippets, "SNIPPETS_PATH", path):
            with self.assertRaises(OSError):
                snippets.save("书", "refine", "改动")
            with self.assertRaises(works.WorkError):
                works.rename(self.work, "新书", root=self.root)
        self.assertTrue(self.origin.exists())
        self.assertFalse((self.root / "新书").exists())
        self.assertEqual(path.read_bytes(), b'{"incomplete"')

    def test_rename_cannot_resurrect_old_book(self):
        before = storage.version(self.work, 1)
        works.rename(self.work, "新书", root=self.root)
        with self.assertRaises(storage.Conflict):
            with storage.translation_commit(self.work, 1, before, "Late."):
                self.fail()
        self.assertFalse(self.work.exists())
        self.assertTrue((self.root / "新书/1_origin.txt").exists())

    def test_stale_review_must_not_replace_an_existing_report(self):
        revision = storage.version(self.work, 1)
        output = self.work / "1_review.txt"
        output.write_text("previous review")
        self.origin.write_text("已修改", encoding="utf-8")
        with self.assertRaises(storage.Conflict):
            check._publish(str(output), "stale review", (1, revision))
        self.assertEqual(output.read_text(), "previous review")

    def test_reserved_name_and_last_chapter(self):
        for name in ["data", "works", ".trash", ".pending", "webpanel"]:
            self.assertFalse(works.valid_work_name(name))
        editor.delete_chapter(self.work, 1)
        self.assertTrue(library.is_work_dir(self.work))
        self.assertEqual(editor.inventory(self.work)["numbers"], [])
        editor.save_text(self.work, 0, "origin", "简介", create=True)
        self.assertEqual(editor.inventory(self.work)["numbers"], [0])

    def test_secrets_and_failed_config_backup(self):
        path = self.root / ".env"
        path.write_text("API_KEY=abc\n# comment\n")
        with patch.object(credentials, "ENV_PATH", path):
            self.assertNotIn("abc", json.dumps(credentials.status()))
            self.assertNotIn("abc", json.dumps(credentials.save({"API_KEY": "abc", "dry_run": True})))
            self.assertFalse(credentials.save({"API_KEY": "a\nb"})["ok"])
            (self.root / ".env.bak").mkdir()
            with self.assertRaises(OSError):
                credentials.save({"API_KEY": "new"})
        self.assertEqual(path.read_text(), "API_KEY=abc\n# comment\n")

    def test_same_mtime_still_invalidates_alignment_and_annotations(self):
        before = self.english.stat()
        first = library.read_chapter(self.work, 1)
        first["rows"][0]["note"] = {"reason": "stale"}
        self.assertIsNone(library.read_chapter(self.work, 1)["rows"][0]["note"])
        self.english.write_bytes(self.english.read_bytes().replace(b"door", b"gate"))
        os.utime(self.english, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertIn("gate", library.read_chapter(self.work, 1)["rows"][0]["en"])

    def test_duplicate_paragraphs_in_both_edit_paths(self):
        raw = self.english.read_bytes().decode()
        paras = align.split_paragraphs(raw)
        rows = library.read_chapter(self.work, 1)["rows"]
        for n in [1, 3]:
            wanted = list(paras)
            wanted[n - 1] = "Changed."
            with self.subTest(row=n):
                plan = refine.segment_plan(rows, [n])
                output, _, count = refine.apply_revisions(
                    paras, rows, plan, {n: {"text": "Changed."}}, original_text=raw)
                other, replaced = retranslate.merge_translations(
                    rows, paras, [(n, rows[n - 1])], {n: "Changed."}, raw=raw)
                self.assertEqual((count, replaced), (1, 1))
                self.assertEqual(align.split_paragraphs(output), wanted)
                self.assertEqual(output, other)
                self.assertEqual(output.count("\r\n"), raw.count("\r\n"))

    def test_insertions_around_multiline_spans(self):
        rows = [{"en_parts": p} for p in [[], ["A", "B"], [], ["C"], [], []]]
        replacements = {1: ["Start"], 2: ["D"], 3: ["E"], 5: ["F"], 6: ["G"]}
        raw = "A\r\nB\r\n\r\n  C  \r\n"
        result = align.merge_rows(rows, ["A", "B", "C"], replacements, raw=raw)
        self.assertEqual(align.split_paragraphs(result), ["Start", "D", "E", "C", "F", "G"])
        self.assertIn("  C  ", result)
        with self.assertRaises(ValueError):
            align.merge_rows(rows, ["old"], replacements)


class Terminology(Workspace):
    def add(self, scope, translation, **opts):
        return glossary_edit.add_term(self.work, str(self.global_file), term="小舟",
                                      translation=translation, scope=scope, **opts)

    def test_manual_term_survives_rebuild_and_cannot_be_overridden_by_model(self):
        self.assertTrue(self.add("chapter", "Rowboat", chapter=1)["ok"])
        store = self.terms()
        self.assertEqual(store.merged_for_translation(1)["fixed_terms"]["小舟"], "Rowboat")
        clean, conflicts = store.sanitize_chapter(1, {"fixed_terms": {"小舟": "Boat"}}, allow_changes=True)
        self.assertEqual(conflicts[0]["action"], "ignored")
        store.save_chapter(1, clean, merge=False)
        self.assertEqual(self.terms().merged_up_to(2)["fixed_terms"]["小舟"], "Rowboat")

    def test_accepted_model_correction_updates_first_source(self):
        store = self.terms()
        store.save_chapter(0, {"fixed_terms": {"小舟": "Boat"}})
        store.merged_for_translation(1)
        clean, conflicts = store.sanitize_chapter(1, {"fixed_terms": {"小舟": "Rowboat"}}, allow_changes=True)
        store.save_chapter(1, clean, conflicts=conflicts)
        fresh = self.terms()
        self.assertEqual(fresh.merged_up_to(2)["fixed_terms"]["小舟"], "Rowboat")
        self.assertEqual(fresh.established("fixed_terms", "小舟"), (0, "Rowboat"))

    def test_live_priority_does_not_use_a_stale_tracker(self):
        self.assertTrue(self.add("chapter", "Boat", chapter=1)["ok"])
        self.assertTrue(self.add("global", "Global")["ok"])
        self.assertTrue(self.add("work", "Local")["ok"])
        (self.work / "global_glossary_tracker.json").write_text("{}")
        with patch.object(library, "global_glossary_path", return_value=self.global_file):
            terms = library.chapter_terms(self.work, "小舟", library.read_glossary(self.work, 1))
            self.assertEqual(terms[0]["translation"], "Local")
            self.assertTrue(glossary_edit.delete_term(
                self.work, str(self.global_file), term="小舟", category="fixed_terms", scope="work")["ok"])
            self.assertEqual(library.active_tracker(self.work)["fixed_terms"]["小舟"]["value"], "Global")

    def test_contextual_deletion_affects_only_one_sense_in_one_scope(self):
        for scope, context, translation in [("work", "人名", "Xiaozhou"), ("chapter", "交通", "Boat"),
                                            ("global", "特指", "Skiff")]:
            result = self.add(scope, translation, chapter=0, category="contextual_terms", context=context)
            self.assertTrue(result["ok"], result)
        record = self.terms().build_tracker(include_sources=True)["contextual_terms"]["小舟"]
        self.assertEqual(record["sources"], {"人名": -2, "特指": -1, "交通": 0})
        result = glossary_edit.delete_term(self.work, str(self.global_file), term="小舟", context="交通",
                                           category="contextual_terms", scope="chapter", chapter=0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.terms().merged_up_to(1)["contextual_terms"]["小舟"],
                         {"人名": "Xiaozhou", "特指": "Skiff"})

    def test_edit_uses_selected_chapter_even_when_earlier_definition_wins(self):
        store = self.terms()
        store.save_chapter(0, {"fixed_terms": {"小舟": "Boat"}})
        store.save_chapter(1, {"fixed_terms": {"小舟": "Sloop"}})
        result = self.add("chapter", "Skiff", chapter=1, expected_value="Sloop", force=True)
        self.assertTrue(result["ok"])
        self.assertEqual(self.terms().chapter(0)["fixed_terms"]["小舟"], "Boat")
        self.assertEqual(self.terms().manual_terms(1)["fixed_terms"]["小舟"], "Skiff")
        self.assertEqual(self.terms().merged_up_to(2)["fixed_terms"]["小舟"], "Boat")

    def test_stale_term_editor_cannot_save_or_delete_over_newer_value(self):
        for scope in ["chapter", "global", "work"]:
            with self.subTest(scope=scope):
                self.assertTrue(self.add(scope, "Boat", chapter=1)["ok"])
                self.assertTrue(self.add(scope, "Skiff", chapter=1, expected_value="Boat", force=True)["ok"])
                with self.assertRaises(storage.Conflict):
                    self.add(scope, "Sloop", chapter=1, expected_value="Boat", force=True)
                with self.assertRaises(storage.Conflict):
                    glossary_edit.delete_term(self.work, str(self.global_file), term="小舟",
                                              category="fixed_terms", chapter=1, scope=scope,
                                              expected_value="Boat")
                self.assertTrue(self.add(scope, "Skiff", chapter=1, expected_value="Skiff")["ok"])

    def test_invalid_glossaries_are_not_replaced_with_an_empty_file(self):
        for scope, path in [("chapter", self.work / "glossary_1.json"), ("work", self.work / "glossary.json"),
                            ("global", self.global_file)]:
            for raw in [b"not JSON", b'{"fixed_terms":[]}', b"[]", b'\xff']:
                with self.subTest(scope=scope, raw=raw):
                    path.write_bytes(raw)
                    with self.assertRaises(storage.Conflict):
                        self.add(scope, "Boat", chapter=1, force=True)
                    self.assertEqual(path.read_bytes(), raw)

    def test_rag_skips_empty_hits_before_applying_limit(self):
        terms = ["苍山", "峭壁", "细雨", "轻风", "星船"]
        self.origin.write_text("、".join(terms), encoding="utf-8")
        (self.work / "2_origin.txt").write_text("星船从港口启航了。", encoding="utf-8")
        researcher = rag.TermResearcher(str(self.work), max_terms=1)
        found = researcher.research(self.origin.read_text(encoding="utf-8"), {}, current_chapter=1,
                                    extra_terms=terms)
        self.assertEqual([term.term for term in found], ["星船"])


class EpubImport(Workspace):
    def setUp(self):
        super().setUp()
        from ebooklib import epub

        self.src = self.root / "book.epub"
        book = epub.EpubBook()
        book.set_identifier("two-short-chapters")
        book.set_title("书")
        book.set_language("zh")
        docs = []
        for n in [2, 1, 3]:
            item = epub.EpubHtml(title=f"第{n}章", file_name=f"c{n}.xhtml", lang="zh")
            item.content = f"<h1>第{n}章</h1><p>这是一段<strong>加粗的</strong>文字。</p>"
            book.add_item(item)
            docs.append(item)
        book.spine = [docs[1], docs[0]]
        book.toc = book.spine
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub.write_epub(str(self.src), book)
        self.data = self.src.read_bytes()

    def test_cli_and_panel_agree_on_spine_and_keep_inline_text(self):
        scan = import_epub.scan_bytes(self.data)
        expected = ["第1章", "第2章"]
        self.assertEqual([it["title"] for it in scan["items"][:2]], expected)
        self.assertTrue(scan["items"][2]["extra"])
        with patch.object(import_epub, "_WORKSPACE_ROOT", self.root):
            result = import_epub.commit(scan["scan_id"], "面板", include_intro=False,
                                        intro_index=None, body_indices=[1, 0])
            self.assertTrue(result["ok"], result)
        target = self.root / "cli"
        self.assertEqual(split_epub.extract_chapters(str(self.src), str(target)), 0)
        self.assertEqual(len(list(target.glob("*_origin.txt"))), 2)
        for num, title in enumerate(expected, 1):
            name = f"{num}_origin.txt"
            content = (target / name).read_text(encoding="utf-8")
            self.assertEqual(content, title + "\n这是一段加粗的文字。")
            self.assertEqual(content, (self.root / "面板" / name).read_text(encoding="utf-8"))

    def test_scan_eviction_discard_expiration_and_no_temp_file(self):
        with patch.object(import_epub, "_SCANS", {}), patch.object(tempfile, "tempdir", str(self.root)):
            ids = [import_epub.scan_bytes(self.data)["scan_id"] for _ in range(9)]
            self.assertFalse(import_epub.preview(ids[0], 0)["ok"])
            self.assertTrue(import_epub.preview(ids[-1], 0)["ok"])
            self.assertEqual(len(import_epub._SCANS), 8)
            import_epub.discard(ids[-1])
            self.assertFalse(import_epub.preview(ids[-1], 0)["ok"])
            with patch.object(import_epub.time, "monotonic", return_value=float("inf")):
                self.assertFalse(import_epub.preview(ids[1], 0)["ok"])
                self.assertFalse(import_epub._SCANS)
            self.assertFalse(list(self.root.glob("panel_epub_*")))

    def test_no_partial_overwrite_on_backup_failure(self):
        scan = import_epub.scan_bytes(self.data)
        with patch.object(import_epub, "_WORKSPACE_ROOT", self.root):
            target = self.work / "2_origin.txt"
            target.write_text("old")
            previous = self.origin.read_bytes()
            with patch.object(storage, "backup", side_effect=["first", OSError("disk full")]):
                with self.assertRaises(OSError):
                    import_epub.commit(scan["scan_id"], self.work.name, include_intro=False,
                                       intro_index=None, body_indices=[0, 1], overwrite=True)
            self.assertEqual(self.origin.read_bytes(), previous)
            self.assertEqual(target.read_text(), "old")


class ModelIntegration(Workspace):
    def test_invalid_completions(self):
        for data in ({"error": "bad"}, {"foo": "arbitrary text"}, {"translated_content": ""},
                     {"text": "Generic message."}, {"content": "Generic message."},
                     [{"translation": "First."}, {"translation": "Second."}],
                     {"translated_content": "Translation failed."}, {"translated_content": "I cannot translate this request."},
                     {"error": "failed", "translation": "Not a translation"}):
            with self.subTest(data=data), self.assertRaises(llm.ResponseParseError):
                llm.coerce_translation_payload(data)
        for reason in ["length", "content_filter", "tool_calls"]:
            with self.assertRaises(llm.ResponseParseError):
                llm.checked_message(SimpleNamespace(choices=[SimpleNamespace(
                    finish_reason=reason, message=SimpleNamespace(content="partial"))]))
        self.assertIsNone(llm.salvage_plain_translation('{"translated_content": "Partial ' + "words " * 20))

    def translator(self, replies, *opts):
        args = translate.build_parser().parse_args([
            "--dir", str(self.work), "--chapter", "1", "--force", "--retries", "0", *opts])
        translator = translate.Translator(args)
        translator.client = FakeClient(replies)
        return translator

    def test_reasoning_is_never_promoted_to_translation(self):
        initial = self.english.read_bytes()
        engine = self.translator([FakeResponse("", json.dumps({"translated_content": "Example."}))])
        with self.assertRaises(llm.ResponseParseError):
            engine.translate_chapter(1)
        self.assertEqual(self.english.read_bytes(), initial)

    def test_unstructured_retries_preserve_valid_first_pass(self):
        first = "The old door opened in 雾港."
        self.origin.write_text("雾港的旧门开了。", encoding="utf-8")
        self.english.write_text("The door opened in 雾港.", encoding="utf-8")
        engine = self.translator([
            FakeResponse(json.dumps({"translated_content": first})),
            FakeResponse(json.dumps({"decision": "revise", "feedback": "Polish the last sentence."})),
            FakeResponse("Some unrelated explanatory text in English."),
            FakeResponse("English prose from an unexpected plain response."),
        ], "--refine", "--zh-retry", "1")
        result = engine.translate_chapter(1)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(engine.client.chat.completions.calls), 4)
        self.assertEqual(self.english.read_text(encoding="utf-8"), first)

    def test_plain_result_goes_to_pending_on_retranslation(self):
        initial = self.english.read_bytes()
        plain = "The door opened and the leaves blew away."
        engine = self.translator([FakeResponse(plain)])
        with self.assertRaises(storage.Conflict):
            engine.translate_chapter(1)
        self.assertEqual(self.english.read_bytes(), initial)
        path, = (self.root / ".pending").glob("*.txt")
        self.assertEqual(path.read_text(encoding="utf-8"), plain)

    def command(self, name, *opts):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / (name + ".py")), "--dir", str(self.work),
             "--chapter", "1", "--retries", "0", *opts], cwd=self.root, capture_output=True,
            text=True, timeout=30, env={**os.environ, "API_MODEL": "local-test",
                                      "API_KEY": "test-key", "API_BASE_URL": self.url, "NO_PROXY": "127.0.0.1"})
        return result.returncode, result.stdout + result.stderr

    def model(self, reply):
        server, state, self.url = start_server("ok", reply=reply)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return state

    def test_cli_post_translation_back_review_and_standalone_config(self):
        state = self.model(json.dumps({"translated_content": [
            "The door opened.", "The wind blew away the leaves.", "The door opened again."
        ]}))
        status, log = self.command("translate", "--force", "--back", "--review")
        self.assertEqual(status, 0, log)
        self.assertEqual(len(state.bodies), 3, log)
        for name in ["1_back.txt", "1_review.txt"]:
            self.assertTrue((self.work / name).is_file())
        state.reply = "Report"
        status, log = self.command("check", "--back", "--review", "--force")
        self.assertEqual(status, 0, log)
        self.assertEqual(len(state.bodies), 5)
        self.assertTrue(all(call["model"] == "local-test" for call in state.bodies))
        self.assertEqual((self.work / "1_review.txt").read_text(), "Report")

    def test_bad_model_output_never_replaces_existing_translation(self):
        before = self.english.read_bytes()
        state = self.model(json.dumps({"error": "Bad request"}))
        for name, reply in [("translate", {"error": "Bad request"}),
                            ("refine", {"revisions": [{"row": 2, "text": "Incorrect."}]}),
                            ("retranslate", {"translations": [{"row": 1, "text": "A."},
                                                               {"row": 1, "text": "B."}]})]:
            state.reply = json.dumps(reply)
            with self.subTest(operation=name):
                status, log = self.command(name, *(["--force"] if name == "translate" else ["--rows", "1"]))
                self.assertNotEqual(status, 0, log)
                self.assertEqual(self.english.read_bytes(), before)
        self.assertEqual(len(state.bodies), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
