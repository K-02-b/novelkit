# 使用 agy 和 Codex 订阅

[项目首页](../README.md) · [模型配置组](../webpanel/README.md#模型配置组) · [总结与封面](covers.md) · [部署指南](../deploy/cloud.md)

可以将 Antigravity 或 Codex 的官方命令行客户端（CLI）接入 NovelKit，用于翻译、审校、总结与封面生成。为需要的服务新建配置组，无需填写 API 地址或密钥，也无需额外安装 MCP 服务。

**先确认谁能访问面板。** 所有能使用面板的人都能调用服务器上登录的订阅账号，共用其额度。即使只保存为备用组，用户也能在封面工作台选用。远程部署请妥善保管 [`PANEL_TOKEN`](../deploy/cloud.md#面板访问令牌)，使用 HTTPS 或 SSH 隧道，仅向可信用户开放。

## 在运行面板的机器上登录

用**启动面板的同一个系统用户**安装所需的官方 CLI，并在该用户的登录环境中执行下表中的命令。项目部署脚本不会代装或登录。若面板通过 systemd 运行，可用 `systemctl show novelkit-panel.service -p User` 核对运行用户。手机或其他电脑只需访问面板。

| 服务 | 登录 | 检查 |
| --- | --- | --- |
| Antigravity CLI | `agy login` 登录个人订阅 | `agy login --status` 查看登录状态，`agy usage --json` 查额度，`agy models` 查模型 |
| Codex CLI | `codex login` 选择 ChatGPT 登录 | `codex login status` 确认使用 ChatGPT 账号。API Key 登录无法用于订阅组 |

agy 需要支持 `stream-json` 输入和输出的版本（1.5.31 或更新版本）。Codex 使用官方 CLI 的 `app-server`，当前依据 `0.172.0-alpha.2` 核对了协议。不同版本的账号、用量和生图接口可能有差异。

### 服务进程找不到客户端或登录记录

面板通常能在 `PATH` 中找到客户端。若终端能运行、面板却提示找不到，请用 `command -v agy` 或 `command -v codex` 查看路径。Windows PowerShell 可用 `(Get-Command agy.exe).Source` 或 `(Get-Command codex.exe).Source`。把对应可执行文件的**绝对路径**写入面板进程的启动环境。下面以 Linux 为例，只需按实际位置填写所需的项。

```dotenv
NOVELKIT_AGY_PATH=/home/novelkit/.local/bin/agy
NOVELKIT_CODEX_PATH=/home/novelkit/.local/bin/codex
CODEX_HOME=/home/novelkit/.codex
```

服务进程必须能访问该用户的主目录与登录会话。`CODEX_HOME` 是 Codex 的配置与数据目录，默认使用 `~/.codex`。如需指定其他目录，请用绝对路径，确保执行 `codex login` 和启动面板时使用同一个目录。

使用仓库的 `webpanel/run.sh` 或 [systemd 服务](../deploy/systemd/README.md) 时，把所需变量加到 `webpanel/panel.env` 后重启面板。系统服务可用 `sudo systemctl restart novelkit-panel.service`。直接启动 `server.py` 时，由启动它的终端或服务管理器设置变量。只在交互终端设置变量不会改变系统服务的环境。

## 新建配置组

1. 在「设置 → 模型服务」的「配置组」中选「＋ 新建配置组」，展开「连接与模型列表」并填写组名。若把现有 API 组改为订阅，保存时会移除该组原来的地址和密钥。
2. 在「接口协议 / 请求方式」选「agy 订阅（Antigravity CLI）」或「Codex 订阅（ChatGPT 登录）」。点「刷新模型列表」并选择「当前模型」。Codex 留空时默认使用 `gpt-5.4`，可用模型以当前账号返回的列表为准。agy 列表格式无法识别时，可根据 `agy models` 手动填「模型 ID」。
3. 点「保存并启用」让所有设备和命令行使用此组。首个配置组需启用。若已有启用的组，想把新组留作备用，可取消勾选「保存后立即在所有设备上启用」，点「仅保存配置组」。在「作品概览 → 作品管理 → 总结与封面」可单独选择备用组进行总结或生图。

已保存的订阅组可在「当前模型」旁点「重新拉取模型列表」，自动保存 CLI 最新返回的模型和能力信息，无需启用该组。刷新模型列表或对已启用组点「验证连接」会检查登录并读取模型列表，不会发送书稿或生成内容。验证成功仍需确认模型权限、订阅用量和费用。

## 额度和计费

长书总结和批量翻译会多次调用服务。失败、超时或取消也可能已消耗额度，请先查用量再决定是否重试。两种订阅都不会自动切换到 API Key 计费。

**Codex 可能消耗额外 Credits。** 请先在 ChatGPT 账号中核对套餐、可用 Credits 和额外用量设置。每次生成前，NovelKit 会检查 CLI 返回的用量限制。如果明确报告常规用量不可用、已达到额度或支出上限，就会停止。若 CLI 不支持查询或未提供完整数据，任务仍可能继续。NovelKit 不主动申请用 Credits 重置额度，实际扣费取决于账号设置和服务规则，无法保证零额外费用。

**agy 按模型检查订阅额度。** 获取模型列表只需登录。验证连接和每次生成前会检查 `agy usage --json`。Gemini 使用 `gemini-5h` 和 `gemini-weekly`，Claude 与 GPT 共用 `3p-5h` 和 `3p-weekly`。仅当 CLI 明确停用五小时限制时，才只检查周额度。模型分组不明、额度缺失、无法识别或已耗尽都会停止。旧版只报告 Gemini 额度时，仅能核实 Gemini 模型。NovelKit 在调用 agy 时禁用额外积分。若提示检测到其他计费配置，请检查 `~/.gemini/antigravity-cli/settings.json` 的 `modelProvider` 和 `gcp` 设置，用官方 CLI 切回个人订阅。

## 权限、数据和封面限制

任务所需的书稿、提示词或图片会交给相应订阅服务。CLI 通过提示词约束文本长度和 JSON 格式，模型仍可能返回不符合要求的内容。

- **Codex** 每次使用临时会话和只读沙箱，关闭命令执行、网页搜索和 MCP 工具。若 CLI 返回的服务、模型或权限与请求不符，任务会停止。此时请检查 `CODEX_HOME` 下是否配置了自定义服务、强制 API 登录或自定义模型列表。生图使用内置 `image_generation` 工具，最多 6 张参考图，另可加 1 张修改底图。CLI 可能在 `CODEX_HOME/generated_images/` 保留图片。
- **agy** 生图使用内置 `generate_image` 工具，最多输入 3 张图，包含修改底图。官方 CLI 可能在 `~/.gemini/antigravity-cli/` 保留会话和图片。生成期间请保留这些记录，面板无法核对本次生图记录或参考图顺序时会放弃导入。

两种订阅都需要选择有权调用相应生图工具的主模型。[查看封面操作说明](covers.md#如何选择生图方式)。请保护客户端数据目录及其备份，避免在工单中公开登录信息、用量输出或历史记录。删除面板配置组不会退出 CLI 账号，也不会清理历史记录。

agy 订阅额度检查和参考图核对的设计参考了 [google-media-mcp](https://github.com/K-02-b/google-media-mcp)。命令行交互采用 [Antigravity 的非交互模式](https://antigravity.google/docs/cli/headless/)。
