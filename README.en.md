# NovelKit

[简体中文](README.md) · [Get started](#get-started) · [Try the sample](#try-the-sample) · [Translate a chapter](#translate-a-chapter) · [Style references](#style-references) · [Command line](#command-line)

NovelKit helps translators turn Chinese novels into English, one chapter at a time. Import an EPUB, build a glossary as you read, and compare the draft with the source paragraph by paragraph. Choose English fiction and edited translations as style references for each book. You can retranslate a passage without rerunning the entire chapter.

![NovelKit showing the Chinese source on the left, the English draft on the right, and matching terms in the same color](docs/images/reader.jpg)

> 小舟走下石阶，岸边系着一叶小舟。
>
> Xiaozhou walked down the stone steps. A small boat was moored by the shore.

The first 小舟 is a name. The second is a boat. NovelKit lets you record both meanings, pass relevant examples from other chapters to the model, and check the results in the reader.

The interface is in Chinese. The instructions below include the labels you’ll see on screen.

## Get started

Install Git and Python 3.10 or later. The repository includes the compiled Vue 3 interface. You can run it without Node.js or a database.

**macOS and Linux**

```bash
git clone https://github.com/K-02-b/novelkit.git
cd novelkit
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./webpanel/run.sh --open
```

<details>
<summary>Windows PowerShell</summary>

```powershell
git clone https://github.com/K-02-b/novelkit.git
Set-Location novelkit
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe webpanel\server.py --open
```

</details>

Open [the local panel](http://127.0.0.1:8897/) and keep the terminal running. Stop the server with `Ctrl+C`. To start it again, run the last command from the project root.

## Try the sample

You can read, edit, and manage terms without a model key. On an empty shelf, click **导入示例《云海来信》** to create an editable copy in your workspace and open chapter 1. The panel leaves any existing folder with that name untouched.

<details>
<summary>Copy the sample manually if your shelf already contains books</summary>

In another terminal, copy the [sample book](docs/examples/云海来信) into the default workspace. The command stops if a book with that name already exists.

```bash
python3 -c "from shutil import copytree; copytree('docs/examples/云海来信', 'works/云海来信')"
```

On Windows, replace `python3` with `py -3`. If you use a custom workspace, copy the sample there instead. Refresh **作品概览** (Library) and open **云海来信**.

</details>

1. Chapter 1 has an English draft. Click a highlighted term to check its translations.
2. Open **术语库** (Glossary) and search for 小舟. You’ll see separate entries for the person and the boat.
3. In **中英对照**, click row **2**, then **手改译文**. Try replacing *The room was empty.* with *No one was inside.* Save and click **对比原译** to check your edit.
4. Click **待译 · 第 2 章** to continue to the next untranslated chapter. Click the chapter number to search or filter the chapter list.

## Translate a chapter

| Task | Where to go |
| --- | --- |
| Bring your own book | Choose **导入中文 EPUB** and check the reading order, optional introduction, and starting number. To append a volume, choose the suggested next number. For plain text, follow the sample folder layout. |
| Connect a model | Open **设置 → 模型 API**. Save the base URL, model ID, and API key. **验证连接** requests the model list. NovelKit uses OpenAI-compatible Chat Completions and defaults to DeepSeek. |
| Set terminology | Select a phrase in the Chinese text and click **指定术语**. Choose **固定术语** for one consistent rendering or **语境术语** to record different meanings. A book-specific entry takes precedence over a global entry, followed by the earliest chapter that established that sense. |
| Draft | Open an untranslated chapter, click **翻译本章**, check the model and click **开始翻译**. Adjust retrieval and recurring instructions under **翻译选项**. |
| Revise | Click one or more row numbers. The bottom bar offers **局部重译** for a fresh translation, **精修** for edits with reasons, or **手改译文** to edit one aligned row yourself. Use **对比原译** to review changes. |

Glossary updates guide future requests. They leave existing prose untouched. **跨章检索 RAG** retrieves relevant passages from other chapters. It looks both backward and forward by default. Choose **只查前文** to limit retrieval to earlier chapters. Uncheck **模型提名关键词** to skip the extra model request per batch.

Click the bell in the top bar to see the ten most recent tasks, inspect progress or stop a running task. Opening the bell leaves notifications unread. Choose **标为已读** for one finished task or **全部已读** for all visible results. Read status is saved in this browser and logs stay available. For a failed task, use the ID in its details to find the full log on the panel host under `log/panel_jobs/<id>.log`.

**Privacy and usage costs.** Model operations send selected text, context, terminology, and instructions to the configured provider. Its pricing and data policies apply. For remote access, use HTTPS with a panel access token or an SSH tunnel. The panel token and model API key serve different purposes.

### Model profiles

Under **设置 → 模型服务**, select **配置组 → ＋ 新建配置组** to save a provider URL, key, model list and selected model together. Switch the group and confirm activation to apply it across books. Expand **连接与模型列表** to edit the connection or list. The server stores credentials in plaintext in `.env` and may retain the previous copy in `.env.bak`. Protect both files.

To refresh a saved group, select it and click **重新拉取模型列表** next to **当前模型**. NovelKit automatically saves updated image input, image output and context limits even when the IDs stay the same. The active group and selected model stay unchanged. If the provider returns only IDs, capabilities remain unknown.

Sign in to the [same HTTPS panel](deploy/cloud.md#在手机和电脑上管理配置组) from your phone and computer. The first profile becomes the shared default. Use **仅保存配置组** to add or edit a standby profile. To switch the default across devices and the CLI, click **启用此配置组** and confirm. Tasks with their own profile selection keep it. The settings page checks for changes when you return and every 15 seconds while visible. If another device saves changes while you edit, your draft stays on screen until you confirm a reload.

## Long-form continuity

The chapter toolbar stays visible while you read. Translate or refine a chapter, or click row numbers and choose **局部重译** or **精修选中** in the bottom bar. Each action opens a dialog with an optional note for that job. Cancelling clears the note and keeps the selected rows. Save recurring instructions for each action under **翻译选项 → 补充提示词**.

Select **默认** in a task's profile or model list to follow the active global profile and model. Analysis, planning, review and cover tasks remember their choices separately.

Open **作品管理** from a book card or the toolbar inside a book. Use **翻译规划** for character and term planning. Both agents can send new plans to a separate review model after generation. **记忆管理** contains the memory tree, cards, examples, timeline, editing preferences and whole-book checks. **翻译选项** controls translation settings and retrieval.

In **作品管理 → 审核中心**, choose story memory, character plans or term plans. Use **全选全部待审** for all pending records across pages, or filter first and choose **全选匹配待审**. Confirm or ignore the selection manually, or switch to smart or full AI review, choose the review model, estimate usage and confirm. Only the selected queue is affected.

Open **作品管理 → 全书逐章分析**. Select a separate profile and model for story analysis, estimate usage locally, then confirm to send the Chinese source text. Review drafts in **审核中心 → 剧情记忆**. The reader's **记忆与校对 → 剧情记忆** panel shares the selection for that book in this browser. Automatic extraction after translation still uses the translation model.

Open **记忆树** to view existing facts by name and topic and compare chapter-specific versions. Analysis can query earlier memories, unverified drafts and cited passages. Review stays manual by default. Choose a separate review model during analysis for new drafts or open **审核中心 → 剧情记忆** to review existing drafts without extracting them again. Smart review handles grounded paraphrases and duplicate evidence. Full review can investigate uncertain cases, correct drafts, and add or retire versions. The reviewer may request earlier memories and nearby source paragraphs. Inspect the reasons and undo a batch under **审核记录**. Earlier manual decisions remain intact. Legacy pending drafts have no edit history.

Review extracted facts against their citations, set reveal dates and viewpoint limits, or explore relationships. Changed evidence suspends affected facts and linked cards. Optional edit learning proposes preferences from repeated manual changes for review. See the [story memory guide](docs/story-memory.md) for limitations and handling spoilers.

In the reader, select a name and choose **建记忆卡**. Record aliases, pronouns, relationships and how that person speaks to different people. When a role changes, use **从本章另存** to start a new version at the reveal. Earlier chapters keep the earlier description.

Select bilingual rows and click **存为译例** to approve examples for later chapters. An edit to either side invalidates the affected example. Select a Chinese name and click **查上下文** to look it up directly in earlier chapters, including confirmed aliases. Under **记忆与校对**, preview retrieved evidence or scan translated chapters for possible changes in numbers, pronouns, negation and uncertainty. Click a result to revisit that passage.

Preview and rule-based checks run on the panel server. Extracting draft cards sends up to 6,000 Chinese source characters to the configured model after confirmation. Translation can include matching cards and approved pairs. Disable this per book under **翻译选项**. Optional automatic review adds one or two calls per chapter. See the [continuity guide](docs/continuity.md) for local vector retrieval, examples and evaluation limits.

## Style references

1. Click **文风参考** in the reader. Import an English EPUB or UTF-8 TXT file, or choose **已有译文** to save snapshots of edited translations. To start with the chapter you just finished, open **更多操作 → 将本章译文加入参考库**. Add genre tags.
2. Select chapters and click **AI 总结选中章节**. Leave the selection empty to sample across the book. Review the draft, choose **填入说明并合并分类**, edit the guidance and save it. You can also write your own notes.
3. Choose **按分类匹配** to bring over genre tags, or select up to four sample chapters and choose **固定到作品**. Confirm the target book, preview the style block and save. You can combine both options.

References are off by default for each book. Import and matching run on the panel server. AI analysis asks for confirmation before sending up to 12,000 sample characters across at most eight chapters to the configured provider. Translation uses chapter statistics and saved guidance by default. Sending English excerpts requires a separate opt-in.

![The reference library showing chapter selection, genre tags and an editable style guide](docs/images/style-library.jpg)

## Files and recovery

Each book is a folder under `works/`. Source chapters are UTF-8 text files such as `1_origin.txt`, with one paragraph per line. English drafts use `1_translated.txt`. Chapter 0 is an optional introduction. Set `NOVELKIT_WORKSPACE` to change the workspace.

- **Previous files** are kept under the book’s `.backups/`. Entire books moved to the trash go to `works/.trash/` by default.
- **Flagged translations** can be compared and edited under **核对候选稿** while the chapter is unchanged. Accepting a draft saves the text without importing the model’s terminology proposals.
- **Concurrent edits** keep the current manuscript intact. Look in the workspace’s `.pending/` for the model result and merge it manually.
- **Unsaved drafts in the chapter editor** can be recovered in the same browser tab when session storage is available. Save before closing the tab.
- **Older chapter glossaries** may lack manual-entry markers. Before rebuilding one, open and save important terms or promote them to book scope.

## Command line

The web panel and scripts share the same files and settings. Run these examples from the repository root.

```bash
# Preview chapter 2 with no API key or network call
.venv/bin/python scripts/translate.py --dir docs/examples/云海来信 --chapter 2 --dry-run

# Translate the next missing chapter in the copied sample using your model
.venv/bin/python scripts/translate.py --dir 云海来信 --tasks 1 --rag

# Check the result locally for Chinese characters and emoji
.venv/bin/python scripts/check.py --dir 云海来信 --chapter 2 --zh --emoji
```

For `translate.py`, `--tasks N` skips chapters that already have translation files by default. **Explicit `--chapter` selections include previously translated chapters.** Preview your selection with `--dry-run` before a batch.

## Further reading

The detailed guides are in Chinese.

- [Panel, editing, and tests](webpanel/README.md) · [HTTP API](docs/api.md)
- [Style library](docs/styles.md) · [Translation workflow and retrieval evaluation](docs/agent-review.md)
- [CLI reference](docs/cli.md) · [Glossary and cross-chapter retrieval](docs/glossary.md)
- [Server deployment](deploy/cloud.md) · [systemd](deploy/systemd/README.md)

Use works you own, have permission to translate, or that are in the public domain. The optional external tool runs separately. Git ignores the default workspace, logs, and `.env`. The [global glossary](config/glossary.json) is tracked, so check it for private content before sharing a commit.

[MIT License](LICENSE) · [Third-party notices](webpanel/static/THIRD_PARTY_LICENSES.md)
