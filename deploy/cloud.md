# 部署 NovelKit 面板

[项目首页](../README.md) · [访问令牌](#面板访问令牌) · [systemd](systemd/README.md) · [HTTPS](#nginx-与-https) · [常见问题](#常见问题)

只在服务器上运行脚本时无需部署面板。需要远程使用浏览器时，选择一种访问方式。

| 场景 | 配置 |
| --- | --- |
| 个人使用，已有 SSH | 面板监听 `127.0.0.1:8897`，在自己的电脑上建立 SSH 隧道 |
| 有域名，希望在多台设备使用 | 面板监听 `127.0.0.1:8897`，用 Nginx 提供 HTTPS，并配置面板访问令牌 |
| 在受控内网直接访问 | 用 `PANEL_HOST` 指定监听地址，设置令牌并限制来源。面板本身提供 HTTP，传输加密需另行配置 |

**对外开放前设置令牌。** Nginx 转发的请求可能来自回环地址。即使面板只监听本机，在对外代理时也需要显式设置 `PANEL_TOKEN`。持有令牌的人可以读写书稿、修改模型配置和发起付费请求。

## 安装

以下命令适用于提供 Python 3.10+ 的 Ubuntu 或 Debian。请使用普通用户克隆项目，仅在安装系统组件和系统服务时使用 `sudo`。

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip
git clone https://github.com/K-02-b/novelkit.git
cd novelkit
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/translate.py --dir docs/examples/云海来信 --chapter 2 --dry-run
```

仓库自带前端构建产物。模型配置可以登录后在「设置」页填写，也可以参考 [.env.example](../.env.example) 在根目录创建 `.env`。要把书稿存到数据盘，设置 `NOVELKIT_WORKSPACE=/data/novels`，并确保运行面板的用户能读写该目录。重启服务后，检查作品列表是否正确。

## 面板访问令牌

首次配置时从项目根目录执行下列命令。已有 `webpanel/panel.env` 时直接编辑该文件，保留现有端口、监听地址和其他设置。

```bash
# 仅在文件不存在时复制模板
test -e webpanel/panel.env || cp webpanel/panel.env.example webpanel/panel.env
chmod 600 webpanel/panel.env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

将输出妥善保管，编辑 `webpanel/panel.env` 并将模板中的 `#PANEL_TOKEN=` 一行替换为 `PANEL_TOKEN=生成的随机串`。确认这一行开头没有 `#`。模型密钥 `API_KEY` 单独存放在项目根目录的 `.env`。

## 启动与访问

前台试运行可执行 `./webpanel/run.sh`。测试结束按 `Ctrl+C`。常驻服务请先确认选定端口空闲，安装脚本会尝试终止占用该端口的进程，并移除旧版本单元。详细步骤见 [systemd 指南](systemd/README.md)。

```bash
sudo ./deploy/install-services.sh
sudo systemctl status novelkit-panel.service
```

无 systemd 时，可分别执行 `./deploy/services.sh start`、`./deploy/services.sh status` 和 `./deploy/services.sh stop`。不要同时用两套脚本管理同一实例。

**使用 SSH 隧道**时，在自己的电脑上运行以下命令，将 `user@server` 换成实际的 SSH 地址，并保持连接打开。

```bash
ssh -N -L 8897:127.0.0.1:8897 user@server
```

浏览器打开 `http://127.0.0.1:8897/`。如果本机 8897 已被占用，可把命令中第一个 8897 改为其他空闲端口，再用对应端口访问。

## Nginx 与 HTTPS

下面以 Ubuntu 或 Debian 的 Nginx 目录布局为例。把 `panel.example.com` 对应的域名换成自己的域名，先确认域名已经解析到服务器，且面板已开启令牌。若改过面板端口，请同步修改 [Nginx 示例](nginx.conf.example) 中的 `proxy_pass`。

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
sudo cp deploy/nginx.conf.example /etc/nginx/sites-available/novelkit
sudoedit /etc/nginx/sites-available/novelkit
sudo ln -s /etc/nginx/sites-available/novelkit /etc/nginx/sites-enabled/novelkit
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d panel.example.com
```

防火墙和云安全组保留必要的 SSH 管理入口，按需开放 80 和 443。使用本机反代时无需对外开放 8897 或第三方工具端口。

浏览器打开配置好的 HTTPS 地址，在登录页填写面板令牌。面板通过 `HttpOnly` 和 `SameSite=Lax` 的 Cookie 保持登录。反向代理传入 `X-Forwarded-Proto: https` 时还会设置 `Secure`。从侧栏选择「退出登录」可清除本机 Cookie。

旧版带 `?token=` 的地址仍然兼容。令牌在更换前可以重复使用，带令牌的 URL 可能出现在访问日志和浏览记录中。日常使用请直接打开首页并在表单中登录。

## 在手机和电脑上管理配置组

两台设备用浏览器打开同一个 HTTPS 地址，各自登录后进入「设置 → 模型 API」。也可以直接收藏 `https://panel.example.com/#/settings`，把域名换成自己的。面板令牌用于登录，模型供应商的密钥只填在配置组的「API Key」里。

1. 在电脑上填写默认组，或者在「配置组」中选「＋ 新建配置组」。填好服务地址、密钥、当前模型和备用模型列表后保存。首次配置时自动启用，后续添加或编辑备用组时点「仅保存配置组」即可。
2. 在手机上打开设置，确认能看到相同的配置组和模型。已保存的密钥不会回显。点「启用此配置组」并确认后，所有设备和命令行的默认组都会切换。单独指定配置组的任务沿用各自的选择。
3. 切回电脑上的设置页会自动检查更新。页面保持可见时每 15 秒也会检查一次。已有未保存的修改时，页面会保留草稿并提示冲突。先记下要保留的内容，再点「重新加载」。这些检查只访问自己的面板，不调用模型服务。

**部署要求**

- 使用一个面板进程管理这套配置。运行账号需能在项目根目录创建和替换文件。请让该目录持久可写，避免把单个 `.env` 文件挂载成无法替换的文件。设置 `NOVELKIT_WORKSPACE` 只改变书稿位置。
- 不要在 `webpanel/panel.env`、systemd 或启动环境中重复指定 `API_BASE_URL`、`API_KEY` 或 `API_MODEL`。环境变量在重启时优先于文件，可能导致服务地址和密钥不匹配。
- 服务端的 `.env` 和 `.env.bak` 含明文密钥。限制文件权限并保护备份。所有持面板令牌的人共享配置和书稿，令牌仅交给可信人员。
- 必须显式设置 `PANEL_TOKEN`。面板在未设置令牌时会拒绝带常见反代请求头的访问。自定义代理仍需正确设置令牌、HTTPS 和转发头。

## 可选的作品导出工具

面板**不提供**任何内容获取功能，侧栏的「作品导出工具」只是**同源反向代理**
（`/tools/tomato/` → `webpanel/tools.json` 里配置的地址，默认 `http://localhost:18423/`），
转发到你**自行安装**的第三方程序，用来把自己作品的原文导出成本地文本。

> ⚠️ **合规红线**：只允许处理你**自己创作**、或**已获授权 / 属于公有领域**的作品。
> 下载、翻译、传播他人作品可能侵犯著作权，后果由使用者自负；本项目不分发、
> 不托管任何第三方内容，也不对使用者的行为负责。

[Tomato-Novel-Downloader](https://github.com/zhongbai2333/Tomato-Novel-Downloader) 由 [@zhongbai2333](https://github.com/zhongbai2333) 维护。以下为 Linux x86_64 安装示例。版本和运行参数请以上游发布说明为准。

```bash
mkdir -p ~/.local/share/tomato && cd ~/.local/share/tomato

# Linux x86_64；其它平台换成 Releases 里对应的文件名（版本号也可换最新）
wget -O TomatoNovelDownloader \
  https://github.com/zhongbai2333/Tomato-Novel-Downloader/releases/download/v2.4.15/TomatoNovelDownloader-Linux_amd64-v2.4.15
chmod +x TomatoNovelDownloader

# 后台常驻：只监听本机，交给面板反代；**不要**把它绑到 0.0.0.0
TOMATO_WEB_ADDR=127.0.0.1:18423 TOMATO_WEB_PASSWORD='换成你的密码' \
  setsid nohup ./TomatoNovelDownloader --server --data-dir "$PWD" \
  > "$PWD/webui.log" 2>&1 &

# 之后在面板侧栏点「作品导出工具」即可，实际访问 /tools/tomato/
```

如需使用 Docker，请按上游发行说明选择镜像，将宿主机端口绑定到回环地址。面板代理的适用范围和限制见[外部工具](../webpanel/README.md#外部工具)。仅接入可信程序，并为上游服务设置独立的访问密码。

## 日常维护

- 修改 `webpanel/panel.env` 后，运行 `sudo systemctl restart novelkit-panel.service`。排查故障时使用 `sudo journalctl -u novelkit-panel.service -f`。
- 备份实际工作区、`config/` 和 `webpanel/prompt_snippets.json`。另行妥善保管 `.env`、`.env.bak`、`webpanel/panel.env` 和 `webpanel/tools.json`。
- 任务日志、调试记录和评审文件可能包含原文与译文。共享前先脱敏。升级前请等待当前任务结束。

## 常见问题

| 现象 | 检查项 |
| --- | --- |
| 服务拒绝监听非本机地址 | 检查 `PANEL_TOKEN` 是否为空或仍被注释，再重启面板 |
| 服务已启动但浏览器提示 401 | 打开首页重新登录，检查代理是否保留 Host、Cookie 和正确的 HTTPS 协议信息 |
| 翻译中看不到日志增量 | 确认反向代理允许 SSE 流式传输，并保留服务端的 `X-Accel-Buffering: no` |
| 上传 EPUB 提示 413 | 浏览器限制原文件为 71 MiB。Base64 编码会增加体积，服务端请求体上限为 96 MiB，Nginx 示例为 100m。更大的书请用[命令行拆分](../docs/cli.md#拆分-epub) |
| 「验证连接」失败 | 核实服务地址、密钥及供应商是否实现列出模型的接口。验证通过后仍需用实际模型测试生成 |
| 第三方工具白屏 | 检查上游进程和「设置 → 外部工具」里的地址。该内置代理不支持 WebSocket |
