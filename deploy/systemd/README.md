# 让 NovelKit 随 Linux 启动

[项目首页](../../README.md) · [远程访问与 HTTPS](../cloud.md) · [安装脚本](../install-services.sh)

适用于使用 systemd 的 Linux 主机。在仓库根目录执行下列命令。先按[安装说明](../../README.md#本地启动)创建虚拟环境并测试面板，确认能打开后用 `Ctrl+C` 停止前台服务。

## 安装前检查

- 安装程序优先选择项目的 `.venv/bin/python`，找不到时使用系统 `python3`。系统级服务通常以**项目目录的所有者和所属组**运行。确认该用户可读取配置并写入工作区、`config/`、`webpanel/` 和 `log/`。
- **安装程序会尝试终止占用面板端口的进程。** 确认该端口可用。若已有其他服务使用 8897，请先更换 `PANEL_PORT`。
- 脚本会停用并移除旧版的 `novel.target`、`novel-panel.service`、`tomato-downloader.service`。若曾另行定制这些单元，请先备份。
- 远程访问前在 `webpanel/panel.env` 中设置 `PANEL_TOKEN`，包括由 Nginx 转发到本机端口的情况。首次配置见[访问令牌](../cloud.md#面板访问令牌)。

## 系统级安装

```bash
sudo ./deploy/install-services.sh
sudo systemctl status novelkit-panel.service
```

脚本根据当前项目路径生成 [novelkit-panel.service](novelkit-panel.service.in)，安装 [novelkit.target](novelkit.target) 并启用该目标。目标通过 `Wants` 拉起面板。判断面板是否正常时请直接检查服务状态。

| 操作 | 命令 |
| --- | --- |
| 跟踪服务日志 | `sudo journalctl -u novelkit-panel.service -f` |
| 修改配置后重启 | `sudo systemctl restart novelkit-panel.service` |
| 临时停止 | `sudo systemctl stop novelkit-panel.service` |
| 再次启动 | `sudo systemctl start novelkit-panel.service` |
| 关闭自动启动 | `sudo systemctl disable novelkit.target` |

停止目标本身不保证已经运行的面板会停止。卸载前先停止面板。卸载脚本会删除安装的单元文件和列出的旧版单元，项目与工作区仍留在原目录。

```bash
sudo systemctl stop novelkit-panel.service
sudo ./deploy/install-services.sh --uninstall
```

## 用户级安装

没有 root 权限时，先确认 `systemctl --user status` 可以连接当前用户的 systemd 会话。若需要注销后继续运行，请让管理员为该用户配置 linger。

```bash
./deploy/install-services.sh --user
systemctl --user status novelkit-panel.service
journalctl --user -u novelkit-panel.service -f
```

用户级操作使用 `systemctl --user`。卸载时先停止用户服务，再运行 `./deploy/install-services.sh --user --uninstall`。同一端口只运行一个实例即可。

## 修改配置

从 [panel.env.example](../../webpanel/panel.env.example) 创建 `webpanel/panel.env`。服务读取该文件中的环境变量。修改后重启面板。

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `PANEL_HOST` | `127.0.0.1` | 监听地址。使用 Nginx 时保留本机地址 |
| `PANEL_PORT` | `8897` | 修改时同步更新反向代理 |
| `PANEL_TOKEN` | 空 | 面板访问令牌，非回环地址监听时必填 |
| `PANEL_TOOL_PROXY` | `1` | 设为 `0` 时侧栏直连外部工具 |

模型密钥在项目根目录 `.env` 中设置。迁移项目目录或更换虚拟环境路径后，先停止旧服务，再从新目录重新安装，以更新单元里的绝对路径。
