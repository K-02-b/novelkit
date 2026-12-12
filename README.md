# NovelKit — 网文翻译工作台

> 中文网文的英译工作台。用浏览器管理作品、对照原文、统一术语，按章翻译或逐段精修。提供 Vue 3 面板和 Python 命令行工具。

## 界面预览

桌面上逐段并排对照，窄屏上每段原文后接译文。相同术语在两侧用同一种颜色标出。

![中英对照](docs/images/reader.jpg)

| 概览 | 作品术语库 |
| --- | --- |
| ![概览](docs/images/overview.jpg) | ![作品术语库](docs/images/work-glossary.jpg) |

| 全局术语库（所有作品共用） | 设置（模型 API 与外部工具） |
| --- | --- |
| ![全局术语库](docs/images/global-glossary.jpg) | ![设置](docs/images/settings.jpg) |

> 截图使用自造的示例文本，仅用于演示界面。

## 安装与启动

日常运行需要 Git 和 Python 3.10+。仓库包含已构建的 Vue 3 前端，无需安装 Node.js。
翻译、评审和回译需要 OpenAI 兼容的模型服务，默认使用 DeepSeek。

```bash
git clone https://github.com/K-02-b/novelkit.git
cd novelkit
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env            # 填入 API_KEY（默认 DeepSeek）
./webpanel/run.sh --open        # 浏览器打开 http://127.0.0.1:8897/
```

1. 打开「导入 EPUB」。选择文件、预览条目并确认导入。远程部署时，文件会上传到面板服务器。
2. 在「设置」里保存 API 地址、模型 ID 和密钥。验证连接会向模型服务请求模型列表。
3. 打开作品的「中英对照」，展开「本章操作」开始翻译。页面会显示任务日志。
4. 通过「选择段落」进行局部重译或精修。术语库可以按作品和语境维护译法。
5. 进入「编辑」直接修改正文。保存前会备份旧文件。

**外部工具（可选）**：侧栏「作品导出工具」只是**同源反向代理**到你**自行安装**的
第三方程序（本项目不附带、不分发）。需要时按
[「可选：作品导出工具」](#可选作品导出工具第三方) 安装并让它只监听本机。
不想用它也不用装，其余功能完全不受影响。

面板默认只监听 `127.0.0.1:8897`，仅本机可访问；要放到云服务器上见
[部署](#部署) 与 [`deploy/cloud.md`](deploy/cloud.md)。

## 面板能做什么

| 页面 | 主要操作 |
| --- | --- |
| 作品概览 | 按书名搜索，查看翻译进度，跳到下一章待译正文 |
| 中英对照 | 并排阅读或单独看一侧，搜索、调整字号、查看术语和批注、复制英文。按作品记住阅读位置 |
| 本章操作 | 翻译整章、精修整章或选中段落、局部重译、补充提示词、指定术语、删除本章 |
| 作品术语库 | 搜索生效词条，按章筛选，查看冲突记录。点击词条核对来源、编辑或删除 |
| 全局术语库 | 维护所有作品共用的译法和说明 |
| 编辑 | 修改原文与译文，新建章节，重命名作品，移入工作区 `.trash/` |
| 导入 EPUB | 按书内阅读顺序预览，指定简介、选择正文和起始章号 |
| 设置 | 管理模型配置和可选第三方工具地址 |

### 避免覆盖手工修改

面板保存、删除和提交翻译时会校验原文及译文版本。后台任务返回时如果正文已经变化，
会保留当前文件，并将待合并译文放入工作区 `.pending/`。任务日志会显示路径。
覆盖和删除前的副本位于作品目录 `.backups/`，备份失败会中止相应操作。
编辑器在当前浏览器标签页暂存未保存的正文。请在关闭标签页前保存重要草稿。

使用说明、HTTP 接口和前端开发步骤见 [面板文档](webpanel/README.md)。

## 术语库一致性

同一词条和语境按下表从上到下取值。

| 优先级 | 文件 | 维护方式 |
| --- | --- | --- |
| 1 · 整本书 | `works/<作品>/glossary.json` | 在整本书范围指定，优先于全局记录 |
| 2 · 全局 | `config/glossary.json` | 在「全局术语库」维护，供所有作品共用 |
| 3 · 章节 | `works/<作品>/glossary_<章号>.json` | 从首次登记的章节起生效，支持模型提取和人工指定 |

模型提出的冲突默认记入 `glossary_conflicts.jsonl`。命令行 `--allow-term-changes` 可以更正更早章节中自动提取的译法。
作品、全局和已标记为人工指定的章节词条不受此选项影响。需要修改时请在对应范围编辑。

机制细节与常见问题见 [`docs/glossary.md`](docs/glossary.md)。

### RAG 语境检索（`--rag`）

翻译前自动挑出"可能有特定内涵"的候选词，回到全书（默认只看后文）检索它们的用法语境，
作为**仅用于消歧**的参考喂给模型，并在提示词里明确禁止剧透与复述。

- 候选词优先取人工词条；其余靠新词发现：一个中文片段要同时满足**凝固度**
  （几个字"抱团"，不是跨词拼接）与**自由度**（左右邻字有变化，是独立词而非长词的残余片段），
  且全书不算普遍。命中"叫做/称为/是指/意味着"等定义句式、以及**首次出现在本章**的新概念会额外加权。
- **还会先问一次模型**：让模型自己列出"值得先查全书语境"的词，再把它的提名和启发式候选一起检索。
  提名结果会逐条校验（必须原样出现在本章、2~8 字、不在 `fixed_terms` 里），凭空造词会被丢掉。
  这次调用只多花一次小请求；不想要就加 `--no-rag-ask`，退回纯启发式。
- 片段优先取"像在解释这个词"的句子，并尽量分散在不同章节；预算按词条均摊，
  预算紧张时缩短每条片段，而不是把后面的候选词整块丢掉。
- 默认 10 个词 × 3 条片段、9000 字符预算，可用
  `--rag-terms` / `--rag-snippets` / `--rag-scope` / `--rag-window` / `--rag-budget` 调整。

## 命令行（可选）

面板覆盖了日常操作。需要批量跑、写脚本、或在没有浏览器的机器上工作时，
`scripts/` 下的入口可以直接调用（`--dir` 的相对名字优先在 `works/` 里查找）：

```bash
# 把工作区里 my-novel 尚未翻译的章节翻完
.venv/bin/python scripts/translate.py --dir my-novel --tasks 9999

# 指定章节；--dry-run 只组装提示词，不调用 API、不写文件
.venv/bin/python scripts/translate.py --dir my-novel --chapter "1-4 6 8-9" --dry-run

# 中文残留 / 回译 / AI 评审
.venv/bin/python scripts/check.py --dir my-novel --chapter "1-5" --zh --back --review

# 局部重译选中的段落
.venv/bin/python scripts/retranslate.py --dir my-novel --chapter 12 --rows "3,7-9"
```

| 脚本 | 用途 |
| --- | --- |
| `scripts/translate.py` | 整章翻译（含回译 / 评审 / RAG / 术语库维护） |
| `scripts/check.py` | 中文残留检测、回译、AI 评审 |
| `scripts/retranslate.py` | 只重译选中的段落 |
| `scripts/refine.py` | 逐段点评 + 修订 + 改动理由 |
| `scripts/split_epub.py` | 把 EPUB 拆成一章一个 txt（面板的「导入 EPUB」更好用） |

完整参数、行号约定与文件结构见 [`docs/cli.md`](docs/cli.md)。

## 项目结构

```
config/                 全局配置（人工维护，随仓库走）
  glossary.json         全局术语库（所有作品共用）
  prompt.txt            默认翻译提示词模板
novelkit/               共享基础库
  align.py              Gale-Church 中英段落对齐（支持合并/拆分，不丢不重）
  config.py             .env / API Key / 目录约定（works/ 工作区）
  epub_order.py         解析书内阅读顺序和章节建议
  storage.py            跨进程写锁、章节版本与备份
  glossary.py           术语库读写、冲突拦截、tracker
  llm.py                OpenAI 兼容客户端、退避重试、健壮 JSON 抽取
  prompt.py             提示词组装（整章翻译与局部重译共用同一份）
  rag.py                术语上下文检索
  text.py               章节号解析、标点规范化、原子写入
  ui.py                 终端配色与日志
scripts/                命令行入口（详见 docs/cli.md）
  translate.py / check.py / retranslate.py / refine.py / split_epub.py
webpanel/               Python HTTP 服务与 Vue 3 面板
  server.py             HTTP 服务 + 路由 + 静态文件 + 访问令牌
  services/             library / editor / credentials / jobs / import_epub …
  frontend/             Vue 3 + Vue Router + Vite 源码和前端测试
  static/               随仓库发布的生产构建产物
works/                  作品工作区：导入的作品都放这里（不入库，可用 NOVELKIT_WORKSPACE 挪走）
deploy/                 云服务器部署：systemd 单元、Nginx 示例、部署指南
docs/                   cli.md（命令行细节）、glossary.md（术语库机制）、images/（README 截图）
tests/                  离线回归测试（网络层打桩，不消耗 API 额度）
```

`.env`、`.venv/`、`works/`、`log/` 都已在 `.gitignore` 里，不会误提交。

## 部署

本机一条命令即可（见文首）。云服务器上需要注意：

```bash
cp webpanel/panel.env.example webpanel/panel.env
TOKEN="$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')"
sed -i "s|^#\?PANEL_TOKEN=.*|PANEL_TOKEN=$TOKEN|" webpanel/panel.env
chmod 600 webpanel/panel.env
echo "访问令牌：$TOKEN"                 # 记下来，首次登录要用

sudo ./deploy/install-services.sh      # systemd 开机自启
# 没有 systemd 时： ./deploy/services.sh start|stop|restart|status
```

**访问地址**（按你的部署方式选一行）：

| 部署方式 | 打开这个地址 |
| --- | --- |
| 本机（默认，只监听 `127.0.0.1`） | `http://127.0.0.1:8897/` |
| 云服务器 + Nginx 反代（推荐） | `https://你的域名/` |
| 直接监听公网 + 令牌 | `http://<服务器IP>:8897/` |

首次登录用一次性链接：`https://你的域名/?token=<上一步生成的令牌>`（直接监听公网时把域名
换成 `<服务器IP>:8897`）。面板会写入一枚 HttpOnly Cookie 并跳回首页，之后正常打开地址即可，
不用每次带令牌；换浏览器或清了 Cookie 就再登录一次，「设置」页有「退出登录」。

> 面板监听非回环地址时**强制要求**访问令牌，没设就拒绝启动。
> 更稳的做法是只监听 `127.0.0.1`，用 Nginx 反代上 HTTPS，防火墙只放 22/80/443。

完整步骤、安全清单与常见问题见 [`deploy/cloud.md`](deploy/cloud.md)。

### 可选：作品导出工具（第三方）

> 面板**不提供**任何内容获取功能。侧栏的「作品导出工具」只是**同源反向代理**到你
> 自己安装的第三方程序（默认 [Tomato-Novel-Downloader](https://github.com/zhongbai2333/Tomato-Novel-Downloader)，
> 作者 [@zhongbai2333](https://github.com/zhongbai2333)，MIT 许可），
> 用来把**你自己作品的原文**导出成本地文本。
>
> ⚠️ 请只处理**你自己创作**、或**已获授权 / 属于公有领域**的作品。下载、翻译、传播
> 他人作品可能侵犯著作权，后果由使用者自负；本项目不分发、不托管任何第三方内容。

按上游 Releases 安装并让它只监听本机：

```bash
mkdir -p ~/.local/share/tomato && cd ~/.local/share/tomato
wget -O TomatoNovelDownloader \
  https://github.com/zhongbai2333/Tomato-Novel-Downloader/releases/download/v2.4.15/TomatoNovelDownloader-Linux_amd64-v2.4.15
chmod +x TomatoNovelDownloader

TOMATO_WEB_ADDR=127.0.0.1:18423 TOMATO_WEB_PASSWORD='换成你的密码' \
  setsid nohup ./TomatoNovelDownloader --server --data-dir "$PWD" \
  > "$PWD/webui.log" 2>&1 &
```

然后在面板「设置 → 外部工具」确认地址；不想用反代就加 `--no-tool-proxy`
启动面板，侧栏入口会退回直连该地址。

## 配置项

`.env`（已被 `.gitignore` 忽略，权限建议 `600`），面板「设置」页可以直接改：

| 键 | 说明 |
| --- | --- |
| `API_KEY` | 翻译模型 API Key（必填） |
| `API_BASE_URL` | 模型 API 地址，留空用内置默认 `https://api.deepseek.com` |
| `API_MODEL` | 模型 ID，留空用内置默认 `deepseek-flash` |
| `NOVELKIT_WORKSPACE` | 可选：作品工作区位置，默认 `<项目根>/works/` |

面板运行参数可选写进 `webpanel/panel.env`：`PANEL_HOST`、`PANEL_PORT`（默认 8897）、
`PANEL_TOKEN`、`PANEL_TOOL_PROXY`；命令行也可传 `--host` / `--port` / `--token` / `--no-tool-proxy`。

## 测试

全部离线（网络层打桩，不消耗 API 额度）：

```bash
.venv/bin/python tests/test_novelkit.py      # 基础库：术语库 / RAG / 对齐 / 提示词
.venv/bin/python tests/test_glossary_rag.py  # 术语库规则与检索
.venv/bin/python tests/test_local_api.py     # 本地 API 调用
.venv/bin/python tests/test_webpanel.py      # 面板服务、路由、编辑与任务
.venv/bin/python tests/test_regressions.py   # 写入保护、CLI、导入和术语回归
```

前端单元测试和可选 Chromium 端到端测试见 [开发与测试](webpanel/README.md#前端开发与测试)。

## 使用须知与合规

- 请只翻译你**拥有版权或已获授权**的作品（自己的作品、授权翻译、公有领域文本）。
- 本工具**不提供**任何内容获取功能；侧栏的「作品导出工具」只是转发到你自行安装的第三方程序，
  只应用于**你自己创作、或已获授权 / 属于公有领域**的作品。下载、翻译、传播他人作品可能
  侵犯著作权，其用途与法律边界由你自己判断，本项目不承担相应责任。
- 把译文**发布**到任何平台、以及下载他人作品，都可能涉及信息网络传播行为；
  未经许可的这两件事都可能构成侵权。本项目只做本地翻译与校对，不对你的使用方式负责。
- 分享日志前先脱敏：`log/`、`*_review.txt` 里可能包含完整提示词与正文。

## 许可

见 [LICENSE](LICENSE)。
