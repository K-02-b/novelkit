# NovelKit

NovelKit 是一款**面向中文长篇小说的 AI 英译工作台**。导入 EPUB 或分章文本，按章生成英文初稿，再对照原文逐段校稿。用术语库和跨章检索统一译名，给每部作品选一组英文原作或已校译文作风格参考。遇到不自然的对白，选中那一段就能单独重译或精修。

[本地启动](#本地启动) · [试读示例](#试读示例) · [翻译第一章](#翻译第一章) · [文风参考库](#文风参考库) · [命令行](#命令行) · [文档索引](#文档索引) · [English](README.en.md)

![NovelKit 中英对照阅读器。左侧是中文原文，右侧是英文译文，两侧用相同颜色标出对应术语。](docs/images/reader.jpg)

> 小舟走下石阶，岸边系着一叶小舟。
>
> Xiaozhou walked down the stone steps. A small boat was moored by the shore.

前一个「小舟」是人名 *Xiaozhou*，后一个是船 *boat*。在 NovelKit 里，可以给同一个词登记两种语境。翻译时，模型能参考这两条记录和其他章节里的用法。校稿时，点击高亮词就能核对译法。

<details>
<summary>查看书架、术语库和手机阅读界面</summary>

| 作品概览 | 作品术语库 |
| --- | --- |
| ![按书名查找作品，从进度卡跳到下一章待译正文](docs/images/overview.jpg) | ![查看译法、语境、来源和冲突记录](docs/images/work-glossary.jpg) |

| 全局术语库 | 模型设置 |
| --- | --- |
| ![管理多部作品共用的译法](docs/images/global-glossary.jpg) | ![配置模型服务并验证连接](docs/images/settings.jpg) |

手机上，同一行的原文和译文上下排列。点行号即可选段，在底部工具栏动手校稿。

<img src="docs/images/reader-mobile.jpg" width="300" alt="手机上的中英对照阅读器"> <img src="docs/images/reader-selection.jpg" width="300" alt="点行号后，可以手改译文、局部重译或精修选中段落">

</details>

## 本地启动

准备 Git 和 **Python 3.10 或更高版本**。仓库已包含构建好的 Vue 3 界面，日常使用无需安装 Node.js 或数据库。

**macOS / Linux**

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

启动后浏览器会打开[本机工作台](http://127.0.0.1:8897/)。保持终端运行，按 `Ctrl+C` 停止服务。下次从项目根目录执行最后一条启动命令即可。

## 试读示例

**无需 API Key。** 打开空书架，点击「导入示例《云海来信》」。面板会在当前工作区创建一份可编辑的副本，并打开第 1 章。已有同名目录时会停止导入。

<details>
<summary>书架上已有其他作品时，手动复制示例</summary>

将 [《云海来信》示例目录](docs/examples/云海来信) 整个复制到 `works/` 下，或在项目根目录另开终端执行以下命令。已有同名作品时，命令会停止，原有文件保持不变。

```bash
python3 -c "from shutil import copytree; copytree('docs/examples/云海来信', 'works/云海来信')"
```

Windows 可把 `python3` 换成 `py -3`。如果改过工作区路径，请将示例复制到实际工作区。回到「作品概览」，刷新后点《云海来信》打开第 1 章。

</details>

1. 在第 1 章的中英对照里点击「小舟」，查看人名和船只两种译法。
2. 切到「术语库」，搜索「小舟」，核对每条译法的语境和来源。
3. 在第 1 章点行号 **2**，选择「手改译文」。试着把 *The room was empty.* 改成 *No one was inside.*，保存后点「对比原译」检查改动。
4. 点击「待译 · 第 2 章」打开只有中文原文的下一章。也可以点章号打开目录，筛选待译章节。

## 翻译第一章

| 步骤 | 在面板中操作 |
| --- | --- |
| 准备书稿 | 点「导入中文 EPUB」，核对简介、正文和起始章号。追加新卷时选择从末章后续接。已有分章文本可直接按[示例目录](docs/examples/云海来信)存放。 |
| 连接模型 | 在「设置 → 模型 API」填写 API 地址、模型 ID 和 API Key，保存后点击「验证连接」。支持兼容 OpenAI Chat Completions 的服务，默认连接 DeepSeek。 |
| 指定译名 | 选中原文中的词句，点「指定术语」，或在「作品术语库」录入。固定译名选「固定术语」，同词多义选「语境术语」。 |
| 生成初稿 | 在待译章节直接点「翻译本章」。检索、提示词和重建术语在「翻译选项」中设置。 |
| 对照修订 | 点一个或多个行号，选择「局部重译」或「精修选中」。用「对比原译」和上下箭头逐处核对。整章重译在「更多操作」里。 |

**译名优先级**按整本书、全局、最早登记该词义的章节排列。改动术语不会批量改写已译正文。「跨章检索 RAG」默认从前后文择优取证。想避免看到后文，选「只查前文」。取消「模型提名关键词」可以省下每批一次的提名请求。详见[术语与检索](docs/glossary.md)。

**哪些内容会发给模型服务？** 验证连接会请求模型列表。翻译、精修、回译和评审会发送相关正文、提示词和术语，可能产生费用。阅读和手工编辑无需调用模型。

## 文风参考库

同样是悬疑小说，追问线索时的对白和发现线索后的独白需要不同的节奏。可以给它们选用不同的参考章。

1. 从「中英对照 → 文风参考」进入，上传英文 EPUB 或 UTF-8 TXT，或者选用已校对的译文。给参考书添加「悬疑」等分类。校完一章也可以直接点「更多操作 → 将本章译文加入参考库」。
2. 选几章点「AI 总结选中章节」，或不选章，按全书抽样。检查草稿，点击「填入说明并合并分类」，改好后保存参考书。也可以直接手写说明。
3. 点「按分类匹配」带入分类，或勾选 1 到 4 章后点「固定到作品」。检查目标书名和「本章匹配预览」，确认后保存。可同时使用这两种方式。

**每部作品默认关闭。** 导入和匹配预览在面板服务端完成。AI 总结需单独确认，最多发送 8 章共 12,000 个样本字符。启用后，翻译默认只附带参考章统计和已保存的说明。另行勾选后，才会附带英文短片段。

[使用示例与隐私设置](docs/styles.md) · [翻译链路审查与召回评测](docs/agent-review.md)

![为《云海来信》配置固定章节，预览同类英文原作和已有译文的匹配结果](docs/images/style-matching.jpg)

## 文件与恢复

每部作品占一个目录。正文使用 UTF-8 纯文本，每行一段，可以直接用文本编辑器打开。

```text
works/云海来信/
├── 1_origin.txt          第 1 章原文
├── 1_translated.txt      第 1 章译文
├── 2_origin.txt          第 2 章原文，等待翻译
└── glossary.json         仅对这部作品生效的术语
```

| 遇到的情况 | 去哪里找 |
| --- | --- |
| 想找回覆盖或删章前的文件 | 作品目录内的 `.backups/` |
| 模型返回前，有人在另一窗口改了正文 | 当前正文保留。到工作区的 `.pending/` 查看待合并结果，路径见任务日志 |
| 模型改错数字、采用冲突译名，或任务期间相关术语或文风参考发生变化 | 查看任务日志和工作区的 `.pending/`，对照原文手工合并被拦截的候选稿 |
| 误删整部作品 | 工作区的 `.trash/`。把对应目录移回工作区并恢复原书名 |
| 刷新了尚未保存的编辑页 | 在原标签页打开同一章、同一侧，点击「恢复草稿」。关闭标签页前请先保存 |

旧版章节术语没有人工来源标记。第一次使用「重建本章术语」前，请把需要保留的译法打开并保存一次，或将它们登记到「整本书」。

## 命令行

面板和 Python 脚本共用工作区、术语库和模型配置。以下示例从仓库根目录执行。

```bash
# 离线预演，查看第 2 章将使用的上下文和术语命中数
.venv/bin/python scripts/translate.py --dir docs/examples/云海来信 --chapter 2 --dry-run

# 以下命令使用已复制到工作区的示例。第一条会调用已配置的模型
.venv/bin/python scripts/translate.py --dir 云海来信 --tasks 1 --rag
.venv/bin/python scripts/check.py --dir 云海来信 --chapter 2 --zh --emoji
```

`--tasks N` 默认跳过已有译文的章节。**显式使用 `--chapter` 会处理指定章节，即使已有译文。** 批量运行前可先加 `--dry-run` 核对范围。

## 文档索引

| 想做什么 | 从这里开始 |
| --- | --- |
| 了解阅读器、键盘操作、提示词和草稿恢复 | [面板使用指南](webpanel/README.md) |
| 批量翻译、回译、评审或拆分 EPUB | [命令行手册](docs/cli.md) |
| 上传英文原作、复用已校译文、固定章节 | [文风参考库](docs/styles.md) |
| 理解模型收到的上下文、召回与写回检查 | [翻译链路审查](docs/agent-review.md) |
| 处理术语冲突、调整跨章检索 | [术语库说明](docs/glossary.md) |
| 修改 Vue 界面，运行前后端测试 | [开发与测试](webpanel/README.md#开发与测试) |
| 对接 Python 服务，订阅实时任务日志 | [HTTP 接口](docs/api.md) |
| 在服务器部署，配置登录与 HTTPS | [部署指南](deploy/cloud.md) · [systemd 服务](deploy/systemd/README.md) |

## 数据与许可

- 默认监听 `127.0.0.1:8897`。远程使用请配置面板访问令牌和 HTTPS，或使用 SSH 隧道。面板访问令牌与模型密钥分开保管。
- `works/`、`.env` 和 `log/` 默认由 Git 忽略。全局术语库 [config/glossary.json](config/glossary.json) 受 Git 跟踪，提交前请检查其中是否有私有内容。
- 请只处理自己创作、已获相应授权或属于公有领域的作品。侧栏的「作品导出工具」连接自行部署的第三方服务，使用核心功能无需安装它。
- NovelKit 采用 [MIT 许可证](LICENSE)。前端依赖的许可见[第三方许可声明](webpanel/static/THIRD_PARTY_LICENSES.md)。
