# NovelKit HTTP 接口

[面板指南](../webpanel/README.md) · [服务端路由](../webpanel/server.py) · [Vue 请求封装](../webpanel/frontend/src/api.js)

以下接口由运行中的面板提供。本机默认地址为 `http://127.0.0.1:8897`。示例采用[《云海来信》](../README.md#试读示例)。使用自定义地址或开启登录时，请调整请求地址并携带已登录会话的 Cookie。

## 读取一章

在示例书已复制到工作区的情况下，从仓库根目录执行以下命令。它只读取第 1 章。

```python
import json
from urllib.parse import quote
from urllib.request import urlopen

base = "http://127.0.0.1:8897"
work = quote("云海来信", safe="")
with urlopen(f"{base}/api/works/{work}/chapter/1", timeout=10) as response:
    chapter = json.load(response)

print(chapter["num"], chapter["version"])
for number, row in enumerate(chapter["rows"], 1):
    print(number, " ".join(row["zh_parts"]), " ".join(row["en_parts"]))
```

- `<work>` 为 URL 编码后的书名，`<n>` 是非负章号。简介通常为第 0 章。
- `POST` 和 `DELETE` 的 JSON 请求体使用 `Content-Type: application/json`。空操作参数可传 `{}`。登录使用表单，任务流使用 SSE。
- 常规响应包含 `ok`。失败时先读 HTTP 状态码和 `error`，不要只检查响应正文是否为空。
- 典型错误包括参数无效 `400`、未登录 `401`、作品不存在 `404`、版本冲突或已有任务 `409`、请求体过大 `413` 和内容类型错误 `415`。

## 作品与正文

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/health` | 服务、工作区、登录要求、示例可用性 `sample_available` 和最近任务 |
| GET | `/api/works` | 作品清单、进度、首个待译章 `next_pending` 和首个有双语文件的章号 `first_translated` |
| GET | `/api/works/<work>/chapters` | 各章文件状态、字数与词数 |
| GET | `/api/works/<work>/inventory` | 章号、缺少原文或译文的章号、下一可用章号 |
| GET | `/api/works/<work>/chapter/<n>` | 对齐行、术语、批注与版本 |
| POST | `/api/works/<work>/chapter/<n>/row` | 手改一行译文。必传 `row`、`text` 和 `version`，返回 `changed`、`backup`、`version` |
| GET | `/api/works/<work>/text/<n>` | 用 `?side=origin` 读原文，`?side=translated` 读译文 |
| POST | `/api/works/<work>/text/<n>` | 保存 `side`、`text` 和读取时的 `version`。新建时加 `create: true` |
| GET | `/api/works/<work>/search` | 查询参数 `q`，返回正文命中结果 |
| DELETE | `/api/works/<work>/chapter/<n>` | 传入 `version`。默认同时删除本章术语，可用 `include_glossary: false` 保留 |
| POST | `/api/works/<work>/rename` | `name` 指定新书名 |
| DELETE | `/api/works/<work>` | 将整部作品移入工作区的 `.trash/` |

**修改一行译文。** 用对照接口取得 `rows`，找到要改的行。将从 1 开始的 `row`、该行完整英文 `text` 和原样返回的 `version` 提交到 `/api/works/<work>/chapter/<n>/row`。文本不能为空，多段之间用换行分隔。服务端重新核对原文和译文版本，只替换选中行对应的英文。保存后请重新读取对照，分段变化可能导致行号变化。这个操作不调用模型。

### 如何避免覆盖他人的修改

读取正文和对照行时，`version` 同时代表该章原文与译文的状态。保存、删章、单章翻译、精修和局部重译时，请带回读取时的版本。收到 `409` 后先保留本地修改，再重新获取正文、比较并合并。写入成功后使用响应里的新版本。

例如，修改章节译文时，把编辑后的**完整正文**与先前读取的版本一并提交到 `/api/works/<work>/text/<n>`。空字符串表示清空该侧文件。新建时使用 `create: true` 可以避免覆盖已存在的目标文件。

## 本书记忆、检索预览与校对

`GET /api/works/<work>/chapter/<n>` 的 `insights` 包含本地提示 `issues`、可操作的候选 `pending`、生效卡片和译例数、`memory_version`、语气线索和本地向量配置状态。`version` 标记章节的原文和译文，`memory_version` 只标记该作品的记忆文件。不要互换两个版本。

下表的路径均相对于 `/api/works/<work>`。

| 方法 | 路径 | 请求和响应 |
| --- | --- | --- |
| GET | `/memory` | 全书记忆的 `version`、所有版本的记忆卡 `cards` 与译例 `examples`。无需已有章节，`selected.cards` 和 `selected.examples` 均为空数组 |
| GET | `/memory/<n>` | 同上，另在 `selected` 中给出该章匹配的卡片与译例。读取简介的匹配结果时显式请求 `/memory/0` |
| GET | `/memory/status` | 只读本书的本地向量检索状态 `semantic`，无需读取记忆卡或译例 |
| POST | `/memory` | 必传最新记忆 `version` 和 `action`。成功后返回新版本 |
| POST | `/memory/<n>/preview` | 传 `chapter_version`、可选 `rows`、`scope`（默认 `past`）、`semantic` 和 `no_memory`。返回记忆与译例、`matches`、`warnings`、字符数 `budget` 与裁剪后的 `rendered`。不会向模型提名。传入 `keyword` 时只查所选原文内的该词及已确认别名，最长 32 字符，不用向量检索 |
| POST | `/memory/<n>/suggest` | 需 `consent: true`、`chapter_version`，可选 `rows`。向配置的模型发送所选中文原文的前 6000 字符，返回 `drafts` 和 `characters`，不会写入记忆 |
| POST | `/index-book` | 启动本地索引任务。需预先安装[本地检索模型](continuity.md#可选的本地向量检索)。接口不下载模型 |
| POST | `/observer` | 以 `action: "estimate"` 在本地估算逐章分析用量，确认后以 `action: "start"` 启动任务 |
| GET / POST | `/planning` | 读取、估算、启动、编辑与审核全书翻译规划 |
| GET / POST | `/story` | 读取或审核本书的剧情记录。响应中 `tree[].branches[].nodes[].ids` 引用 `items` 的原有 ID，关系双方共享记录。写入时带上最新的 `version` |
| POST | `/review` | 估算或启动待审剧情记忆的 AI 审核，或单独整理全书已确认的剧情记忆 |
| GET | `/review-trace?batch=<id>&before=<游标>` | 用审核批次的 `id` 和 `trace.before` 分页读取更早的查证记录。每页最多 10 组，返回 `entries` 和下一页的 `before`，为 `null` 时结束 |
| GET | `/review/scan?after=-1` | 从最早章节开始，每次最多 12 章。以 `next` 作为下一页的 `after`，遇到 `null` 时结束。返回 `chapters`、`total` 和 `memory_version` |
| GET | `/review/<n>/<id>` | 用 `insights.pending` 中的标识获取 `original`、`before`、`after`、`reason` 和可用的章节 `version` |
| POST | `/review/<n>/<id>` | 传 `version`。`action: "accept"` 另传完整英文 `text`，如存在旧稿先备份。`action: "dismiss"` 保留旧稿。两者只移除索引，保留 `.pending/` 文件 |

### 全书翻译规划与审核

向 `/planning` 发送 `action: "estimate"`、`kind`（人物 `character` 或术语 `term`）、`profile_id`、`profile_version`、`model`。可选 `targets`（最多 100 个专名，默认自动发现）和 `force`（重新分析资料未变的对象）。使用已保存的文本模型，`profile_version` 取自 `/api/settings/credentials` 的 `version`，不接受原始密钥。确认后保留上述参数，改用 `action: "start"` 并发送 `consent: true` 和 `version: estimate.version`。

**生成后审核。** 默认将新建议保存为待审规划。要自动审核，在估算和启动时都传 `review: {"mode":"smart","profile_id":"…","model":"…"}`。审核可单独选配置组和模型，沿用顶层 `profile_version`。两种规划均支持以下模式。

- `smart` 智能审核。模型核对规划和原文引句，依据充分、无冲突的建议可自动确认，疑难项保留待审。
- `full` 全自动审核。模型还可查阅全书原文、人物卡、剧情记忆、术语库与已生效规划，可确认、修正规则后确认、忽略或留给人工。原文校验和人工锁定仍然生效。

`estimate.calls` 是基础规划请求数，`estimate.max_calls` 是含查证、审核与重试的总请求上限。启用联动时，`estimate.review` 返回 `mode`、`model` 与已计入总数的审核上限 `max_calls`。修改模型、配置或模式后需重新估算。旧客户端仍可单独传 `audit: true`，由规划模型逐批复核，不生成独立审核批次。不能同时传 `audit: true` 和 `review`。

启用 `review` 后，每批保存规划进度时，服务会把实际新增的记录加入同一份审核清单。生成结束后只审核清单中仍待审且未被修改的规划。旧草稿、重复建议和后续人工处理的记录不会被重新审核。没有可审项时不调用审核模型。生成或审核中断后，可从审核记录续审已生成的建议。尚未生成的对象可重新估算并启动规划。

`GET /planning` 返回 `version` 和 `items`，含历史、证据、停用原因和可能受影响的译文章段。手动操作带该版本，`save` 提供 `kind`、`item`，编辑已有记录时附 `id`。人物项填写 `entity`、`attribute`、`truth`、`established_from`、`revealed_at` 和 `rules`，每条指令需有 `start` 和 `instruction`，其余范围字段可省略。可附 `evidence`，每项提供 `chapter`、`paragraph`、`quote`。保存后待审。`approve`、`reject`、`restore` 带 `id` 分别用于确认、忽略或停用、恢复待审。

术语项使用 `kind: "term"`，以 `entity` 为原词、`truth` 为术语含义，`context` 为空时是固定译名，否则按语境区分义项。每条 `rules` 提供 `start`、`translation` 和可选的 `end`、`instruction`，按章限定。可附 `alternatives`，每项含英文译名 `translation` 和取舍理由 `reason`。只读的 `entries`、`conflicts` 来自现有术语库和冲突记录，`blocked` 说明无法确认或生效的原因。两个 Agent 独立估算，不能混用估算版本。

**批量审核已有规划。** 以下操作均向 `/planning` 发送 POST 请求并指定 `kind`。批量操作的 `ids` 必须是同类待审规划的非空、不重复 ID 列表，可跨页选择。

| `action` | 请求和响应 |
| --- | --- |
| `batch` | 手动批量处理。传 `ids`、最新规划 `version` 和 `decision`（`approve` 或 `reject`）。返回 `batch.changed` 和 `batch.skipped`，后者列出跳过的 ID 与原因 |
| `review-estimate` | 传 `ids`、`mode`（`smart` 或 `full`）、`profile_id`、`profile_version`、`model`，将最新规划版本填入 `plan_version`。估算包含 `total`、`skipped`、`skip_reasons`、`calls`、`max_calls` 和 `version` |
| `review-start` | 沿用审核估算参数，保留 `plan_version`，另传 `consent: true` 和 `version: estimate.version` |
| `review-history` | 按 `offset`（默认 0）读取 `runs`，每页最多 10 批。加 `run_id` 改为读取该批已处理条目的 `entries`，每页最多 20 条 |
| `review-undo` | 传 `run_id` 和最新规划 `version`。仅 `can_undo` 为真时可整批恢复审核前的规划，已译正文不变 |

续审时取对应审核记录的 `id`、`mode` 和非空 `remaining`，分别作为 `resume`、`mode` 和 `ids`，重新执行 `review-estimate` 与 `review-start`。已处理的条目和留给人工的建议不会再次纳入审核范围。续审结果仍归入原批次。

### 逐章分析与剧情记忆审核

`/observer` 返回基础请求 `calls`、含查询的 `max_calls`、包括协议兼容重试的 `max_attempts`，以及每批的 `tool_rounds`、`memory_chars`。工具 `search_memory`、`get_entity`、`list_children`、`get_memory`、`get_history`、`get_relations`、`get_evidence` 由工作进程按章限制范围，只能在模型对话内使用。

逐章分析时，同步传入已保存配置组的 `profile_id`、该组的 `model` 和配置接口返回的 `profile_version`（即 `/api/settings/credentials` 的 `version`）。省略这三项沿用当前配置。可选 `start`、`end` 限定章号，省略时分析全书。`force: true` 会重查未改动的章节。启动时沿用估算参数，另传 `consent: true` 和 `version: estimate.version`。配置、原文或分析进度已变化时需重新估算。

`/story` 的记录包含 `node_id`、`topic`、`operation`、`target_id` 和修改前快照 `revisions`。新增版本沿用 `action: "create"`，携带新出处的 `chapter_version`，在 `item` 中指定已确认的 `target_id` 和 `operation`（`update`、`append`、`archive` 或 `merge`）。系统验证来源顺序、主题、视角及原版本有效性，新记录确认后才参与翻译。

AI 审核只接受已保存的文本模型。独立审核向 `/review` 提交 `action: "estimate"`、`mode`（`smart` 或 `full`）、`profile_id`、`model`、`profile_version`。按来源章可选 `start`、`end`，指定草稿可选非空 `ids`。省略范围即可跨页审核全书待审草稿。`force: true` 同时纳入 AI 曾留给人工的草稿。范围只限制目标草稿，确认前须提示审核模型可检索本书任意章节并接收原文片段。估算包含 `count`、`protected`、`skipped`、`calls`、`max_calls` 等。启动时使用相同参数，改为 `action: "start"`，加上 `consent: true`、`version: estimate.version`。

联动审核在 `/observer` 的估算和启动请求中增加 `review: {"mode":"smart","profile_id":"…","model":"…"}`，沿用顶层配置版本。省略 `review` 保持人工审核。响应中的 `estimate.review.max_calls` 是额外请求上限。修改任一模型、模式或配置后须重新估算。

`resume_chapters`、`resume_drafts`、`resume_calls` 表示有联动审核断点的章数、草稿数和批数。即使 `calls` 为零也可单独恢复审核，其请求已计入 `review.max_calls`。`cached_calls` 是可复用的分析分段数，实际复用前会重新核验。

`/observer` 的可选 `recheck_budget` 为 0（关闭，默认）或 1 至 100 的整数，启用时须选择已保存的分析模型。估算与启动需传入相同的范围、模型、配置版本、预算及审核选项。`estimate.recheck` 提供当前受影响的 `pending` 章数、前 10 个 `chapters`、`model`、`budget`、`max_calls`。重新提取的章节不重复计入待复核数。此上限独立于提取及审核请求，含运行期间新增的受影响章节，单次复核最多处理一章的 8 条前文变更。`/story` 的 `recheck_chapters` 列出全书已排队章号，复核新增的记录带 `recheck_draft: true`。发布新草稿与消费队列在同一事务中完成。

向 `/story` 发送 `action` 为 `approve`、`reject` 或 `restore` 的请求，分别用于人工确认、忽略或恢复待审。传最新剧情记忆 `version` 和 `ids`，一次可跨页处理 1 至 50,000 个不同的记录 ID。确认时所有目标均须处于待审状态且依据有效，否则整批不写入。

`/story` 的每条记录含 `revision`。确认、忽略、恢复及编辑可随 `version` 传 `expected: {"记录ID":"revision"}`，必须覆盖全部操作对象。其他条目变化不会挡住本次操作，任一目标变化则整批返回 409。省略时仍校验全书版本。

全书记忆整理通过 `/review` 单独提交 `mode: "organize"`，沿用估算、选择模型和启动确认流程。该模式可处理已人工确认的记录，拒绝 `ids`、`start`、`end` 和 `force`，也不能作为逐章分析的联动审核。估算中的 `groups` 表示节点数，`count` 表示待比对的后续出处数。任务类型为 `story-organize`，成功合并的出处记入整理批次。

`/story` 的 `review_batches` 提供最近 20 批汇总，各条目的 `review` 提供当前有效的判断及理由。向 `/story` 发送 `action: "undo_review"`、`batch_id`、最新剧情记忆 `version` 整批撤销。与后续决定冲突时返回 409，所有记录保持不变。

新审核批次可含 `trace`，其中 `count` 是已保存的分组数，`attempts` 是实际模型请求数，`queries` 是查证项数。`entries` 默认含最新两组，每组的 `events` 记录 `tool`、`hits`、命中章段 `locations` 和可选的 `mode`。不保存查询词或正文。旧批次可无 `trace`。

`/story` 的记忆可含 `citations`，每项包含 `chapter`、`paragraph`、`quote` 和原段校验值 `digest`。最多 8 处，每处引句至多 240 字，必须来自本次审核查到的本章或前文章段，不能与主引文或其他补充依据同段。任一依据失效会令整条记录标为 `stale`。编辑时可在 `changes` 中传 `"citations": []` 移除已有补充依据，不能自行写入已验证的引句。

后章证实前文线索时，原记录保持 `pending` 并附带 `resolved_by`，显示待审列表时应排除这类记录。后章已确认记录的 `corroborates` 指向前文线索。两种引用都包含 `id`、`chapter`、`paragraph`、`value`、`quote`，仅用于核查出处。翻译检索按后章的生效时间处理。

智能审核可以确认有依据的释义、忽略和合并出处。全自动审核还可以修正草稿和生成后续版本，疑难项会在预算内主动补查本章及前文。两种模式均可调用以下本地只读工具。模型查到后文时，系统丢弃该轮判断，仅用本章和前文独立复核。

全自动审核按节点归组，可以在一批内先确认主记录，再合并其他段落。冲突仲裁共用本批调用上限。仍有分歧时，`item.review.conflicts` 可列出至多 3 条参与对照的记录，包含 `id`、`chapter`、`paragraph`、`value`、`quote` 和 `status`。查证记录中的 `arbitrate` 表示核对过冲突出处。

- `get_context(id)` 按本批草稿 ID 查本章上下文，默认前后各 5 段，优先返回同一面板的连续字段。`offset` 相对主引文按段移动。`read_passage(chapter, paragraph)` 按章号和原文段号定位。两者均可指定 `radius`（0 至 20）。
- `search_source(query)` 搜索关键词，`search_rag(query)` 用本地向量检索并辅以词语匹配，向量不可用时回退到词语匹配。可选 `scope`（`past`、`current`、`future`、`all`）和从零开始的结果偏移量 `offset`。

独立审核的 `estimate.memory_chars` 与联动审核的 `estimate.review.memory_chars` 均为每批 24,000 个字符，含追加的原文、记忆和 JSON 格式占用。每批最多 4 轮查询，每轮最多 4 项，初审、复核和兼容重试合计最多 7 次模型请求。审核策略或模型选择有变更时应重新估算。

`review_batches` 每个批次的 `count` 是各项互斥决策的总数，自动处理率为 `(count - pending) / count`。旧响应缺少的统计字段按零处理。

| `item.review.decision` | 批次计数 | 效果 |
| --- | --- | --- |
| `approve` / `reject` / `pending` | `approved` / `rejected` / `pending` | 确认使用、忽略或留给人工 |
| `merge` | `merged` | 关联同一事实的新依据 |
| `correct` | `corrected` | 修正当前草稿的说明并确认 |
| `separate` | `separated` | 仲裁确认是独立事实，为该草稿另设未使用的主题，保留原文及适用范围 |
| `update` / `append` / `archive` | `updated` / `appended` / `archived` | 更新、补充或按新出处标记失效，保留历史 |

### 记忆卡、译例与本地检索状态

`GET /memory` 和 `GET /memory/<n>` 都会核验卡片出处和译例。失效项含 `stale: true`，失效译例的 `en` 为空字符串。修改章节可能改变核验结果，记忆文件未改动时 `version` 仍保持原值。

`GET /memory/status` 返回的 `semantic.model` 表示本地模型文件是否齐全，`semantic.ready` 表示文件与运行依赖是否齐备，`semantic.indexed` 表示本书已有索引文件。该接口不检查索引是否覆盖所有最新章节，也不会启动索引任务。

创建一张记忆卡时，先读取 `/memory` 或 `/memory/<n>`。将下例的 `version` 替换为实际值，向 `/memory` 提交。

```json
{
  "action": "save",
  "version": "empty",
  "card": {
    "kind": "character",
    "name": "九爷",
    "aliases": ["阿九"],
    "chapter": 1,
    "pronouns": "she/her",
    "facts": "船主的女儿",
    "voice": "安抚孩子时语调平稳"
  }
}
```

`kind` 可取 `character` 或 `setting`。编辑已有版本时在请求顶层加 `id`，从另一章开始新版本时省略 `id`。`delete` 携带卡片 `id`，`forget` 携带译例 `id`。`remember` 携带 `chapter`、`chapter_version` 和 1 到 40 个行号 `rows`，保存核对过的中英对照。上述操作均需记忆 `version`。版本冲突返回 `409`，请先重新读取。

## 模型任务和提示词

| 方法 | 路径 | 请求或返回值 |
| --- | --- | --- |
| POST | `/api/works/<work>/translate` | `chapter` 为章号或章节表达式。可选 `feedback`、`model`、`rag`、`rebuild_glossary`、`force` 和单章 `version` |
| POST | `/api/works/<work>/retranslate` | `chapter`、`version` 和非空 `rows`。可选 `feedback`、`model`、`rag`、`allow_term_changes` |
| POST | `/api/works/<work>/refine` | 与局部重译相同，另有 `ignore_draft`。省略 `rows` 或传空数组会精修整章 |
| GET | `/api/works/<work>/snippets` | 提示词类型和该作品已保存的补充要求 |
| POST | `/api/works/<work>/snippets` | `kind` 可选 `translate`、`retranslate` 或 `refine`，`text` 最多 8000 个字符 |
| GET | `/api/jobs` | `latest` 是最近的任务或 `null`。加 `?recent=1` 同时返回 `recent` 数组，按启动时间从新到旧列出最多 10 条任务，含最新一条。数组只含元数据，展开历史任务时按 ID 获取进度 |
| GET | `/api/jobs/<id>` | `job` 包含状态、返回码和近期进度 `log` |
| GET | `/api/jobs/<id>/stream` | 订阅实时进度 |
| POST | `/api/jobs/<id>/cancel` | 请求停止任务。等待最终状态再提交下一项 |

`rows` 指对照接口里从 **1** 开始的行号，例如 `[1, 3]` 仅处理第一和第三行。重译已有整章译文需传 `force: true`。多个章节不能共用一个 `version`，服务会在排队时分别记录版本，在生成前复核。整章翻译可传 `auto_refine: true` 开启自动审校，默认关闭。

三个接口都接受可选字符串 `feedback`。统一换行、去除首尾空白后最多 2000 个字符，留空等同于省略。意见仅对本次请求指定的章节或选段生效，不更新作品补充提示词。整章翻译的自动审校、修订和分批精修都会收到对应任务的意见。关键词提名和译后剧情提取不会收到意见。

三种任务均可传 `no_memory: true` 暂停本书记忆，或在开启 `rag` 的同时传 `semantic: true` 补查向量索引。索引缺失或不可用时保留普通检索。

三种任务均可传 `rag`、`rag_scope` 和 `rag_ask`。API 需传 `"rag": true` 开启检索。`rag_scope` 可选 `all`（默认）、`past`、`future`，分别对应前后文、只查前文、只查后文。`rag_ask` 默认 `true`，设为 `false` 可禁用每批一次的模型提名，不影响本地检索。文风参考取自目标作品已保存的设置。

启动成功返回 `job.id`。同一服务一次执行一个任务，状态依次从 `running` 进入 `done`、`failed` 或 `cancelled`。服务重启后原任务的实时状态不再保留。

### SSE 进度事件

任务接口的 `log` 和 SSE 事件提供面向用户的进度、结果和错误提示。任务对象已移除 `command` 和 `log_path`。完整执行命令、工作路径及子进程输出保留在面板主机的 `log/panel_jobs/<id>.log` 文件中。请限制对这些文件的访问。

| 事件 | 数据 | 客户端操作 |
| --- | --- | --- |
| `init` | `log` 和 `job` | 用最近的进度初始化显示，重连时也会收到 |
| `append` | `chunk` | 追加文本 |
| `end` | `job` | 关闭连接，按最终状态更新页面。任务记录已不可用时可能为 `null` |

服务可能发送 `: ping` 注释作为心跳。不要把它作为日志内容。代理需要允许流式响应。

## 术语库

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/works/<work>/glossary` | 生效记录 `tracker`、按章记录 `chapters` 和 `conflicts` |
| GET | `/api/works/<work>/conflicts` | 冲突详情、拦截数和允许变更数 |
| GET | `/api/works/<work>/glossary/lookup` | 查询参数 `term`，提示已有译法和来源 |
| POST / DELETE | `/api/works/<work>/glossary/term` | 在指定范围保存或删除词条 |
| GET | `/api/glossary/global` | 全局词条和类别计数 |
| GET | `/api/glossary/global/lookup` | 按 `term` 查询全局记录 |
| POST / DELETE | `/api/glossary/global/term` | 保存或删除全局记录 |

下面的请求体在作品范围登记「小舟」作为人名时的译法。

```json
{
  "term": "小舟",
  "category": "contextual_terms",
  "context": "人名",
  "translation": "Xiaozhou",
  "scope": "work"
}
```

`scope` 可选 `work`、`global` 或 `chapter`。章节记录请传 `chapter`。编辑或删除时带上原值 `expected_value` 和确切的来源、类别、原词、语境。覆盖不同译法需另传 `force: true`，原值已变化时仍会返回 `409`。类别和优先级见[术语库说明](glossary.md)。

## 文风参考库

`<book>` 是创建参考书后返回的 32 位小写十六进制 `book.id`。`<work>` 是待译作品名，放进路径前需按 URL 路径段编码。参考书版本、作品文风设置版本和章节正文版本互相独立。修改前先读出对应的 `version`，发生 `409` 请刷新并核对。

| 方法 | 路径 | 请求或返回值 |
| --- | --- | --- |
| GET | `/api/styles` | 返回 `books`，含书名、分类、来源、说明、词数、章数和版本 |
| POST | `/api/styles/scan` | `filename` 和纯 Base64 字符串 `data`。支持英文 EPUB 或 UTF-8 TXT。返回临时 `scan_id` 和带 `index`、预览的 `items` |
| POST | `/api/styles` | `title`、`tags`、`numbers` 及来源 `scan_id` 或 `work`，返回新建的 `book` |
| GET | `/api/styles/<book>` | 返回 `book`，含 `chapters` 列表和每章的 `num`、标题、场景、语气线索 `tones`（旧书可能没有）、词数、段落长度中位数、对白占比估计 |
| POST | `/api/styles/<book>` | 传 `version`、`title`、`tags`、`guide`，更新说明与分类，返回新版本 `book`。附加 `refresh_tones: true` 可在本地为旧书补充缺失的语气线索 |
| DELETE | `/api/styles/<book>` | JSON 请求体带 `version`。参考书移入工作区回收站，独立的作品原文和译文保持原样 |
| GET | `/api/styles/<book>/chapters/<n>` | 返回 `text` 前 2000 字符及 `truncated` |
| POST | `/api/styles/<book>/summarize` | `version`、`consent: true` 和可选的 `numbers`。抽样调用当前模型，返回样本观察 `observations`、建议草稿 `guide`、`tags`、`sampled`、`chars`、`model`、`usage`、叙述统计 `signals` 和复核提示 `warnings`（人称、时态、疑似引用、统计值），不会自动保存 |
| GET / POST | `/api/works/<work>/style` | 读取 `settings` 或提交完整设置对象，首次保存用 `version: ""`。返回的 `settings` 含新版本 |
| POST | `/api/works/<work>/style/preview` | 必传 `chapter`，可传尚未保存的 `settings`。返回 `scene`、`matches`、`warnings` 和实际参考文本 `block`，无需模型 |

### 从扫描到作品设置

1. 从文件创建时，把扫描记录的 `index` 放在 `numbers` 中。用已有译文时，改传来源作品名 `work` 和原作章号 `numbers`，如 `{"title":"云海来信 · 已校译文","tags":["悬疑"],"work":"云海来信","numbers":[1]}`。创建会保存所选章节的独立快照。放弃上传可调用 `DELETE /api/import/epub/<scan>` 释放临时缓存。
2. 查看、总结、固定都用新建记录的 `book.chapters[].num`。总结时省略 `numbers` 或传 `[]` 表示全书抽样。调用前请确认有权向当前模型服务发送样本，最多 8 章共 12,000 个正文字符。用户确认后再单独保存说明，`guide` 最长 800 字符。
3. 读取目标作品的设置，按下例修改。`tags` 为至多 12 个自定义分类，每个最长 32 字符。`mode` 可选 `both`、`original`、`translation`，控制自动匹配的来源。`pins` 为至多 4 个 `{"book":"参考书 ID","num":1}` 对象，不受自动分类限制。`excerpts` 单独控制是否在翻译和评审时附加英文短片段。

```json
{
  "version": "",
  "enabled": true,
  "auto": true,
  "tags": ["悬疑"],
  "mode": "both",
  "excerpts": false,
  "pins": []
}
```

可先将上面的对象作为 `settings`，与 `"chapter": 2` 一起发往预览接口。保存时直接 POST 上面的对象到 `/api/works/<work>/style`。参考书与作品设置示例见[文风参考库](styles.md)。

## EPUB 导入

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/import/sample` | 传 `{}`，导入随项目提供的《云海来信》。同名目录已存在时返回 409 |
| POST | `/api/import/epub/scan` | `filename` 为文件名，`data` 为文件内容的 Base64 字符串，返回 `scan_id`、`items` 和建议选择 |
| POST | `/api/import/epub/commit` | 提交 `scan_id`、`work`、`body_indices`、`start_number`，可选 `include_intro`、`intro_index` 和 `overwrite` |
| DELETE | `/api/import/epub/<scan>` | 放弃扫描并释放缓存，`<scan>` 是扫描返回的 `scan_id` |

选择条目使用扫描结果中每项的 `index`，与导入后的章号分开。导入成功后检查 `written` 和 `missing_chapters`。扫描已过期或服务已重启时，需要先重新上传。

## 整书总结与封面

`GET /api/works/<work>/cover` 返回封面版本 `version`、两步模型选择 `settings`、总结 `summary`、美术描述 `brief`、图片列表 `assets` 和正式封面编号 `selected_id`。传入 `?profile_id=...&model=...` 可按指定总结模型估算 `plan`，其中 `chapters`、`chars`、`chunks`、`calls` 和 `version` 分别为章数、字数、原文批数、含合并在内的总步骤和原文版本。`completed` 为当前书稿及总结配置可复用的已保存步数。预计还需请求 `calls - completed` 次，未计入无效回复每步最多 2 次的重试及兼容性重试。估算不调用模型，也不会返回中间笔记。若无法估算，查看 `plan_error`。已生成总结的原文有变化时，`stale` 为真。

向同一路径 POST 操作时，带上最近一次读取的封面 `version` 和下表的 `action`。模型任务返回 `job`，完成后重新 GET。其他操作直接返回更新后的封面状态。

| action | 其他参数 | 结果 |
| --- | --- | --- |
| `save` | 任选 `settings`、`summary`、`brief` | 保存本书设置与草稿 |
| `upload` | `kind` 选同品类 `genre` 或同内容 `content`，另传文件名 `name` 和无前缀的 Base64 `data` | 仅存到工作区 |
| `select` | 图片 `id` | 选用同内容原图或生成图，书架返回 `cover_url` |
| `remove` | 图片 `id` | 移除未被选为正式封面的图片 |
| `summarize` | `source_version` 填估算时的 `plan.version`，`completed` 填 `plan.completed` | 启动或继续 `cover-summary` 任务。已确认步数变更时返回 409，旧客户端未传步数时按当前进度继续 |
| `generate` | 修改时传底图 `source_id` 和要求 `instruction` | 启动 `cover-image` 任务并保留原版本 |

两种模型任务都可带上 `save` 的字段。分别用 `settings.summary` 与 `settings.image` 指定 `profile_id` 和 `model`，生图另可传 `mode`，可选 `auto`、`images`、`chat` 或 `responses`。订阅组的 `mode` 只支持 `auto`。`agy` 两类参考图和修改底图按图片 ID 去重后合计最多 3 张。`codex` 最多 6 张参考图，另可加 1 张修改底图。任务必须传入配置接口的版本 `profile_version`，并在用户核对服务、发送内容和费用后传 `consent: true`。请勿提交密钥。具体发送范围与限制见[总结与封面](covers.md)。

`GET /api/works/<work>/cover/assets/<id>` 返回原始图片，追加 `?thumb=1` 读取缩略图或 `?download=1` 下载原件。图片与作品 API 使用相同的登录会话。

## 登录与设置

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET / POST | `/login` | 登录页与表单提交。表单字段为 `token` 和可选的 `next` |
| GET | `/logout` | 清除登录 Cookie |
| GET / POST | `/api/settings/credentials` | 读取配置状态，或保存、启用、删除配置组。也可更新 `API_KEY`、`API_BASE_URL`、`API_MODEL`、`API_PROTOCOL`。接口不返回密钥原值 |
| POST | `/api/settings/credentials/verify` | 用已启用的配置请求模型列表 |
| POST | `/api/settings/credentials/models` | 按协议发现模型。API 组使用地址和密钥，已保存的组可传 `id`、`version` 并沿用同一地址的密钥 |
| POST | `/api/settings/credentials/refresh` | 重新拉取并保存指定组的模型列表与能力。只接受已保存组的 `id`、配置 `version` 和可选布尔值 `prune` |
| GET / POST | `/api/tools` | 列出外部工具，或用 `id` 和 `url` 更新目标地址 |

模型列表同时返回 ID 数组 `models`、按模型 ID 索引的 `capabilities` 和来源标识 `capabilities_source`。每个模型记录 `image_input`、`image_output`、`text_input`、`text_output`、`context_length`、`max_input_tokens` 和 `max_output_tokens`，未知为 `null`。通过 `action: "save_profile"` 保存配置组时一并提交上述三项和配置版本 `version`。切换服务地址或协议后应重新请求。

调用 `/refresh` 时，服务器使用该组保存的连接或本机订阅。默认保留旧 ID，更新本次列出的模型能力，并保留当前模型和启用组。指定 `prune: true` 可移除此前有服务记录、本次未列出的非当前模型。检测到分页、不完整结果或达到 500 个模型上限时跳过清理。拉取失败或没有有效模型时保留原配置。配置版本冲突或有任务运行时返回 409。

刷新成功后，`status` 包含最新配置状态和版本。`count` 是本次拉取的有效 ID 数，`image_info` 是明确提供图像输入或输出信息的模型数，包含明确不支持的模型。`added`、`removed` 和 `missing` 分别统计新增、移除和保留的未列出旧模型（当前模型单独用 `missing_current` 表示）。`changed` 表示列表或能力发生变化，`truncated` 表示结果可能不完整。

[agy 和 Codex 订阅](subscriptions.md) 使用面板主机上的官方 CLI 登录。向 `/api/settings/credentials/models` 提交 `{"protocol":"agy"}` 或 `{"protocol":"codex"}` 即可发现模型。保存组时沿用对应的 `protocol`，省略 `base_url` 和 `api_key`。CLI 路径由部署环境指定。`configured` 和 `all_set` 仅反映配置状态。

发现模型和验证连接时，两种订阅都会检查账号并读取模型列表。`agy` 的模型发现不受单组额度耗尽影响。对已启用的 `agy` 配置组发送 `POST /api/settings/credentials/verify`，请求体为 `{}`，可核对当前模型是否在列表中及对应订阅额度，不生成内容或保存配置。每次生成前还会重新检查额度。`codex` 要求 ChatGPT 登录，在实际生成前检查 CLI 报告的用量限制。验证成功无法确认生图权限或保证后续请求成功。

登录凭证属于面板。模型凭证保存在运行面板的机器上。不要在请求示例、工单或日志中公开它们。
