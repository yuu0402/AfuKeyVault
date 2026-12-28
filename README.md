# AfuKeyVault · 阿福钥匙库

自托管的个人 Web 钥匙库。手机和电脑用浏览器访问；服务端可以是 **Linux VPS / NAS（Docker，amd64 或 arm64）**，也可以是 **macOS（原生钥匙串）**。两个入口相互独立，不需要同时开机。不是 iOS 工程，也不需要 Telegram。

## Linux 快速开始

使用一台你信任、能运行 Docker Engine 和 Compose v2 的 Linux 主机。需要本地持久卷、文件锁和宿主机网络支持；Web 端口 8878 必须空闲。不要在公共演示服务器、多租户共享主机或未加密的远程 Docker 接口上运行。

在服务器上：

~~~sh
git clone https://github.com/yuu0402/AfuKeyVault.git
cd AfuKeyVault
docker compose up -d --build
docker compose ps -a
docker compose exec vault python -B linux_vault.py login
~~~

首次构建需要联网下载依赖。等 bootstrap 正常退出（状态 0）、vault 健康后再执行最后一条。命令只在交互终端显示一次性 8 位登录码，10 分钟内有效。不要把码发到聊天、日志或工单。之后启动只需在同一目录执行 `docker compose up -d`。

在自己的电脑上另开终端，把 `user@vps` 换成你的 SSH 登录地址：

~~~sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18878:127.0.0.1:8878 user@vps
~~~

保持隧道连接，在浏览器打开 **http://127.0.0.1:18878/** 并填码。特意使用 18878，不与本机已有的 Mac 钥匙库混淆。关闭隧道不影响服务器运行。重启后如提示缺少所有者权限，请重新生成登录码并登录。

**这是全新空库，不会读取、同步或替换 Mac 钥匙串。不要只复制 Mac 的 vault.bin。** 仓库没有你的个人数据。可先创建一条无敏感信息的笔记，执行 `docker compose restart vault` 后重新登录并核对。请先验证备份恢复，再决定是否迁移重要凭证。

### 网络、用量和可选功能

- Compose 使用 Linux host 网络，进程只能从宿主机回环地址提供 Web 服务，不映射公网端口。容器共享宿主机网络，不能当作独立网络边界。不要为 8878 或 18876 开放防火墙、路由转发、Funnel 或公网代理。
- 手机访问（可选）：先让服务器和手机加入自己的 Tailscale 网络并限制访问策略。在专用节点确认没有其他 Serve 站点冲突，再用 `sudo tailscale serve --bg http://127.0.0.1:8878`。将它显示的 HTTPS 域名写入本地未跟踪的 .env，格式 `AFU_TAIL_URL=https://machine.tailnet.ts.net`，不要带路径或末尾斜杠，重新 `docker compose up -d`。从该私有网址登录，或在所有者页面「设置」中扫码配对。应用仅核对指定 Host、Origin 与会话，网络成员资格由 Tailscale 负责。
- Linux 服务沿用用量调度和平台适配器，使用服务器的出站网络，默认不依赖 Mac 代理。可用 `AFU_EXTRA_DENY` 追加禁止访问的 IPv4 CIDR（逗号分隔）。平台仍可能限制 VPS 出口或缺少查询权限。Gemini 的 Google 监控需要额外的只读 ADC 和条目绑定：把受限凭据单独只读挂载到 vault，设置容器内 GOOGLE_APPLICATION_CREDENTIALS 路径；绑定文件位于 /state/data/usage/条目ID.json，内容为 source=google、project 和 uid 的 JSON 对象。目录 0700、文件 0600、属主 10001。默认不挂载云凭据。
- 可选模型网关：在服务器项目 .env 中设置 `AFU_GATEWAY=1`，重新 `docker compose up -d`。只监听 127.0.0.1:18876，默认处于停止转发状态，需在所有者页面单独授权。客户端另建 SSH 隧道，映射到空闲的本地端口，使用对应的 /v1 地址。Linux 使用进程内适配器，不启动 Mac 版 GPT-Load；保留工具鉴权、模型和价格检查、预算及账本。开启后会尝试刷新公开价表，过期或未验证的通道不能使用。
- 可选 MCP：在已授权终端用 `docker compose exec -T vault python -B linux_vault.py mcp` 建立 stdio；远程可用 SSH 执行该命令。仅列出条目和读取报告，不在服务器执行 AI 提供的命令。不要把 Docker 管理权限或一般 SSH 登录权限交给 AI 客户端。未提供远程公网 MCP 端口。
- Linux 不提供 macOS 原生桌面图标、钥匙串、yaoshi、Mac 来源同步、桌面通知和依赖 Apple 沙箱的离线中转指纹引擎。不要将生产配置、登录码、用量文件或密钥放入仓库。

### 持久化、恢复和更新

bootstrap 只在两个目录都为空时创建 AES-256-GCM 主密钥和空库。运行时为非 root，镜像文件系统和主密钥卷只读；密文和账本单独持久化。密文的格式头与库 ID 一同认证。主密钥为独立文件，不是硬件密钥库；能控制主机或 Docker 的人仍能访问服务器上的数据。用量记录、账本和登录码摘要不等于加密凭证，也需要保护。

1. 备份前先 `docker compose stop`。用受信任的卷备份工具分别备份项目的 state 卷（data/vault、账本和使用记录）与 keys 卷（private/master.key）。将两份备份分别加密、异地保管，不要把主密钥和库打包到一起。默认卷名是 afukeyvault_state 和 afukeyvault_keys；项目名改变会选择不同卷。
2. 恢复到新的隔离项目时先还原两个匹配的卷，保留 UID/GID 10001、私有目录 0700 和文件 0600。先运行 `docker compose run --rm --no-deps vault check` 验证，再启动。任一卷丢失或不匹配时先停机核查，切勿删除剩余卷来重试。两个卷都丢失时，空库初始化无法识别历史数据。
3. 更新前保留旧提交和两份备份；确认当前目录、项目名与卷不变后，执行 `git pull --ff-only`、`docker compose up -d --build`。需要回退时用旧版本源码和匹配的备份在隔离项目验证。**不要用带 -v 的 down 命令停止个人库**，它会删除持久卷。

### 不用 Docker 的 Linux

在独立非 root 账户使用 Python 3.12、venv 与系统时区数据库。默认数据目录 ~/.local/share/afukeyvault，密钥目录 ~/.config/afukeyvault，可用 AFU_DATA、AFU_KEYS 指定两个互不包含的绝对路径。不同终端须使用相同账户、路径和虚拟环境。

~~~sh
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements-linux.in
.venv/bin/python -B -m unittest discover -s tests -v
.venv/bin/python -B linux_vault.py bootstrap
.venv/bin/python -B linux_vault.py serve
# 另一个交互终端，在同一目录执行：
.venv/bin/python -B linux_vault.py login
~~~

## 源码导航

| 功能 | 入口 |
| --- | --- |
| 网页、搜索、分组、复制和授权 | [web/](web/)、[web.py](web.py) |
| 账户、凭据、AI 服务用量与分项额度 | [secret_items.py](secret_items.py)、[usage_meter.py](usage_meter.py)、[quota/](quota/)、[report.py](report.py) |
| 本机 API、加密存储、设备管理 | [production.py](production.py)、[vault_data.py](vault_data.py)、[vault_crypto.swift](vault_crypto.swift) |
| MCP 与可选命令行助手 | [mcp_server.py](mcp_server.py)、[tools/yaoshi/](tools/yaoshi/) |
| 模型网关、计量与客户端启动器 | [gateway_live/](gateway_live/)、[gateway_api.py](gateway_api.py)、[tools/启动.py](tools/启动.py) |

## macOS 验证，不连接个人库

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

## 凭证与用量（命令行助手为 macOS 专属）

- GitHub PAT、Cloudflare 用户和账户令牌默认不对 AI 开放。账户令牌需要账户 ID；邮箱搭配 Global API Key 的条目仅供所有者手动核对。
- 在本机确认授权后，已配对的 MCP 客户端可按条目名调用。MCP 入口为 Python 以 `-B` 运行仓库内的 `mcp_server.py`（stdio）。受信任的子命令可使用令牌的全部权限，授权前先限制仓库或区域。
- 可选的独立命令行程序源文件为 `tools/yaoshi/yaoshi.swift`，本版本安装名为 `~/.local/bin/afu-yaoshi`，对照表位于 `~/.config/afu-yaoshi/对照表.json`。配对脚本会修改新库设备清单，不能当测试运行。
- Gemini 的云端计数需要服务使用的 Python 环境提供 google-auth、requests、只读 ADC 及对应项目和 Key UID。没有数据不是零余额。Shodan 各类积分分别显示。
- 网关账本、使用记录、真实凭据、账号与设备绑定、个人主机及目录过滤清单、私有网络参数、部署配置、日志、历史备份均不在版本库。**这是代码仓库，不是个人数据备份。**

## 第三方组件

见 [第三方声明](THIRD_PARTY_NOTICES.md) 和 [离线引擎来源及校验值](relay_engine/sources.json)。请以 `-B` 运行 Python，避免在离线引擎目录写入字节码导致树校验失败。界面使用的 Simple Icons 图形来源注明于 web/app.js；品牌归各自权利人所有。可选 gpt-load 的版本和校验值见 [下载脚本](tools/gateway.sh)。
