# NovelKit Web 面板

前端使用 Vue 3、Vue Router 和 Vite，后端由 Python 提供页面和 JSON 接口。生产资源已经包含在 `static/`，日常使用无需安装 Node.js。

## 快速开始

```bash
git clone https://github.com/K-02-b/novelkit.git
cd novelkit
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env              # 填入 API_KEY（默认 DeepSeek）
./webpanel/run.sh --open          # → http://127.0.0.1:8897/
```

云服务器（带访问令牌 + systemd 常驻）：

```bash
cp webpanel/panel.env.example webpanel/panel.env
TOKEN="$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')"
sed -i "s|^#\?PANEL_TOKEN=.*|PANEL_TOKEN=$TOKEN|" webpanel/panel.env
chmod 600 webpanel/panel.env
sudo ./deploy/install-services.sh
# 配置 HTTPS 后打开面板，在登录页输入令牌
```

### 日常启动方式

```bash
# 方式一：用封装脚本（推荐）
./webpanel/run.sh                 # http://127.0.0.1:8897/（仅本机）
./webpanel/run.sh --port 9000     # 换端口
./webpanel/run.sh --open          # 启动后自动打开浏览器
./webpanel/run.sh --host 0.0.0.0 --token <令牌>   # 云服务器（见 deploy/cloud.md）

# 方式二：直接用解释器
.venv/bin/python webpanel/server.py

# 方式三：systemd 常驻
sudo ./deploy/install-services.sh
```

> `webpanel/panel.env`（模板 `panel.env.example`）可预置 `PANEL_HOST` / `PANEL_PORT` /
> `PANEL_TOKEN`，`run.sh`、systemd 单元与 `deploy/services.sh` 都读它。

Python 标准库足以启动面板和使用阅读、编辑、术语功能。翻译需要 `openai`，导入 EPUB 需要 `EbookLib` 和 `beautifulsoup4`。建议使用安装了 `requirements.txt` 的虚拟环境。

## 前端开发与测试

开发时使用 Node.js 22.12+ 和 npm。在仓库根目录运行以下命令。

```bash
cd webpanel/frontend
npm ci
npm test
npm run build
```

`npm run watch` 会监听源码并重建静态文件。另开一个终端运行 `./webpanel/run.sh`，在浏览器中访问 Python 面板。
界面源码位于 `webpanel/frontend/src/`，图标来自 `public/`。构建会重新生成 `webpanel/static/`，请把源码、锁文件和对应的生产资源一起提交。

浏览器测试使用临时安装目录、模拟模型服务和独立的 EPUB，不需要真实的 API Key。在仓库根目录执行以下命令。

```bash
.venv/bin/python -m pip install playwright
.venv/bin/python -m playwright install chromium
.venv/bin/python tests/browser_webpanel.py
```

已有 Chromium 时可以跳过浏览器下载。测试优先使用环境变量 `CHROMIUM` 指定的可执行文件，其次使用系统 `chromium`，最后使用 Playwright 安装的浏览器。

## 界面与操作

### 作品概览和阅读位置

按书名搜索作品，点击书名进入阅读器，或从进度卡跳到下一章待译正文。桌面侧栏列出作品和外部工具，窄屏可点左上角展开。右上角切换深色和浅色。
每部作品单独记住最近一次读到的章节。第一次打开先读简介（第 0 章），没有简介则读第一章。显式章节链接优先。

已保存的 `#/work/<作品>/reader/<章号>`、`#/work/<作品>/<章号>` 和 `#/work/<作品>/edit/<章号>` 链接仍可使用。

### 中英对照

<img src="../docs/images/reader-mobile.jpg" width="320" alt="手机上的中英对照">

- 选择对照、仅原文或仅译文。桌面左右并排，手机上同一组原文和译文上下排列。字号、阅读模式和高亮偏好保存在当前浏览器。
- 搜索框匹配当前显示的正文，回车或向下键跳至下一处，Shift + 回车或向上键跳至上一处，Esc 清空搜索。
- 同一个词的中英文共用高亮颜色。虚线表示正文里没有匹配到登记的译法，也可能是词形变化。悬停查看，点击固定提示，Esc 关闭。
- 「复制英文」按文件顺序复制译文。手工框选时，阅读器只处理正文选区并去掉多余空行。
- Gale–Church 算法允许两侧段落合并、拆分或留空。行号从 1 开始，指对齐后的行。局部修改按原段落位置回填，即使前后有相同句子也不会替换到另一处。

### 本章操作

1. 「翻译本章」调用整章翻译，已有译文时需要确认。RAG 会参考其他章节中候选术语的用法，可在此关闭。
2. 「精修整章」处理所有有原文的段落。「选择段落」支持精修或局部重译指定行。勾选「精修时忽略初稿」可要求模型独立重译并提供理由。精修批注只在当前文本与修订内容仍相符时显示。
3. 「补充提示词」为每本书分别保存翻译、局部重译、精修三份说明。离开输入框、按 Ctrl / ⌘ + S 或发起任务时保存。作品改名时提示词会随之迁移。
4. 「指定术语」可添加整本书、全局或章节记录。「重建本章术语」重建自动记录，保留面板登记的人工记录。详见 [术语说明](../docs/glossary.md)。
5. 「删除本章」先备份原文、译文、回译、评审、批注及章节术语。删除后打开相邻章节，最后一章删除后仍能在原作品中新建章节。

服务同时运行一个翻译任务。点击顶部任务栏展开实时日志或停止任务。浏览器刷新时会重新连接服务中的任务，重启 Python 服务后无法恢复旧进程的实时状态。日志位于 `log/panel_jobs/`。

### 编辑与冲突恢复

选择章号和原文或译文，输入正文后点击保存或按 Ctrl / ⌘ + S。「新建章节」默认使用最大章号加一，编号 0 表示简介。重名文件不会被新建操作覆盖。
切换页面前会提示未保存的修改。若浏览器允许，输入内容暂存于当前标签页的 `sessionStorage`，重新打开同一作品、章节和文本侧可恢复。关闭标签页后草稿可能消失。

- 原文或译文被其他窗口改动时，保存接口返回 HTTP 409。可以下载本地草稿，重新载入服务器版本并核对。
- 后台任务完成时会再次核对版本。发现正文已变化时保留人工修改，模型译文写到工作区 `.pending/`，具体文件名见任务日志。
- 正文写入会在作品的 `.backups/` 保留旧版。备份失败时停止写入。使用临时文件和原子替换，多个文件仍分别落盘。
- 「作品管理」可重命名或将整本书移入 `.trash/`。可手工把其中的作品目录移回工作区。移入回收站时原有提示词会按回收站相对路径保留在 `webpanel/prompt_snippets.json`。

### 导入 EPUB

点击或拖入文件即上传至**当前面板服务器**。上传临时文件在解析结束后删除，提取文本留在服务进程内供预览和导入。最多保留 8 次扫描，超过 30 分钟的条目在后续访问时清理。确认成功或重新选书时释放对应缓存。

根据书内阅读顺序排列文档，默认跳过导航、空白页和附加条目。选择简介后单独写入 `0_origin.txt`，正文从指定章号开始连续编号。可展开预览后手工更正推荐选择。发现原书编号有缺口时，导入后会提示核对。覆盖原文不会自动替换对应的旧译文。

### 设置

「模型 API」管理 `API_BASE_URL`、`API_MODEL`、`API_KEY`，面板和命令行共用。密钥不会回显，留空保留旧密钥。恢复默认值会清空自定义模型地址和模型 ID。验证连接请求模型列表，实际翻译仍取决于模型权限、额度和兼容性。翻译、回译和评审会将相关文本发送给配置的模型服务。

### 外部工具反代（/tools/&lt;id&gt;/）

侧栏「工具」不直连外部地址，而是打开面板同源路径 `/tools/<id>/`，由服务端转发：

| 路径 | 行为 |
| --- | --- |
| `/tools/tomato/` | 转发到目标 `/`，并把响应体里的根绝对路径（`/assets/`、`/api/`、`/download/`、`/download-zip/`）改写成 `/tools/tomato/...` |
| `/tools/tomato/<其余>` | 原样转发（任意方法）；`Location`、`Set-Cookie` 的 Path 收进子路径 |
| `/tools/tomato` | 302 到带结尾斜杠的版本 |
| 其它 id | 404（不在注册表里的一律不转发） |

- 改写前缀写在 `services/tools.py` 的 `proxy_prefixes`，换别的 WebUI 时按它实际用的路径改；
- 上游必须是**纯 HTTP 轮询**型界面：本例的下载器 WebUI 靠自己轮询接口刷新进度，
  不需要 WebSocket/SSE。若某个工具依赖 WebSocket，这个反代不适用
  （面板**自身**的任务日志走 SSE，见下方 `/api/jobs/<id>/stream`）；
- 上游若坚持 gzip 压缩（不理会 `Accept-Encoding: identity`），响应体会原样透传、
  不做改写，此时它的静态资源仍可能 404；
- 只允许打到配置里那一台主机（`../`、`//` 不会改主机名）；
- 云服务器上**不需要**对外开放下载器端口，面板的访问令牌就是它的门禁；
  下载器自带的 `--password` 建议照开做纵深防御；
- `--no-tool-proxy`（或 `PANEL_TOOL_PROXY=0`）可整体关闭反代，侧栏退回直连。

## 部署和登录

面板默认仅允许本机访问。监听非回环地址时需要 `PANEL_TOKEN`，建议通过 HTTPS 使用。登录表单使用 POST，验证后设置 HttpOnly 和 SameSite=Lax 的 Cookie。旧版 `?token=` 链接仍兼容，请避免在日志或聊天中暴露令牌。Vite 打包的脚本、样式和图标供登录页公开加载，未登录的私有 API 返回 401。

云服务器部署步骤见 [部署文档](../deploy/cloud.md)。

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务状态（`auth_required` / `tool_proxy` 等）；`project_root` 仅供接口调用方使用，界面不显示 |
| GET/POST | `/login` · GET `/logout` | 登录页 / 退出登录（配置了令牌时启用） |
| GET | `/api/works` | 作品清单 |
| GET | `/api/works/<work>/chapters` | 逐章库存 |
| GET | `/api/works/<work>/chapter/<n>` | 中英对照行 + 本章术语 |
| GET | `/api/works/<work>/glossary` | 术语总表 + 按章 + 冲突 |
| GET | `/api/works/<work>/conflicts` | 术语冲突流水（含统计） |
| GET | `/api/works/<work>/search?q=` | 原文/译文全文检索 |
| GET | `/api/works/<work>/inventory` | 章号清单、缺原文 / 缺译文提示 |
| GET | `/api/works/<work>/text/<n>?side=` | 读取一章原文 / 译文纯文本 |
| POST | `/api/works/<work>/text/<n>` | 保存一章原文 / 译文（写前备份） |
| DELETE | `/api/works/<work>/chapter/<n>` | 删除一章（先备份到 `.backups/`） |
| POST | `/api/works/<work>/rename` | 重命名作品目录 |
| DELETE | `/api/works/<work>` | 删除整部作品（移入 `.trash/`，可恢复） |
| POST | `/api/works/<work>/translate` | 启动翻译后台任务 |
| POST | `/api/works/<work>/retranslate` | 局部重译：只重译指定段落（行号来自对齐结果）|
| POST | `/api/works/<work>/refine` | Refine：点评 + 修订 + 理由（可只选部分段落）|
| GET/POST | `/api/works/<work>/snippets` | 读取 / 保存三种场合的补充要求 |
| GET | `/api/glossary/global` | 全局术语库（所有作品共用的一层，独立视图） |
| POST/DELETE | `/api/glossary/global/term` | 新增、修改或删除全局词条 |
| GET | `/api/glossary/global/lookup?term=` | 在全局层查词条 |
| GET | `/api/works/<work>/glossary/lookup?term=` | 查询词条的权威记录 |
| POST/DELETE | `/api/works/<work>/glossary/term` | 新增 / 覆盖 / 删除一条术语 |
| GET/POST | `/api/tools` | 外部工具列表 / 修改目标地址 |
| GET | `/api/jobs` · `/api/jobs/<id>` | 最近任务 / 任务详情，包含作品名、章号和日志尾部 |
| GET | `/api/jobs/<id>/stream` | 任务日志的 **SSE 流**：`init` / `append` / `end` 三种事件，前端不再轮询 |
| POST | `/api/jobs/<id>/cancel` | 取消任务 |
| GET/POST | `/api/settings/credentials` | 读取环境配置状态 / 写入 `.env`（模型配置） |
| POST | `/api/settings/credentials/verify` | 请求模型列表以验证连通性 |
| POST | `/api/import/epub/scan` | 解析上传的 EPUB（不写作品文件） |
| POST | `/api/import/epub/commit` | 按选择写入作品目录 |
| DELETE | `/api/import/epub/<scan_id>` | 释放扫描缓存 |

编辑或删除已存在的词条时，请传入打开弹窗时的原值 `expected_value`，同时指定类别、语境、作用范围和来源章。词条被改动时服务返回 HTTP 409。

读取章节和纯文本时响应包含 `version`。在保存、删章、单章翻译、局部重译和精修请求里传回该值，服务器检测到版本不一致时返回 HTTP 409。每个后台任务也会在写入前再次校验。`rows` 是从 1 开始的对齐行号数组，精修时传空数组表示整章。

## 目录结构

```text
webpanel/
├── server.py           Python HTTP 服务、鉴权、反代和 SSE
├── run.sh              启动脚本，读取 panel.env
├── services/           作品、编辑、术语、任务、模型设置和 EPUB 服务
├── frontend/
│   ├── src/
│   │   ├── main.js     Vue 应用入口和路由
│   │   ├── App.vue     导航、主题、布局与消息
│   │   ├── views/      登录、概览、阅读、编辑、术语、导入、设置
│   │   ├── components/ 对照行、操作栏、术语弹窗和任务日志
│   │   └── *.js        API、任务、术语匹配和章节选择逻辑
│   ├── tests/          Node 单元测试
│   └── public/         图标
└── static/             Vite 生成，随仓库发布
```
