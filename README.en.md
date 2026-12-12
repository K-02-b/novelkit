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

You can read, edit, and manage terms without a model key. In another terminal, copy the [sample book](docs/examples/云海来信) into the default workspace. The command stops if a book with that name already exists.

```bash
python3 -c "from shutil import copytree; copytree('docs/examples/云海来信', 'works/云海来信')"
```

On Windows, replace `python3` with `py -3`. If you use a custom workspace, copy the sample there instead.

1. Refresh **作品概览** (Library) and click the title **云海来信**. Chapter 1 has an English draft. Click a highlighted term to check its translations.
2. Open **术语库** (Glossary) and search for 小舟. You’ll see separate entries for the person and the boat.
3. Go back to the library and click **待译 · 第 2 章** (Next untranslated chapter). You can use this chapter for your first translation.

## Translate a chapter

| Task | Where to go |
| --- | --- |
| Bring your own book | Choose **导入 EPUB** and check the reading order, optional introduction, and starting number. For plain text, follow the sample folder layout. |
| Connect a model | Open **设置 → 模型 API**. Save the base URL, model ID, and API key. **验证连接** requests the model list. NovelKit uses OpenAI-compatible Chat Completions and defaults to DeepSeek. |
| Set terminology | In **作品术语库**, choose **固定术语** for one consistent rendering or **语境术语** to record different meanings. A book-specific entry takes precedence over a global entry, followed by the earliest chapter that established that sense. |
| Draft | In **中英对照** (Parallel reader), expand **本章操作** and click **翻译本章**. Open the job bar to follow the log. |
| Revise | Choose **选择段落** and select the aligned rows you want to change. Use **局部重译** for a fresh translation or **精修** for edits with reasons. Use **编辑** for manual changes. |

Glossary updates guide future requests. They leave existing prose untouched. **跨章检索 RAG** retrieves relevant passages from other chapters. It looks both backward and forward by default. Choose **只查前文** to limit retrieval to earlier chapters. Uncheck **模型提名关键词** to skip the extra model request per batch.

**Privacy and usage costs.** Model operations send selected text, context, terminology, and instructions to the configured provider. Its pricing and data policies apply. For remote access, use HTTPS with a panel access token or an SSH tunnel. The panel token and model API key serve different purposes.

## Style references

1. Open **文风参考库 → 添加参考书**. Upload an English EPUB or UTF-8 TXT file, or choose **已有译文** to save snapshots of chapters you have edited. Add genre tags.
2. Select chapters and click **AI 总结选中章节**. Leave the selection empty to sample across the book. Review the draft, choose **填入说明并合并分类**, edit the guidance and save it. You can also write your own notes.
3. In **作品参考**, select a target book and enable **本书启用**. Match books by shared tags, pin specific chapters, or combine both. Preview the exact style block for a chapter before saving.

References are off by default for each book. Import and matching run on the panel server. AI analysis asks for confirmation before sending up to 12,000 sample characters across at most eight chapters to the configured provider. Translation uses chapter statistics and saved guidance by default. Sending English excerpts requires a separate opt-in.

![The reference library showing chapter selection, genre tags and an editable style guide](docs/images/style-library.jpg)

## Files and recovery

Each book is a folder under `works/`. Source chapters are UTF-8 text files such as `1_origin.txt`, with one paragraph per line. English drafts use `1_translated.txt`. Chapter 0 is an optional introduction. Set `NOVELKIT_WORKSPACE` to change the workspace.

- **Previous files** are kept under the book’s `.backups/`. Entire books moved to the trash go to `works/.trash/` by default.
- **Concurrent edits** keep the current manuscript intact. Look in the workspace’s `.pending/` for the model result and merge it manually.
- **Unsaved drafts** can be recovered in the same browser tab when session storage is available. Save before closing the tab.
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
