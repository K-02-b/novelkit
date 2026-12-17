"""Run one consented review job. Client settings arrive over private stdin only."""

import json
import sys
import uuid
from contextlib import ExitStack, closing

from novelkit import config, llm, observer, storage, story_recheck, story_review


def run(packet):
    work = config.resolve_work_dir(packet["work"])
    reviewer = packet["review"]
    batch_id = uuid.uuid4().hex
    with ExitStack() as stack:
        if reviewer and reviewer["mode"] == "organize":
            from novelkit import story_organize

            if "analysis" in packet or packet["options"]:
                raise observer.Error("请单独估算全书记忆整理")
            with closing(llm.create_client(**reviewer["client"])) as organizer:
                result = story_organize.run(
                    work,
                    organizer,
                    reviewer["selection"]["model"],
                    batch_id=batch_id,
                    version=packet["version"],
                )
            print(
                f"整理完成，共检查 {result['groups']} 个主题，"
                f"合并 {result['merged']} 条重复出处，保留 {result['kept']} 条独立记录"
            )
            return

        client = None

        def review(**scope):
            nonlocal client
            if client is None:
                client = stack.enter_context(
                    closing(llm.create_client(**reviewer["client"]))
                )
            totals = story_review.run(
                work,
                client,
                reviewer["selection"]["model"],
                mode=reviewer["mode"],
                batch_id=batch_id,
                **scope,
            )
            if totals.get("human_skipped"):
                print(f"已保留人工处理结果，跳过 {totals['human_skipped']} 条")
            print(
                f"审核完成，确认 {totals['approved']} 条，合并 {totals['merged']} 条，"
                f"修正 {totals['corrected']} 条，更新 {totals['updated']} 条，"
                f"补充 {totals['appended']} 条，失效 {totals['archived']} 条，"
                f"独立保留 {totals['separated']} 条，"
                f"忽略 {totals['rejected']} 条，留给人工 {totals['pending']} 条"
            )

        if "analysis" not in packet:
            review(version=packet["version"], **packet["options"])
            return
        profile = packet["analysis"]
        task = observer.plan(
            work,
            selection=profile["selection"],
            linked=reviewer is not None,
            **packet["options"],
        )
        budget = packet.get("recheck_budget", 0)
        story_recheck.estimate(task, budget)
        if task.estimate["version"] != packet["version"]:
            raise storage.Conflict("作品或进度已变化，请重新估算")
        analyst = None
        if task.pending or budget:
            analyst = stack.enter_context(
                closing(llm.create_client(**profile["client"]))
            )
        if task.resume:
            print(
                f"继续审核 {task.estimate['resume_drafts']} 条未完成的草稿，已完成的批次不会重复"
            )

        def after_chapter(number, ids):
            # Never sweep in pre-existing drafts, including from the same chapter.
            review(start=number, end=number, ids=ids)

        if task.pending or task.resume:
            added = observer.run(
                task, analyst, after_chapter=after_chapter if reviewer else None
            )
            print(f"分析完成，新增 {added} 条记录")
        if budget:
            story_recheck.run(task, analyst)


def main():
    organizing = False
    try:
        packet = json.load(sys.stdin.buffer)
        organizing = (packet.get("review") or {}).get("mode") == "organize"
        run(packet)
        return 0
    except (observer.Error, storage.Conflict, llm.DependencyError) as exc:
        print(f"任务中止，{exc}")
    except Exception as exc:  # noqa: BLE001
        # Provider errors can contain private configuration and source passages.
        print(f"任务中止（{type(exc).__name__}），请检查模型配置和原文")
    if organizing:
        print("请到「整理记忆」重新估算并继续。")
    else:
        print(
            "已完成的章节和审核批次均已保存。请按原范围重新估算并继续，或在待审核列表补审。"
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
