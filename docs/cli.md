# NovelKit 命令行手册

[安装与启动](../README.md#本地启动) · [整章翻译](#整章翻译) · [局部重译](#局部重译) · [精修](#精修) · [拆分 EPUB](#拆分-epub) · [文件约定](#文件约定)

面板适合逐段校稿。需要按章号批量翻译、做回译或生成评审报告时，可直接运行 `scripts/` 下的脚本。请在项目根目录执行。下文的 `python` 指虚拟环境中的解释器，macOS / Linux 为 `.venv/bin/python`，Windows 为 `.venv\Scripts\python.exe`。

## 工作区与模型

`--dir` 接受书名或路径。相对路径优先在工作区内查找，其次是当前目录。工作区默认为 `works/`，可在项目根目录的 `.env` 或进程环境中设置 `NOVELKIT_WORKSPACE`。相对工作区路径从项目根目录解析。

先用随附示例离线预演，核对章节和术语命中数。

```bash
python scripts/translate.py --dir docs/examples/云海来信 --chapter 2 --dry-run
```

实际请求模型前，在面板「设置」中保存配置，或参考 [.env.example](../.env.example) 填写 `.env`。模型密钥为 `API_KEY`，服务地址和模型 ID 分别为 `API_BASE_URL` 和 `API_MODEL`。已有进程环境变量优先。避免把密钥直接写进 shell 历史。

## 整章翻译

以下命令以 `works/my-novel/` 为例。`--tasks N` 从小到大选择最多 N 章，默认跳过已有译文文件的章节。`--force` 取消这层跳过规则。**直接使用 `--chapter` 会处理指定章号，即使已经有译文。** 两种选章参数互斥。

```bash
# 翻译接下来最多 5 个尚无译文文件的章节
python scripts/translate.py --dir my-novel --tasks 5

# 选章示例。支持空格、逗号和区间
python scripts/translate.py --dir my-novel --chapter "2-3" --dry-run
python scripts/translate.py --dir my-novel --chapter "10,15,17,19,39,41,51" --dry-run
python scripts/translate.py --dir my-novel --chapter "1-4 6 8-9" --dry-run

# 翻译 + 回译 + AI 评审
python scripts/translate.py --dir my-novel --chapter 12 --back --review

# 开启 RAG 术语检索，并加大前后文参考
python scripts/translate.py --dir my-novel --chapter 12 --rag --context 800 --future 400

# 预演选章和上下文，不发起模型请求
python scripts/translate.py --dir my-novel --chapter "1-2" --dry-run
```

常用参数（完整列表见 `python scripts/translate.py --help`）：

| 参数 | 作用 |
| --- | --- |
| `--dir` | 作品目录（必填；相对名字优先在 `works/` 下查找） |
| `--chapter` / `--tasks` | 指定章号，或按数量选章（互斥） |
| `--model` / `--base_url` / `--api_key` | 覆盖 `.env` 里的模型配置 |
| `--model_back` / `--model_review` | 回译 / 评审单独指定模型 |
| `--context` / `--future` | 前文 / 后文参考量（正数=长度，负数=章节数） |
| `--unit` | `context`/`future` 正数的计量单位（auto / words / chars） |
| `--anchor` | 风格基准强度：0 不参考 / 1 仅简介 / 2 简介+首章采样 |
| `--temp` `--top_p` `--presence_penalty` `--repetition_penalty` | 采样与惩罚参数 |
| `--thinking` `--thinking_budget` | 启用模型思考过程并给预算 |
| `--zh` `--zh-retry` | 检查中文残留，并可自动重译 N 次 |
| `--back` `--review` `--refine` | 翻译后追加回译 / 评审 / 评审后重译 |
| `--dry-run` | 预览请求长度、命中术语数和部分上下文，不调用模型或写入译文 |
| `--force` | 按 `--tasks` 选章时包含已有译文的章节 |
| `--fail-fast` | 任一章失败后立即停止 |
| `--retries` `--retry-delay` `--timeout` | 重试次数、退避初值、单次请求超时 |
| `--instruction` / `--instruction-file` | 本次任务的补充要求（注入 `<user_supplement>`） |
| `--rebuild-glossary` | 重建本章自动提取的术语，保留带人工标记的译法 |
| `--allow-term-changes` | 允许更正章节级自动译法并回写来源章，保留人工指定的词条 |
| `--show-conflicts` | 打印累计的冲突记录后退出 |
| `--reindex` | 只重建 `global_glossary_tracker.json` 后退出 |
| `--rag` `--rag-scope` `--rag-terms` `--rag-snippets` `--rag-window` `--rag-budget` | RAG 术语上下文检索（默认 10 词 / 3 片段 / 9000 字符预算；开启时默认额外问一次模型提名关键词，`--no-rag-ask` 关闭） |
| `--debug [console\|log]` `--log-dir` `--note [1\|2]` `--output` | 日志与调试输出 |

### 模型回复异常时

模型应按 `config/prompt.txt` 返回包含 `translated_content` 的 JSON。脚本只采用最终回复，拒绝空译文、明确的拒答、错误对象和服务标记为截断的内容。自动评审重译和中文残留修正未返回有效结构时，保留前一份译文。

首次翻译没有旧文件时，格式异常但像英文正文的纯文本仍可带警告保存，请复核该章。已有译文时，纯文本结果、明显过短的长章译文、与并发编辑冲突的结果会保存在作品目录同级的 `.pending/`，终端会给出路径。可对照当前正文手工合并。

## 校对与回译

本地检查 `--zh` 和 `--emoji` 无需模型密钥。回译和评审会向模型服务发起请求。

```bash
# 中文残留 / Emoji 检测
python scripts/check.py --dir my-novel --chapter "1-5" --zh --emoji

# 回译 + AI 评审（可调并发）
python scripts/check.py --dir my-novel --chapter "1-5" --back --review --jobs 4

# 覆盖已存在的回译 / 评审文件
python scripts/check.py --dir my-novel --chapter "1-5" --back --review --force
```

`--chapter` 默认 `all`。回译和评审与翻译共用 `API_BASE_URL` 和 `API_MODEL`，可用 `--base_url` 和 `--model` 临时指定。

## 局部重译

`--rows` 是从 1 开始的对齐行号。先在阅读器核对范围，尤其注意多段合为一行的情形。脚本按原译文中的段落位置回填，保留未选中的段落。局部重译也会参考同章自动提取的术语。

```bash
# 行号来自对齐结果（面板里勾选段落即可看到行号）
python scripts/retranslate.py --dir my-novel --chapter 12 --rows "3,7-9"

# 允许更正章节级自动译法，保护已标记的人工词条
python scripts/retranslate.py --dir my-novel --chapter 12 --rows "3" --rag --allow-term-changes
```

## 精修

逐段点评并修订译文，每处改动都留下**理由**（写入 `<章号>_refine.json`）：

```bash
# 全章
python scripts/refine.py --dir my-novel --chapter 12

# 只处理指定段落
python scripts/refine.py --dir my-novel --chapter 12 --rows "3,7-9"

# 不参考现有译文（等价于重译，但同样给出理由）
python scripts/refine.py --dir my-novel --chapter 12 --ignore-draft
```

面板「中英对照」会把仍然有效的理由挂在对应段落上——如果译文后来又被改过，
旧理由会自动隐藏，避免误导。

## 拆分 EPUB

使用脚本可直接按建议顺序拆分。需要预览条目或手工选择简介时，请用面板的「导入 EPUB」。

```bash
# 默认输出到 works/<EPUB 文件名>/
python scripts/split_epub.py book.epub

# 指定输出目录
python scripts/split_epub.py book.epub -o works/my-novel
```

拆分工具和面板共用书内阅读顺序。定位到编号章节时，将它之前最后一条非空、非目录的正文建议为简介，从编号章节开始导出正文。
没有编号章节时不猜简介。默认跳过导航、空白页和阅读顺序之外的附加文件。
有多个序言、番外或特殊目录时，请在面板中预览后再选择。
覆盖已有原文前会在 `.backups/` 中保留副本。

## 文件约定

一部作品就是一个目录，里面按章存放纯文本（一行一段）：

```
works/my-novel/
  0_origin.txt              简介（可选）
  1_origin.txt              第 1 章中文原文
  1_translated.txt          第 1 章英文译文
  1_back.txt                回译（--back）
  1_review.txt              AI 评审（--review）
  1_refine.json             精修理由（refine.py）
  glossary_1.json           本章术语
  global_glossary_tracker.json   全书术语总表
  glossary_conflicts.jsonl  术语冲突流水
  glossary.json             作品级术语库（可选）
  prompt.txt                追加到默认模板的作品要求（兼容旧的 提示词.txt）
  .backups/                 覆盖或删除前留存的文件副本
```

跨作品共用的全局术语库与默认提示词放在 `config/`：

```
config/
  glossary.json             全局术语库
  prompt.txt                默认翻译提示词模板
```

调试日志的默认目录为运行命令时所在目录的 `log/`，可用 `--log-dir` 指定。面板任务日志在项目的 `log/panel_jobs/`。调试输出可能包含完整书稿和提示词，分享前请脱敏。

## 如何选择工具

| 任务 | 脚本 | 面板入口 |
| --- | --- | --- |
| 翻译章节 | `translate.py` | 中英对照 → 本章操作 → 翻译本章 |
| 重译选中的段落 | `retranslate.py` | 本章操作 → 选择段落 → 局部重译 |
| 修订并给出理由 | `refine.py` | 本章操作 → 精修整章，或先选择段落 |
| 检查中文残留、回译和评审 | `check.py` | 独立检查请用命令行 |
| 把 EPUB 拆成原文章节 | `split_epub.py` | 导入 EPUB |

术语的作用范围、人工标记和冲突处理见[术语库说明](glossary.md)。
