"""Review-only supplemental citations with real SQLite history and no network."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace

from novelkit import memory, storage, story

ANCHOR = "【玩家id——沈心】"
JOB = "【职业：圣剑士】"
LEVEL = "【等级：39】"
CITATION = {"chapter": 36, "paragraph": 55, "quote": JOB}
OTHER = {"chapter": 1, "paragraph": 1, "quote": "九爷是船主的女儿。"}
DRAFT = {
    "kind": "identity",
    "chapter": 36,
    "paragraph": 53,
    "quote": ANCHOR,
    "subject": "沈心",
    "topic": "职业",
    "value": "沈心是已完成转职的圣剑士玩家。",
}
SEEN = {(36, 55): {JOB}, (1, 1): {OTHER["quote"]}}


class ReviewEvidence(Workspace):
    def setUp(self):
        super().setUp()
        self.panel = ["上一行"] * 52 + [ANCHOR, LEVEL, JOB]
        self.chapter(36, "\n".join(self.panel))
        self.chapter(37, JOB)
        ids = []
        story.add_drafts(self.work, [DRAFT], inserted_ids=ids)
        (self.key,) = ids

    def post(self, action, **fields):
        return story.update(
            self.work,
            {
                "version": story.book(self.work)["version"],
                "action": action,
                "chapter_version": storage.version(self.work, 36),
                **fields,
            },
        )

    def check(self):
        return story.review_citations(self.work, DRAFT, [CITATION, OTHER], SEEN)

    def attach(self, action="approve", *, proof=None, **change):
        checked = self.check() if proof is None else proof
        with story._database(self.work, write=True) as db:
            payload = story.revise_draft(
                self.work, db, self.key, action, citations=checked, **change
            )
            story._change_status(self.work, db, "approve", [self.key], actor="ai")
            return payload

    def record(self):
        return next(
            item for item in story.book(self.work)["items"] if item["id"] == self.key
        )

    def test_citation_only_approval_deduplicates_and_undo_restores_legacy_payload(self):
        before = self.record()
        self.assertNotIn("citations", before)
        original = self.attach()
        after = self.record()
        self.assertEqual(after["citations"], self.check())
        self.assertEqual(after["quote"], ANCHOR)
        self.assertEqual(after["status"], "approved")
        self.assertEqual([e["action"] for e in after["revisions"]], ["cite", "approve"])
        self.assertEqual(story.add_drafts(self.work, [DRAFT]), 0)
        self.assertNotIn(JOB, memory.select(self.work, 36, "沈心").block)
        self.assertNotIn(OTHER["quote"], memory.select(self.work, 36, "沈心").block)
        with story._database(self.work, write=True) as db:
            story._change_status(self.work, db, "restore", [self.key], actor="ai")
            story.undo_revision(db, self.key, *original)
            self.assertEqual(
                db.execute(
                    "SELECT payload, fingerprint FROM facts WHERE id=?", (self.key,)
                ).fetchone(),
                original,
            )
        item = self.record()
        self.assertNotIn("citations", item)
        self.assertEqual(
            item["revisions"][-1]["before"]["citations"], after["citations"]
        )

    def test_validated_correction_deduplicates_both_wordings_and_can_be_undone(self):
        correction = "沈心的职业是圣剑士。"
        old = self.attach("correct", value=correction)
        self.assertEqual(self.record()["value"], correction)
        self.assertEqual(
            story.add_drafts(self.work, [DRAFT, {**DRAFT, "value": correction}]), 0
        )
        with story._database(self.work, write=True) as db:
            story._change_status(self.work, db, "restore", [self.key], actor="ai")
            story.undo_revision(db, self.key, *old)
        self.assertEqual(self.record()["value"], DRAFT["value"])
        self.assertNotIn("citations", self.record())

    def test_out_of_scope_repeated_unseen_and_forged_citations_are_refused(self):
        for bad in [
            [CITATION] * 9,
            [CITATION, CITATION],
            [{**CITATION, "paragraph": 53, "quote": ANCHOR}],
            [{**CITATION, "chapter": 37}],
            [{**CITATION, "chapter": True}],
            [{**CITATION, "paragraph": 54, "quote": LEVEL}],
            [{**CITATION, "digest": story._digest(JOB)}],
            [{**CITATION, "verified": True}],
            [{**CITATION, "quote": JOB + "。"}],
            [None],
            CITATION,
        ]:
            with self.subTest(bad=bad), self.assertRaises(memory.MemoryInputError):
                story.review_citations(
                    self.work, DRAFT, bad, {**SEEN, (37, 55): {JOB}, (36, 53): {ANCHOR}}
                )
        with self.assertRaises(memory.MemoryInputError):
            story.review_citations(self.work, DRAFT, [CITATION], {(36, 55): {"圣剑士"}})
        with self.assertRaises(memory.MemoryInputError):
            self.post("edit", id=self.key, changes={"citations": self.check()})
        self.assertNotIn(
            "citations",
            story._prepare(self.work, {**DRAFT, "citations": self.check()}, {}),
        )

    def test_modified_supporting_paragraph_blocks_approval_recall_and_replay(self):
        checked = self.check()
        self.chapter(36, "\n".join(self.panel) + "（伪装）")
        with self.assertRaises(storage.Conflict):
            self.attach(proof=checked)
        self.assertEqual(self.record()["status"], "pending")
        self.assertFalse(self.record()["revisions"])
        self.chapter(36, "\n".join(self.panel))
        self.attach()
        self.assertIn(DRAFT["value"], memory.select(self.work, 36, "沈心").block)
        self.chapter(1, OTHER["quote"] + "（伪装）")
        self.assertTrue(self.record()["stale"])
        self.assertNotIn(DRAFT["value"], memory.select(self.work, 36, "沈心").block)
        self.post("reject", ids=[self.key])
        self.post("restore", ids=[self.key])
        with self.assertRaises(storage.Conflict):
            self.post("approve", ids=[self.key])
        with self.assertRaises(storage.Conflict):
            self.post("edit", id=self.key, changes={"value": "仅修改描述"})
        self.post(
            "edit",
            id=self.key,
            changes={k: DRAFT[k] for k in ("chapter", "paragraph", "quote")},
        )
        self.assertNotIn("citations", self.record())
        self.assertEqual(self.record()["revisions"][-1]["before"]["citations"], checked)

    def test_manual_edit_preserves_proof_and_allows_explicit_removal(self):
        self.attach()
        proof = self.check()
        self.post("edit", id=self.key, changes={"value": "沈心的职业是圣剑士。"})
        self.assertEqual(self.record()["citations"], proof)
        self.assertEqual(self.record()["status"], "pending")
        with self.assertRaises(memory.MemoryInputError):
            self.post("edit", id=self.key, changes={"citations": proof})
        self.post("edit", id=self.key, changes={"citations": []})
        self.assertNotIn("citations", self.record())
        self.assertEqual(self.record()["revisions"][-1]["before"]["citations"], proof)
