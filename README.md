# AfuKeyVault · 阿福钥匙库

自托管的个人 Web 钥匙库。浏览器是界面，Mac 提供本地服务、钥匙串加密和授权。首页支持手机和桌面布局，可通过 Web App 清单添加到主屏幕。**这不是 iOS 原生工程，也不包含 Telegram Mini App 或收消息自动入库的 Bot。**

| 功能 | 入口 |
| --- | --- |
| 网页、搜索、分组、复制和授权 | [web/](web/)、[web.py](web.py) |
| 账户、凭据、AI 服务用量与分项额度 | [secret_items.py](secret_items.py)、[usage_meter.py](usage_meter.py)、[quota/](quota/)、[report.py](report.py) |
| 本机 API、加密存储、设备管理 | [production.py](production.py)、[vault_data.py](vault_data.py)、[vault_crypto.swift](vault_crypto.swift) |
| MCP 与可选命令行助手 | [mcp_server.py](mcp_server.py)、[tools/yaoshi/](tools/yaoshi/) |
| 模型网关、计量与客户端启动器 | [gateway_live/](gateway_live/)、[gateway_api.py](gateway_api.py)、[tools/启动.py](tools/启动.py) |

## 先验证，不连接个人库

在 macOS 上安装 Xcode 命令行工具、Python 3.9+ 和 Node.js。以下命令在仓库根目录运行。测试使用模拟数据及临时目录，不需要平台令牌。

```sh
python3 -B -m unittest discover -s tests -v
node --check web/app.js
/usr/bin/python3 -I -B tools/yaoshi/test.py
# 可选：在已安装 Python Playwright 和 Google Chrome 的环境中
python3 -B tests/browser.py
```

不要将本仓库直接覆盖到现有部署。此版本使用独立的数据目录、钥匙串服务名、命令行程序名和配对表。测试不需要执行下方初始化。

## 在另一台 Mac 上初始化

1. 将源码放在 `~/Applications/AfuKeyVault-Web`（网页复制的网关启动命令使用这个路径）。确保 8876、8878 和可选网关 18876 没有与现有服务冲突。
2. 正式模式需要 Tailscale CLI 位于 `/usr/local/bin/tailscale`，并且本机隧道地址与手工指定的 `KEYVAULT_TAIL_HOST` 一致。不要使用公网反向代理或 Funnel。上游网络沿用 Diodos 或本机 7890 HTTP CONNECT 代理，须自行配置可信出口。
3. 如需聚合网关，在 Apple Silicon Mac 上先运行 `sh tools/gateway.sh`。它从 gpt-load 官方仓库下载 v2.0.0-rc.72 的 macOS ARM64 产物，校验固定的 SHA-256，不覆盖不同版本。第三方二进制未纳入 Git。没有该文件时网关不启动，不影响网页源码。
4. 以下命令只适用于**新安装**。bootstrap 会初始化本机钥匙串及空库；在当前终端填入并核对本机的 Tailscale IPv4。首次启动前，根据自己的网络策略设置额外的禁止访问网段，不要照搬其他机器的配置。

```sh
cd "$HOME/Applications/AfuKeyVault-Web"
umask 077
/usr/bin/python3 -B production.py bootstrap
APP="$HOME/Library/Application Support/local.afukeyvault.web"
/usr/bin/swiftc -O web_qr.swift -o "$APP/web-qr"
# 在当前终端设置 KEYVAULT_TAIL_HOST 后再启动；AFU_EXTRA_DENY 可填逗号分隔的 IPv4 CIDR。
: "${KEYVAULT_TAIL_HOST:?请先设置并核对本机 Tailscale IPv4}"
export KEYVAULT_TAIL_HOST
/usr/bin/python3 -B production.py serve
```

再开一个终端，在同一目录执行 `/usr/bin/python3 -B web_open.py` 打开本机所有者入口。不要分享打开时的一次性链接。可选的手机 HTTPS 入口见 [tls_front.py](tls_front.py)，需要在数据目录另配 web.json、Caddy 和证书验证材料。仓库不保存这些文件。

## 凭证与用量

- GitHub PAT、Cloudflare 用户和账户令牌默认不对 AI 开放。账户令牌需要账户 ID；邮箱搭配 Global API Key 的条目仅供所有者手动核对。
- 在本机确认授权后，已配对的 MCP 客户端可按条目名调用。MCP 入口为 Python 以 `-B` 运行仓库内的 `mcp_server.py`（stdio）。受信任的子命令可使用令牌的全部权限，授权前先限制仓库或区域。
- 可选的独立命令行程序源文件为 `tools/yaoshi/yaoshi.swift`，本版本安装名为 `~/.local/bin/afu-yaoshi`，对照表位于 `~/.config/afu-yaoshi/对照表.json`。配对脚本会修改新库设备清单，不能当测试运行。
- Gemini 的云端计数需要服务使用的 Python 环境提供 google-auth、requests、只读 ADC 及对应项目和 Key UID。没有数据不是零余额。Shodan 各类积分分别显示。
- 网关账本、使用记录、真实凭据、账号与设备绑定、个人主机及目录过滤清单、私有网络参数、部署配置、日志、历史备份均不在版本库。**这是代码仓库，不是个人数据备份。**

## 第三方组件

见 [第三方声明](THIRD_PARTY_NOTICES.md) 和 [离线引擎来源及校验值](relay_engine/sources.json)。请以 `-B` 运行 Python，避免在离线引擎目录写入字节码导致树校验失败。界面使用的 Simple Icons 图形来源注明于 web/app.js；品牌归各自权利人所有。可选 gpt-load 的版本和校验值见 [下载脚本](tools/gateway.sh)。
