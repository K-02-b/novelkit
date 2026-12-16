# 使用 agy 订阅

[项目首页](../README.md) · [模型配置组](../webpanel/README.md#模型配置组) · [总结与封面](covers.md) · [部署指南](../deploy/cloud.md)

已有 Antigravity 个人订阅时，可以把官方命令行客户端 `agy` 加为 NovelKit 的一个配置组，用于翻译、审校、总结与封面生成。无需填写 API 地址或密钥，也无需额外安装 MCP 服务。

**先确认谁能访问面板。** 所有能使用面板的人都能调用服务器上登录的订阅账号，共用其额度。即使只保存为备用组，用户也能在封面工作台选用。远程部署请妥善保管 [`PANEL_TOKEN`](../deploy/cloud.md#面板访问令牌)，使用 HTTPS 或 SSH 隧道，仅向可信用户开放。

## 在运行面板的机器上登录

用**启动面板的同一个系统用户**安装支持 `stream-json` 输入和输出的官方 Antigravity CLI（1.5.31 或更新版本）。项目部署脚本不会代装或登录。若面板通过 systemd 运行，可用 `systemctl show novelkit-panel.service -p User` 核对运行用户。请在该用户的登录环境中执行以下命令。

```sh
agy login
agy login --status
agy usage --json
agy models
```

确认账号、额度和可用模型。手机或另一台电脑只需访问面板，不用登录这些设备上的 CLI。服务进程必须能访问该用户的主目录与登录会话。

面板通常能在 `PATH` 中找到 `agy`。若终端能运行、面板却提示找不到，请用 `command -v agy` 查看路径。Windows PowerShell 可用 `(Get-Command agy.exe).Source`。将可执行文件的**绝对路径**写入面板进程的启动环境。下面以 Linux 为例。

```dotenv
NOVELKIT_AGY_PATH=/home/novelkit/.local/bin/agy
```

使用仓库的 `webpanel/run.sh` 或 [systemd 服务](../deploy/systemd/README.md) 时，把这一行加到 `webpanel/panel.env`，将路径换成实际位置并重启面板。系统服务可用 `sudo systemctl restart novelkit-panel.service`。直接启动 `server.py` 时，由启动它的终端或服务管理器设置该变量。仅在交互终端设置变量不会改变已运行的系统服务。

## 新建配置组

1. 在「设置 → 模型服务」的「配置组」中选「＋ 新建配置组」，展开「连接与模型列表」并填写组名。若把现有 API 组改为订阅，保存时会移除该组原来的地址和密钥。
2. 在「接口协议 / 请求方式」选「agy 订阅（Antigravity CLI）」，点「刷新模型列表」并选择「当前模型」。列表格式无法识别时，可根据 `agy models` 手动填「模型 ID」。
3. 点「保存并启用」让所有设备和命令行使用此组。只想用它来做封面时，取消勾选「保存后立即在所有设备上启用」，点「仅保存配置组」，再到「作品概览 → 作品管理 → 总结与封面」选择总结组或生图组。

刷新模型列表和对已启用组点「验证连接」会检查登录、额度和模型列表，不会发送书稿或生成内容。保存配置后仍须确认账号有权调用所选模型。

## 额度、数据和常见问题

- **无法核实额度。** 调用前会检查 `agy usage --json` 中五小时（`gemini-5h`）与每周（`gemini-weekly`）的剩余额度。任一项缺失、无法识别或已耗尽都会停止。请检查 CLI 版本、登录和额度刷新时间。NovelKit 禁用额外积分，不会自动切换到付费 API。
- **检测到其他计费配置。** 请检查 `~/.gemini/antigravity-cli/settings.json`。其中 `modelProvider` 或 `gcp` 存在其他计费设置时，请先用官方 CLI 切回个人订阅。
- **生成失败或超时。** 长书总结和批量翻译会多次调用服务。CLI 通过提示词约束输出长度与 JSON 格式，模型仍可能返回不符合要求的内容。失败或取消也可能已消耗额度，请先查用量，再决定是否重试。
- **无法采用生成的图片。** 所选主模型须能调用内置的 `generate_image` 工具，具体绘图模型由服务决定。每次最多输入 3 张图，包含修改底图。生成期间请保留 CLI 会话记录，面板无法核对本次生图记录或参考图顺序时会放弃导入。[查看封面操作说明](covers.md#如何选择生图方式)。

调用时会把任务所需的书稿、提示词或图片交给订阅服务。官方 CLI 可能在用户主目录的 `.gemini/antigravity-cli/` 保留会话和图片。请保护该目录及其备份，避免在工单中公开登录信息、用量输出或历史记录。删除面板配置组不会退出 CLI 账号，也不会清理它的历史记录。

订阅额度检查和参考图核对的设计参考了 [google-media-mcp](https://github.com/K-02-b/google-media-mcp)。命令行交互采用 [Antigravity 的非交互模式](https://antigravity.google/docs/cli/headless/)。
