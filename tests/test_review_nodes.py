"""Same-node batching and disclosure checks against real SQLite snapshots."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_story_review import ReviewCase, fact, response

from novelkit import story_review


class GroupReview(ReviewCase):
    def test_interleaved_repetitions_are_grouped_without_extra_calls(self):
        parts = [f"九爷走过第{i}座桥。" for i in range(1, 11)]
        self.chapter(1, "\n".join(parts))
        keys = self.add(
            *(
                fact(line, paragraph=i, topic="目的地" if i in (1, 10) else "")
                for i, line in enumerate(parts, 1)
            )
        )
        requests = []

        def read(*args, **kwargs):
            requests.append(json.loads(args[3]))
            result = response(*args, **kwargs)
            for v in result["reviews"]:
                v["decision"] = "reject"
            return result

        plan = story_review.plan(self.work, mode="full")
        self.review("full", reply=read, version=plan["version"])
        self.assertEqual(len(requests), plan["calls"])
        self.assertEqual([len(p["drafts"]) for p in requests], [8, 2])
        self.assertEqual(requests[0]["nodes"][0]["draft_ids"], [keys[0], keys[9]])
        self.assertEqual(sum(len(p["nodes"]) for p in requests), 9)
        self.assertEqual({r["id"] for p in requests for r in p["drafts"]}, set(keys))

    def test_history_includes_replaced_state_but_no_future_or_unselected_drafts(self):
        def state(n):
            line = f"九爷在第{n}艘船上。"
            self.chapter(n, line)
            return fact(line, chapter=n, kind="identity", topic="位置")

        (first,) = self.add(state(1))
        self.human("approve", first)
        (second,) = self.add({**state(2), "operation": "update", "target_id": first})
        self.human("approve", second)
        current, later = self.add(state(3), state(4))
        self.human("approve", later)
        (other,) = self.add({**state(3), "value": "别的说法"})
        seen = []

        def inspect(*args, **kwargs):
            data = json.loads(args[3])
            seen.append(data["nodes"])
            self.assertNotIn(other, args[3])
            self.assertNotIn(later, args[3])
            self.assertNotIn("第4艘", args[3])
            reply = response(*args, **kwargs)
            reply["reviews"][0].update(decision="update", target_id=second)
            return reply

        self.review("full", ids=[current], reply=inspect)
        (node,) = seen[0]
        self.assertEqual(node["draft_ids"], [current])
        self.assertEqual(
            [(r["id"], r["active"]) for r in node["history"]],
            [(first, False), (second, True)],
        )

    def test_long_node_respects_chapter_and_batch_boundaries(self):
        rows = [
            {"id": str(i), "paragraph": i + 1, "chapter": i // 17, "node_id": "x"}
            for i in range(35)
        ]
        batches = list(story_review._batches(rows, "full"))
        self.assertEqual([len(b) for b in batches], [8, 8, 1, 8, 8, 1, 1])
        self.assertEqual([r for batch in batches for r in batch], rows)
