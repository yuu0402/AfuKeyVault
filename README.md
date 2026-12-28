# AfuKeyVault · 阿福钥匙库

自托管的个人 Web 钥匙库。手机和电脑用浏览器访问；服务端可以是 **Linux VPS / NAS（Docker，amd64 或 arm64）**，也可以是 **macOS（原生钥匙串）**。两个入口相互独立，不需要同时开机。不是 iOS 工程，也不需要 Telegram。

## 私人凭据与 MCP 盘点

在网页“添加”里选专用模板。不要将原文填在名称、备注、标签、面板地址或 AI 对话中。

- **SSH 私钥**：可记登录用户名、主机、端口、指纹，以及哪吒面板别名和节点 ID。别名只用于检索，不建立连接。
- **哪吒面板**：保管 HTTPS 面板根地址和 API Token。只保存，不读取节点状态。
- **夸克网盘 Cookie、115 网盘 Cookie**：可分别记录关联账号和手填到期日。不采集浏览器数据，不重放、不续期、不代登录。
- 这四种模板的原文只能由所有者取用。旧 SSH 条目也不再允许通用 AI 或 CLI 取用。新增三种模板在旧版本中显示为账号密码；回滚后不要重新授权。
- 已配对的 MCP 客户端可调用只读工具 `credential_inventory`，参数 `{"days": 30}`（1–365 天）。只返回各类型的总数、过期、即将到期、期限外和日期未知数量。统计依据是已记录日期，不代表在线验证。更新后重连 MCP 客户端以刷新工具列表。

只想用几个 DeepSeek 账号时，关闭网关的“官方能用的自动放进来”，逐一核对已选钥匙，拿掉不想使用的，客户端填写列表中的明确模型 ID 而非 auto。按可用钱包余额加权，不承诺逐次平分。无法区分账号且余额相同的钥匙可能合并计账。这是网关共享的选择，不是每个模型各自独立的白名单。

## 加密快照与恢复演练（只限主机所有者）

在应用源码目录以服务用户运行，不通过 HTTP、MCP 或 Bot 导出。先准备一个仅本人可读写的独立目录，路径须为绝对路径且无符号链接。macOS 示例：

~~~sh
umask 077
dir=$(mktemp -d "$HOME/afu-drill.XXXXXXXX") || exit 1
snap="$dir/copy.afu"
sha=$(python3 -B vault_recovery.py snapshot "$snap") || exit 1
printf 'SHA-256: %s\n' "$sha"
python3 -B vault_recovery.py verify "$snap" "$sha" &&
python3 -B vault_recovery.py restore "$snap" "$sha" "$dir/recovered"
~~~

Linux Docker：在 Compose 目录运行，快照位于 state 卷；使用独立新目录，不会覆盖现有库。

~~~sh
afu() { docker compose exec -T vault python -B vault_recovery.py "$@"; }
dir=$(docker compose exec -T vault python -B -c 'import tempfile;print(tempfile.mkdtemp(dir="/state/data"))') || exit 1
sha=$(afu snapshot "$dir/copy.afu") || exit 1
printf '快照：%s/copy.afu  SHA-256：%s\n' "$dir" "$sha"
afu verify "$dir/copy.afu" "$sha" &&
afu restore "$dir/copy.afu" "$sha" "$dir/recovered"
~~~

- 快照与读取时的 vault.bin 逐字节相同，含历史设备授权，需私密保管，不能直接拿它替换运行库。单独保存可信 SHA-256。verify 同时核对摘要、密文认证和数据结构。
- restore 只生成隔离的重加密库，去除设备、工具和网关授权，关闭自动纳入、停用 AI 取用并暂停条目。需要重新配对和审查权限。失败时不得使用残留目录，换新目录重试。不会启动或切换服务。
- 不是跨平台迁移。必须保留原 Mac 钥匙串和加密助手，或独立保存 Linux 原主密钥。快照不含密钥文件、账本、使用记录或部署配置。请将快照移到独立受保护的存储，仍需按下文分别备份完整数据卷和密钥卷。
- 只读 MCP 工具 credential_inventory 同时给出模型钥匙近 24 小时的正余量、零读数、旧或待确认、未知数量，不按账户加总，不发送厂商请求。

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

## 用量覆盖与边界

### 设置 → 数据 → 用量覆盖

按当前库的实际条目分组，点开看来源和时间。绑定错误、暂停、读取到零、尚未授权、快照、仅验证身份和不适用分别处理。条目名、服务名和支持表不代表已成功查到数字。只有所有者会收到新增读数。公开目录不计为个人条目。新增服务商时，必须在 `usage_sources.py` 明确其读取方式，否则 `tests/test_sources.py` 的清单检查会失败。

| 方式 | 已接入 | 读数含义 |
|---|---|---|
| 官方适配器 | DeepSeek、Kimi、智谱、MiniMax、OpenRouter | 根据密钥类型和地址读取余额、订阅或限额 |
| 账号或监控 | Claude、Codex、Gemini | 登录窗口或 Google Monitoring 请求数，不是 API 账单 |
| 方舟 | Coding / Agent Plan、模型包、火山账户 | 下文的 Ark CLI 和独立的 ve-wallet 可并用 |
| 云 CLI | 百炼、腾讯云、百度云、AWS | 下表列出的统计，不保证能查个人推理 Key 的余额 |
| 最近接口限速 | OpenAI、Claude API、Groq、GitHub、GitLab、Hugging Face、Cloudflare Token | 仅使用原有调用返回的已知数值字段；无响应头即无该项，不额外发请求 |
| 回执 / 快照 | 星火、NVIDIA、Mistral、Perplexity、xAI、硅基流动、阶跃、InternAI 等 | 一次调用的 Token 数或自备时间点读数，非实时钱包 |
| 其他 | 兼容中转、平台条目、机器人、会员、非计量资产 | 保持原有查询边界；没有可信接口时只核对身份、手填或标记不适用 |

### 云统计独立绑定

所有者在条目详情可以复制模板。服务端用量目录（见下文）中新建 `条目ID.模式.json`，目录 0700，文件 0600，归服务用户；每个模式一个文件，与原有 `条目ID.json` 并行。不要放入密钥、URL、原始身份信息或命令。服务账号须可执行对应官方 CLI，使用与条目对应的显式、最小权限只读配置，先自行确认账号、地域、币种和订阅类型。服务并不验证该身份是否持有条目里的 Key，配置不得跨账户复用。约五分钟一轮，单次 12 秒超时，超出本轮预算的读数标为未查到。取消绑定请移除对应文件，并停用外部同步任务。换账号前先移除旧绑定并等待读数消失。

| 模式 | 只读操作 | 范围 / 必填项 |
|---|---|---|
| ali-team | aliyun modelstudio GetSubscriptionStats | 北京团队 Token Plan，分席位 Credits、刷新与订阅截止；不适用于个人 Coding Plan |
| ali-wallet | aliyun bssopenapi QueryAccountBalance | 阿里云账户可用、现金与响应币种 |
| tc-plan / tc-hy | tccli tokenhub DescribeTokenPlanPersonalPackage | 个人通用版 / 混元版，填 region；总额减已用不是本周期余量 |
| tc-wallet | tccli billing DescribeAccountBalance | 腾讯云国内版可用余额，RealBalance 从分转元 |
| ve-wallet | ve billing QueryBalanceAcct | 火山引擎国内账户，可用、现金、欠费分列 |
| bce-month | bce finance QueryMonthlyProductBill | 百度智能云国内站，北京时间本月全产品应付和现金支付，非千帆专属套餐 |
| aws-limit | aws service-quotas get-service-quota | 指定 Bedrock 的 region 和 quota 代码，返回应用上限而非剩余量 |

示例（JSON 每行一个单独文件）：

~~~jsonl
{"source":"cloud-cli","mode":"ali-team","profile":"PROFILE"}
{"source":"cloud-cli","mode":"tc-plan","profile":"PROFILE","region":"ap-guangzhou"}
{"source":"cloud-cli","mode":"aws-limit","profile":"PROFILE","region":"us-east-1","quota":"L-XXXXXXXX"}
{"source":"quota-snapshot","mode":"package","vendor":"spark","data":{"unit":"Tokens","remaining":200,"total":300}}
{"source":"quota-snapshot","mode":"bce-cash","vendor":"qianfan","data":{"cashBalance":0}}
~~~

最后两种只读取本机快照。将示例值换成实际读数，不能把示例直接当作余额。可提供带时区的顶层 at，否则按文件修改时间显示。package 可用于已识别模型或兼容地址，支持 remaining、total、used、reset 和 expiry。星火应按应用与模型分别核对；百度云现金快照来自财务中心，月账单不会自动转换为现金。

Docker 不内置这些 CLI。可在宿主机安装对应工具，用定时任务从项目目录执行（替换 PROFILE 和 ITEM_ID，按表添加 --region 或 --quota）。容器只接收裁剪后的数字与时间，不挂载 CLI 登录目录；不覆盖原生绑定或更晚快照：

~~~sh
python3 -B usage_sources.py --mode ali-team --profile PROFILE | docker compose exec -T vault python -B usage_sources.py --receive ITEM_ID
~~~

CLI 需支持表中的 API 版本。接口无权限、CLI 不支持或返回错误时，不推断为余额为零。参考：[百炼团队](https://help.aliyun.com/zh/model-studio/get-subscription-stats)、[腾讯个人](https://cloud.tencent.com/document/api/1823/140967)、[火山账户](https://docs.volcengine.com/docs/billing-center/query-balance-acct-query-user-account-balance-information)、[百度现金](https://cloud.baidu.com/doc/Finance/s/Skhtyytwu)、[AWS](https://docs.aws.amazon.com/cli/latest/reference/service-quotas/get-service-quota.html)。

### Google AI：账户窗口与项目配额

在所有者的首页或「用量覆盖」查看。约每 5 分钟随用量任务更新，页面显示采集时间；这些指标不加入现金余额或单把密钥额度。

- **Antigravity（反重力）**：仅所有者可在「设置 → 数据 → 用量覆盖」开启自动查询，选择保留到服务重启。读取当前服务用户已登录的 `~/.local/bin/agy usage --json`（需支持 usage 子命令）。不执行模型提示，不读取登录文件。区分模型组、5 小时和每周窗口，按实际返回展示；缺失不是零，重置时间不是到期日。不推断套餐、加购积分或其他帐号。默认不运行，服务端 `AFU_AGY_USAGE=1` 可改为启动后自动查，`AFU_AGY_USAGE=0` 禁用这一功能。此为独立的主机级开关，暂停单条目不会停止它。查询失败与文件快照分别标注。
- **VPS / Docker**：不自动调用宿主 CLI。可在私有用量目录放 `antigravity.json`，只保留官方返回里的 status、command.name 及 command.data.groups（组名和 buckets 内 window、remaining_fraction、reset_time）。文件时间作为快照时间；请保留原采集时间、不上传完整会话。无自动跨机器传输。
- **Gemini API / AI Studio、Vertex AI**：每个项目只配一次。服务需 google-auth、requests 和已授权的只读 ADC（监控读取权限），在用量目录创建 `google-projects.json`（目录 0700，文件 0600，归服务用户，Docker 目录 `/state/data/usage`）。例如：

```json
{"projects":[{"project":"your-project-id","services":["studio","vertex"]}]}
```

可只选一种服务，至多 8 个不同的项目/服务组合。按服务显示 Cloud Monitoring 可见的过去 24 小时请求数（含失败请求）、固定上限及各方法最近可见的 60 秒速率样本。上限按日采样，速率有延迟；两者维度可能不同，不相减。动态共享容量、未发布的指标和权限不足均不能换算为剩余余额。单 Key 请求统计仍用原来的条目 ID.json 与 Key UID，不要填密钥。项目独立于条目，暂停单条不停止项目统计；移除相应项目绑定后下轮停用。

参考：[Antigravity 用量](https://antigravity.google/docs/plans/) · [Gemini 项目限额](https://ai.google.dev/gemini-api/docs/rate-limits) · [Cloud Monitoring 指标](https://docs.cloud.google.com/monitoring/api/metrics_gcp_p_z) · [Vertex AI 共享容量](https://docs.cloud.google.com/gemini/platform/models/consumption-options/paygo/standard)


### 火山方舟 / 豆包

1. 在方舟控制台核对所选身份的套餐开通管理页。或按 [官方 Ark CLI](https://github.com/volcengine/ark-cli) 文档安装并登录独立、最小只读权限的配置。这里的 PROFILE 是配置名称，不是密钥。先本地确认身份与条目归属相同；软件不会拿库中的推理 Key 去试不同账号。
2. 查询所有已购套餐用 `arkcli --profile PROFILE usage plan`，查档位和订阅状态用 `arkcli --profile PROFILE plans get`。详情页可本地预览以下命令的 JSON（不上传、不保存）。原始 JSON 可能含身份字段，请勿发给他人。
3. 普通 /api/v3 绑定模型；/api/coding 或 /api/coding/v3 绑定 Coding Plan；/api/plan 或 /api/plan/v3 绑定 Agent Plan。套餐地址不做常规模型探测。也可绑定到火山引擎云密钥对条目。一个条目只绑定一个来源。

~~~sh
arkcli --profile PROFILE --format json usage plan --product coding-plan
arkcli --profile PROFILE --format json usage plan --product agent-plan
arkcli --profile PROFILE --format json usage balance --type free-quota --model doubao-seed-1-6
~~~

**原生自动同步**：在服务进程能访问 arkcli 及其指定配置的前提下，使用详情页的「复制模板」，替换 PROFILE 或示例基础模型名。保存到用量目录下的条目 ID.json（32 位小写十六进制；见详情页），目录 0700，文件 0600，均归服务用户。公开版 macOS 默认目录 `~/Library/Application Support/local.afukeyvault.web/usage`（可由 AFU_USAGE_DIR 指定），Linux 原生在数据目录下的 usage。以下三行任选一行，团队版产品名加 -team。

~~~jsonl
{"source":"ark","profile":"PROFILE","product":"coding-plan"}
{"source":"ark","profile":"PROFILE","product":"agent-plan"}
{"source":"ark","profile":"PROFILE","model":"doubao-seed-1-6"}
~~~

未绑定不查询。启用轮询时约每 5 分钟读取一次，停止自动查询或移除绑定可停止后续原生查询。只传回白名单字段，不传配置名、账号、席位或原始错误。只显示实际返回的字段；百分比是已用比例，重置不是到期。超过 15 分钟标为旧快照。费用另看费用中心，用量统计看 usage stats，结算看 billing list。

**Docker**：镜像不含 arkcli。推荐在宿主机配置 CLI，从仓库目录执行下列管道，按需放入宿主机定时任务（例如每 5 分钟）。替换 PROFILE 与 ITEM_ID；也可将 --product coding-plan 换为 --product agent-plan 或 --model 基础模型名。无需把主目录或身份凭据挂载进容器。

~~~sh
python3 -B ark_usage.py --profile PROFILE --product coding-plan | docker compose exec -T vault python -B ark_usage.py --receive ITEM_ID
~~~

接收端仅接受裁剪后的快照，写到容器内 /state/data/usage。不会覆盖其他来源、切换产品或接受更旧快照。失败时上次快照保留原查询时间。暂停库内读取不会关掉宿主机定时任务，停用时同步移除定时任务。测试使用模拟数据，不接触真实订阅。参考：[套餐](https://github.com/volcengine/ark-cli/blob/main/skills/arkcli-usage/references/arkcli-usage-plan.md) · [模型资源包](https://github.com/volcengine/ark-cli/blob/main/skills/arkcli-usage/references/arkcli-usage-balance.md)。

## 第三方组件

见 [第三方声明](THIRD_PARTY_NOTICES.md) 和 [离线引擎来源及校验值](relay_engine/sources.json)。请以 `-B` 运行 Python，避免在离线引擎目录写入字节码导致树校验失败。界面使用的 Simple Icons 图形来源注明于 web/app.js；品牌归各自权利人所有。可选 gpt-load 的版本和校验值见 [下载脚本](tools/gateway.sh)。

## 网关自检与 Telegram Bot（可选）

进入「聚合网关 → 接入自检」，无需打开网关即可查看本地条件。复查只读现有状态，不会发对话、发钥匙、改额度或开启转发。渠道有记录不代表成功，模型入口包含别名；自动路由有候选也不保证上游今天能用。建议用客户端的模型列表功能核对 GET /v1/models，再自行选择是否发送一条可能收费的短对话。不要把上游密钥当作工具钥匙。

Bot 仅从内网主动访问 Telegram，**不需要公网入站端口**。请用独立的 Bot，不与其他轮询器或 Webhook 共用。仅接受预先指定的用户本人私聊。不要发凭据给机器人；它不导入、不转发消息、不提供网关控制。Telegram 会收到回复中的状态和汇总金额；不接受该条件就保持关闭。

1. 通过 Telegram 官方 @BotFather 创建专用 Bot，确认自己的数字用户 ID（不是用户名或 Bot ID）。不需要将 Token 交给任何人。
2. 在服务私有目录创建单独的 `telegram.json`，内容格式 `{"token":"<BOT_TOKEN>","user_id":123456789}`，替换两个占位值。父目录须为服务用户私有（0700），文件同一用户持有，0400 或 0600，不能是链接。不要在源码、命令参数、历史或日志中放 Token。
   - macOS 公开版：`~/Library/Application Support/local.afukeyvault.web/telegram.json`；已有自定义安装用其实际 APP 目录。
   - Linux：`$AFU_KEYS/telegram.json`，默认 Compose 是 keys 卷中的 `/keys/private/telegram.json`（UID 10001）。首次初始化后再放入，运行容器的 keys 卷保持只读。
   - 可选项 `"quota_report":true` 允许指定用户在私聊中发 `/report`。仅在收到该命令时读取本地库，返回已有额度读数的分组数量，不含原文、名称、地址、余额明细。默认关闭，不是主动查余额，也不启用早报。
3. 重启服务。私聊发送 `/start`、`/health`、`/status`、`/today`、`/yesterday` 或 `/week`。在自检区检查连接；“轮询正常”只表示收取更新正常，需要收到私聊回复才算收发均成功。停用时移走配置并重启。
4. 长轮询每次最多等待 20 秒，忽略旧消息、转发、群聊和非指令。首次采样建立基线；运行期间网关开关或授权状态、USD/CNY 各自预算占用档位（80%、100%，含估算与预占）变化时提醒，60 秒内合并变化。金额取自本地网关账本，非云厂商账单。服务或网络离线期间无法保证告警送达。

在「聚合网关 → 接入自检 → 对话渠道健康」或私聊 `/health` 查看常规、备用、冷却、忙碌、待验证和不可用的渠道数。每个 Chat 型号与授权项组合只统计一次，不把别名和原生协议重复算入。关闭网关或状态过期时不显示旧数字。统计只读本地记录，不主动发送测试请求，不保证当前预算、网络和上游可用。

- 已验证渠道最后一次失败或输出截断后，在 120 秒内优先选健康渠道；其他渠道无法承担当前请求时保留符合条件的备用渠道。再次成功可提前恢复。授权、模型约束、预算、并发、价格有效期和限流冷却仍然生效。已经开始输出的对话不会为切换渠道而重发。
- Bot 在“有常规渠道 / 仅有备用 / 无空闲已验证渠道”之间切换时通知。状态告警共用 60 秒冷却，只在服务私有数据目录保存最后一次成功告警时间 `tg-alert.time`（0600），不写入消息、用户或钥匙。若无法持久化，当前进程仍使用内存冷却。重启首次采样仍只建立基线。

在聚合网关内展开「近七日网关账本」即可看趋势，**不必启用 Bot**。与私聊共用本地账本，以北京时间划日，含今天。USD 和 CNY 分开，已计量、估算、预占分别合计；未记录不推断为零。仅提供汇总，不包含工具、模型、账户、请求内容或密钥。

可选日报：在已有私有配置中增加 `"daily_hour": 8`（整数 0–23，默认关闭）。持续在线并跨入该小时后，首轮成功轮询推送昨日账本。服务在目标小时内启动不补发，可用 `/yesterday` 查询。不要与旧 Bot 共用 Token 或启动第二个轮询实例。没有网关账本时无法统计历史。

隔离测试：在装有项目依赖的环境运行 `python3 -B -m unittest discover -s tests -v`。仅使用临时库、回环 HTTP 模拟上游和模拟 Bot API，不触碰在用数据。
