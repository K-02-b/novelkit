# NovelKit 命令行手册

[安装与启动](../README.md#本地启动) · [整章翻译](#整章翻译) · [局部重译](#局部重译) · [精修](#精修) · [拆分 EPUB](#拆分-epub) · [文件约定](#文件约定)

面板适合逐段校稿。需要按章号批量翻译、做回译或生成评审报告时，可直接运行 `scripts/` 下的脚本。请在项目根目录执行。下文的 `python` 指虚拟环境中的解释器，macOS / Linux 为 `.venv/bin/python`，Windows 为 `.venv\Scripts\python.exe`。

## 工作区与模型

`--dir` 接受书名或路径。相对路径优先在工作区内查找，其次是当前目录。工作区默认为 `works/`，可在项目根目录的 `.env` 或进程环境中设置 `NOVELKIT_WORKSPACE`。相对工作区路径从项目根目录解析。

先用随附示例离线预演，核对章节和术语命中数。

```bash
python scripts/translate.py --dir docs/examples/云海来信 --chapter 2 --dry-run
```

实际请求模型前，在面板「设置」中保存配置，或参考 [.env.example](../.env.example) 填写 `.env`。模型密钥为 `API_KEY`，服务地址和模型 ID 分别为 `API_BASE_URL` 和 `API_MODEL`。面板切换[配置组](../webpanel/README.md#模型配置组)后，新启动的命令行默认使用已启用的组。已有进程环境变量优先。避免把密钥直接写进 shell 历史。

剧情记忆可用 `python -m novelkit.observer --dir 云海来信` 离线估算，详见[命令行估算与执行](story-memory.md#命令行估算与执行)。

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
| `--context` / `--future` | 默认取前文译文末尾 500 词，后文原文默认 0 字。正数指定长度，负数指定整章数，跳过缺章 |
| `--unit` | `context`/`future` 正数的计量单位（auto / words / chars） |
| `--anchor` | 0 关闭本书基准，1 参考简介译文（默认），2 再加首章译文前 500 词。跳过目标章本身和已完整包含的样本 |
| `--temp` `--top_p` `--presence_penalty` `--repetition_penalty` | 采样与惩罚参数 |
| `--thinking` `--thinking_budget` | 启用模型思考过程并给预算 |
| `--zh` `--zh-retry` | 检查中文残留，并可自动重译 N 次 |
| `--back` `--review` `--refine` | 分别生成回译、独立评审，或先审初稿，仅在有建议时尝试重译。最后一项会在写回前比较初稿和改稿 |
| `--dry-run` | 预览请求长度、命中术语数和部分上下文，不调用模型或写入译文 |
| `--force` | 按 `--tasks` 选章时包含已有译文的章节 |
| `--fail-fast` | 任一章失败后立即停止 |
| `--retries` `--retry-delay` `--timeout` | 重试次数、退避初值、单次请求超时 |
| `--instruction` / `--instruction-file` | 本次任务的补充要求（注入 `<user_supplement>`） |
| `--rebuild-glossary` | 重建本章自动提取的术语，保留带人工标记的译法 |
| `--allow-term-changes` | 允许更正章节级自动译法并回写来源章，保留人工指定的词条 |
| `--show-conflicts` | 打印累计的冲突记录后退出 |
| `--reindex` | 只重建 `global_glossary_tracker.json` 后退出 |
| `--rag` `--rag-scope` `--rag-terms` `--rag-snippets` `--rag-window` `--rag-budget` | 启用并设置跨章检索范围、候选词数、片段数、匹配窗口和字符预算，见下表 |
| `--debug [console\|log]` `--log-dir` `--note [1\|2]` `--output` | 日志与调试输出 |

### 上下文与文风

整章翻译、局部重译、精修共享以下选项。

| 参数 | 作用与默认值 |
| --- | --- |
| `--rag` | 启用本书术语检索，CLI 默认关闭。与作品文风设置相互独立 |
| `--rag-scope all` | 开启检索时默认从前后文择优。`past` 只查前文，`future` 只查后文。想避开后文原文，使用 `--rag-scope past --future 0` |
| `--rag-terms 10` / `--rag-snippets 3` | 最多取 10 词，每词最多 3 条片段 |
| `--rag-window 100` / `--rag-budget 9000` | 在词两侧各取约 100 字符，按句界裁剪。整个检索块最多 9000 字符 |
| `--no-rag-ask` | 略过每批一次的模型提名请求，保留术语表和本地发现。预演时不会调用模型 |
| `--rag --semantic` | 用已建的中文向量索引补查相近语境。先按[本地模型说明](continuity.md#可选的本地向量检索)安装，再运行 `python scripts/index_book.py --dir my-novel`。索引失效时保留普通检索 |
| `--no-memory` | 本次跳过作品中已确认的人物卡、设定和中英译例。独立评审也支持。默认只取当章已生效的卡片和前文译例 |
| `--no-style` | 本次跳过[文风参考库](styles.md)，保留作品设置。独立评审 `check.py` 也支持这个选项 |

`--neighbors 2` 只适用于 `retranslate.py` 和 `refine.py`，指定同章两侧各取几行只读邻段，可选 0 到 5，0 关闭。局部重译和精修按目标行检索。精修每批最多 40 行，`--ignore-draft` 同时隐藏本批现译和邻段英文。它仍保留前章上下文和文风设置。

```bash
# 在示例作品上预演只查前文的局部重译，保留两侧各一行同章参考
python scripts/retranslate.py --dir docs/examples/云海来信 --chapter 1 --rows 2 --neighbors 1 --rag --rag-scope past --future 0 --dry-run

# 临时关闭文风库，保留本地术语检索
python scripts/translate.py --dir my-novel --chapter 12 --rag --no-rag-ask --no-style
```

字符数与模型的 token 数不同。加大前后文用量前先用 `--dry-run` 检查请求长度。整章任务汇总会计入服务返回的提名、评审、回译及重试用量，包含处理失败的章节。具体费用以服务商账单为准。

### 模型回复异常时

整章翻译按 `config/prompt.txt` 返回含 `translated_content` 的 JSON。单段接受字符串。多段要求按原文顺序返回字符串数组，每段一项，缺段、空段或一项中包含多段时判为格式错误，按重试设置处理。兼容旧接口返回的换行分隔字符串。

脚本只采用最终回复，拒绝空译文、明确的拒答、错误对象和服务标记为截断的内容。`--refine` 在初稿逐段对齐时评审。只有明确返回 `decision` 为 `revise`、非空的 `feedback` 和有效的 `rows` 才会修订。单段可省略 `rows`。自动修订只接受点名段落，`--zh-retry` 只接受仍有中文的段落。未返回有效结构时保留前一稿。

批量任务排队时记录各章版本。开始处理前如果已有编辑，本章报冲突，跳过模型调用。生成后重新检查相关术语、实际选用的记忆与文风参考。轻微的校对提示会随保存结果记录在日志里。质量检查拦下的结果，在版本仍匹配时可从面板的「查看初译」或「核对候选稿」核对并采用，详见[扫描、修订和恢复](continuity.md#扫描修订和恢复)。

首次翻译没有旧文件时，格式异常但像英文正文的纯文本仍可带警告保存，请复核该章。已有译文时，纯文本结果、明显过短的长章译文、与并发编辑冲突的结果会保存在作品目录同级的 `.pending/`，终端会给出路径。可对照当前正文手工合并。

若有 4 段及以上原文而译文段数不足三分之一，或旧译文合并到这一程度、选中部分原文却将替换全部英文，候选稿会存入 `.pending/`。请先对照原文恢复段落边界，或重新翻译整章。自动修订打乱已经对齐的段落时会保留初稿。

若发现阿拉伯数字被替换、模型同时提出并使用冲突的固定译名，或等待模型期间相关术语和实际文风参考发生变化，本次候选稿也会进入 `.pending/`。局部重译和精修按行检查，任一行触发保护都会保留原章。自动修订破坏初稿中的数字或已用固定译名时优先保留初稿。仍需人工检查漏译、拼写数字、语义和角色指代。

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

独立评审要求模型优先列出能对照原文验证的问题，给出对应译文、理由和小范围改法，建议最多五条。模型可能漏报或超出要求，评审报告不会自动修改译文。若服务商以 `length` 标记输出截断，脚本会报错并保留已保存的正文，调整服务输出上限后可用 `check.py --review` 单独重试。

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
  style.json                该作品的文风参考开关、分类与固定章节（可选）
  .style-source-id          已选译文来源标识，重命名时与作品一起保留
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
| 翻译章节 | `translate.py` | 中英对照 → 翻译本章 |
| 重译选中的段落 | `retranslate.py` | 点行号 → 局部重译 |
| 修订并给出理由 | `refine.py` | 中英对照 → 精修整章，或点行号后精修选中段落 |
| 检查中文残留、回译和评审 | `check.py` | 独立检查请用命令行 |
| 把 EPUB 拆成原文章节 | `split_epub.py` | 导入 EPUB |

术语的作用范围、人工标记和冲突处理见[术语库说明](glossary.md)。
