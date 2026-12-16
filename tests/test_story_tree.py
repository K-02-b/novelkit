"""Legacy facts project onto a tree without creating duplicate records."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from novelkit import story, story_tree


class TreeTests(unittest.TestCase):
    def setUp(self):
        book = tempfile.TemporaryDirectory()
        self.addCleanup(book.cleanup)
        self.work = Path(book.name)
        self.quote = "夏尔与艾薇儿等候魔女。"
        (self.work / "1_origin.txt").write_text(self.quote, encoding="utf-8")
        self.fact = {
            "subject": "夏尔",
            "object": "艾薇儿",
            "kind": "relationship",
            "value": "一起等候",
            "chapter": 1,
            "paragraph": 1,
            "quote": self.quote,
            "revealed": 1,
            "until": None,
            "known_by": [],
            "known_from": None,
            "digest": hashlib.sha256(self.quote.encode()).hexdigest(),
        }

    def test_read_pre_tree_database_without_rewrite_and_review_one_shared_link(self):
        path = self.work / story.FILE
        with sqlite3.connect(path) as db:
            db.executescript("""
                PRAGMA user_version=1;
                CREATE TABLE book (singleton INTEGER PRIMARY KEY, version TEXT, learning INTEGER, viewpoint TEXT);
                INSERT INTO book VALUES (1, 'legacy', 1, '夏尔');
                CREATE TABLE facts (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, status TEXT, revealed INTEGER, payload TEXT);
            """)
            for i, status in enumerate(("pending", "rejected", "approved")):
                fact = (
                    self.fact
                    if not i
                    else {
                        **self.fact,
                        "kind": "event",
                        "object": "",
                        "value": f"往事 {i}",
                    }
                )
                db.execute(
                    "INSERT INTO facts VALUES (?,?,?,1,?)",
                    (str(i) * 32, str(i), status, json.dumps(fact)),
                )
        db.close()
        progress = self.work / ".observer.json"
        progress.write_text('{"1":"old-digest"}')
        before = path.read_bytes()
        old = story.book(self.work)
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(old["learning"])
        self.assertEqual(old["version"], "legacy")
        self.assertEqual([s["count"] for s in old["tree"]], [2, 1])
        self.assertEqual({s["name"] for s in old["tree"]}, {"夏尔", "艾薇儿"})
        nodes = [s["branches"][0]["nodes"][0] for s in old["tree"]]
        self.assertEqual(nodes[0]["id"], nodes[1]["id"])
        self.assertEqual(nodes[0]["ids"], ["0" * 32])
        current = story.update(
            self.work, {"action": "approve", "ids": ["0" * 32], "version": "legacy"}
        )
        self.assertTrue(all(s["pending"] == 0 for s in current["tree"]))
        self.assertEqual(current["viewpoint"], "夏尔")
        self.assertEqual(len(current["items"]), 3)
        self.assertEqual(
            next(i["status"] for i in current["items"] if i["id"] == "1" * 32),
            "rejected",
        )
        self.assertEqual(progress.read_text(), '{"1":"old-digest"}')

    def test_nodes_are_stable_and_only_matching_state_topics_share_a_branch(self):
        first = {
            **self.fact,
            "id": "a",
            "kind": "identity",
            "object": "",
            "status": "approved",
        }
        next_role = {**first, "id": "b", "revealed": 3, "value": "领主"}
        other = {**first, "id": "c", "topic": "职业"}
        event = {**first, "id": "d", "kind": "event"}
        nodes = story_tree.build([next_role, other, first, event])[0]["branches"]
        self.assertEqual(
            {tuple(n["ids"]) for n in nodes[0]["nodes"]}, {("a", "b"), ("c",)}
        )
        self.assertNotEqual(
            story_tree.node_id(event), story_tree.node_id({**event, "id": "e"})
        )
        self.assertEqual(story_tree.node_id(first), story_tree.node_id(next_role))

    def test_common_name_does_not_crowd_out_other_characters(self):
        event = {**self.fact, "kind": "event", "object": ""}
        story.add_drafts(
            self.work,
            [
                {**event, "subject": name, "value": f"{name}的契约约定{i}"}
                for name in ["夏尔", "艾薇儿"]
                for i in range(9)
            ],
        )
        book = story.book(self.work)
        story.update(
            self.work,
            {
                "action": "approve",
                "version": book["version"],
                "ids": [i["id"] for i in book["items"]],
            },
        )

        def select(source):
            return story.select(self.work, 2, source, "", [])

        self.assertEqual(len(select("夏尔推开门")), 3)
        self.assertEqual(len(select("夏尔的契约")), 6)
        both = select("夏尔和艾薇儿推开门")
        self.assertEqual(len(both), 6)
        self.assertEqual(sum(i["subject"] == "夏尔" for i in both), 3)
