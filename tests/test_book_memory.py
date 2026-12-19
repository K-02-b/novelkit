"""Works can manage cards and examples without inventing a chapter."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_continuity import Workspace

from novelkit import memory, storage
from webpanel import server


class BookMemoryRoutes(Workspace):
    def read(self, suffix=""):
        path = f"/api/works/{self.work.name}/memory{suffix}"
        for method, pattern, handler in server.ROUTES:
            if method == "GET" and (match := pattern.fullmatch(path)):
                with (
                    patch.object(server, "_work_dir", return_value=self.work),
                    patch.object(server, "_json_response") as respond,
                ):
                    handler(SimpleNamespace(command=method), match, {}, {})
                    return respond.call_args.args[1]
        self.fail(f"No GET route for {path}")

    def test_no_chapters_required_and_no_intro_used_implicitly(self):
        for path in self.work.glob("*.txt"):
            path.unlink()
        with patch.object(memory, "select", side_effect=AssertionError):
            empty = self.read()
            self.assertEqual(empty["cards"], [])
            self.assertEqual(empty["version"], "empty")
            self.assertFalse((self.work / memory.FILE).exists())
            self.card(chapter=0)
            view = self.read()
            self.assertEqual(view["cards"][0]["chapter"], 0)
            self.assertEqual(view["selected"], {"cards": [], "examples": []})
        self.chapter(0, "阿九回来了。")
        self.assertEqual(self.read("/0")["selected"]["cards"][0]["name"], "九爷")
        self.assertEqual(self.read()["selected"]["cards"], [])

    def test_all_versions_and_examples_recheck_evidence_without_mutation(self):
        self.card(source=memory.bind_source(self.work, 1, "九爷是船主的女儿。"))
        self.card(chapter=80, facts="当上船长")
        self.remember()
        view = self.read()
        self.assertEqual([c["chapter"] for c in view["cards"]], [1, 80])
        self.assertIn("My turn", view["examples"][0]["en"])
        self.chapter(
            1, "后来。\n“别慌，我来。”她接过缆绳。", "Later.\nShe took the line."
        )
        changed = self.read()
        self.assertEqual(changed["version"], view["version"])
        self.assertEqual([c["stale"] for c in changed["cards"]], [True, False])
        self.assertTrue(changed["examples"][0]["stale"])
        self.assertEqual(changed["examples"][0]["en"], "")
        self.change("forget", id=changed["examples"][0]["id"])
        with self.assertRaises(storage.Conflict):
            memory.update(
                self.work,
                {
                    "action": "delete",
                    "version": view["version"],
                    "id": view["cards"][0]["id"],
                },
            )
        self.assertEqual(self.read()["cards"], changed["cards"])

    def test_index_status_does_not_scan_the_memory_collection(self):
        with patch.object(memory, "load", side_effect=AssertionError):
            info = self.read("/status")
        self.assertEqual(
            info, {"ok": True, "semantic": server.semantic.status(self.work)}
        )


if __name__ == "__main__":
    unittest.main()
