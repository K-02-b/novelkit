"""Review-only supplemental citations with real SQLite history and no network."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_continuity import Workspace

from novelkit import memory, storage, story, story_review, story_tools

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

    def test_shared_windows_cannot_lend_another_players_job_to_a_draft(self):
        second = ["【玩家 ID】桦木皮", LEVEL, "【职业：法师】"]
        self.chapter(36, "\n".join([*self.panel, "…", *second]))
        other = {
            **DRAFT,
            "paragraph": 57,
            "quote": second[0],
            "subject": "桦木皮",
            "value": "桦木皮的职业是法师。",
        }
        story.add_drafts(self.work, [other])
        batch = story.book(self.work)["items"]
        session = story_tools.Session(
            story_tools.Index(self.work, 36), evidence={r["id"]: r for r in batch}
        )
        reviews = []
        for draft in batch:
            session.context(draft["id"])
            reviews.append(
                {
                    "id": draft["id"],
                    "decision": "approve",
                    "basis": "verified",
                    "reason": "职业面板",
                    "citations": [{"chapter": 36, "paragraph": 59, "quote": second[2]}],
                }
            )
        self.assertIn(second[2], session.passages[36, 59])
        results = story_review._parse({"reviews": reviews}, batch, set(), session)
        self.assertEqual(results[self.key].action, "pending")
        self.assertIn("其他角色", results[self.key].reason)
        self.assertEqual(
            [v.action for k, v in results.items() if k != self.key], ["approve"]
        )

    def test_matching_player_in_another_panel_and_narrative_remain_valid(self):
        lines = [
            *self.panel,
            "桦木皮看了沈心一眼。",
            "【角色档案】",
            "【玩家 ID】沈心",
            "【所属区服：贪婪服】",
        ]
        self.chapter(36, "\n".join(lines))
        extra = [
            {"chapter": 36, "paragraph": n, "quote": lines[n - 1]} for n in (56, 59)
        ]
        seen = {(36, r["paragraph"]): {r["quote"]} for r in extra}
        checked = story.review_citations(self.work, DRAFT, extra, seen)
        self.assertEqual([r["paragraph"] for r in checked], [56, 59])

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
