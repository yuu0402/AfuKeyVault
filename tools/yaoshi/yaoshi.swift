// yaoshi（钥匙）：从本机钥匙库取指定的一条凭据（AI 密钥、账号、令牌、备注），只作为环境变量交给一个子命令。
// 只做两种网络请求，只连 127.0.0.1：GET /v2/overview（列表）、POST /v1/items/{id}/reveal（取一把）。
// 密钥和设备令牌只在内存里：不打印、不写日志、不进命令行参数、不落文件、不碰剪贴板。
import Darwin
import Foundation
import Security

let keychainService = "local.afukeyvault.cli"
let keychainAccount = "mac"
let tool = "钥匙库取用"

func say(_ text: String) {
    FileHandle.standardError.write(Data((tool + "：" + text + "\n").utf8))
}

// 125 是本命令自己出错；子命令的退出码原样返回。
func die(_ text: String, _ code: Int32 = 125) -> Never {
    say(text)
    exit(code)
}

func matches(_ value: String, _ pattern: String) -> Bool {
    value.range(of: "^(?:" + pattern + ")$", options: .regularExpression) != nil
}

// MARK: - 配置（测试版才允许从环境变量改端口、令牌、对照表；正式版写死）

#if YAOSHI_TEST
let env = ProcessInfo.processInfo.environment
let port = UInt16(env["YAOSHI_TEST_PORT"] ?? "") ?? 1
let tablePath = env["YAOSHI_TEST_TABLE"] ?? "/nonexistent"
func deviceToken() -> String { env["YAOSHI_TEST_TOKEN"] ?? "" }
#else
let port: UInt16 = 8876
let tablePath = NSHomeDirectory() + "/.config/afu-yaoshi/对照表.json"

func deviceToken() -> String {
    // 不弹窗：钥匙串不肯直接给，就当作没配对。
    SecKeychainSetUserInteractionAllowed(false)
    let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: keychainService,
        kSecAttrAccount as String: keychainAccount,
        kSecMatchLimit as String: kSecMatchLimitOne,
        kSecReturnData as String: true,
    ]
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    if status == errSecItemNotFound { die("这台 Mac 还没给本命令配对（钥匙串里没有令牌）。") }
    guard status == errSecSuccess, let data = result as? Data, let token = String(data: data, encoding: .ascii) else {
        die("读不到钥匙串里的令牌（代码 \(status)）。可能是钥匙串锁着（例如远程登录进来的），或程序被重新编译过，需要重新配对。")
    }
    return token
}
#endif

let tokenPattern = "dv1_[0-9a-f]{32}\\.[A-Za-z0-9_-]{43}"

// MARK: - 本机 HTTP（直接开套接字：没有代理、缓存、重定向，只能到 127.0.0.1）

func request(_ method: String, _ path: String, token: String) -> [String: Any] {
    let down = "钥匙库服务没开（本机 \(port) 端口连不上）。先确认这台 Mac 上的钥匙库服务在运行。"
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    if fd < 0 { die(down) }
    defer { close(fd) }
    var limit = timeval(tv_sec: 60, tv_usec: 0)
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
    var one: Int32 = 1
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_port = port.bigEndian
    address.sin_addr.s_addr = inet_addr("127.0.0.1")
    let connected = withUnsafePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
        }
    }
    if connected != 0 { die(down) }

    var head = "\(method) \(path) HTTP/1.1\r\nHost: 127.0.0.1:\(port)\r\nAuthorization: Bearer \(token)\r\n"
    if method == "POST" { head += "Content-Length: 0\r\n" }
    head += "Connection: close\r\n\r\n"
    let bytes = Array(head.utf8)
    var sent = 0
    while sent < bytes.count {
        let n = bytes.withUnsafeBytes { send(fd, $0.baseAddress! + sent, bytes.count - sent, 0) }
        if n <= 0 { die("和钥匙库服务的连接中断了。") }
        sent += n
    }
    var raw = Data()
    var buffer = [UInt8](repeating: 0, count: 65536)
    while true {
        let n = recv(fd, &buffer, buffer.count, 0)
        if n == 0 { break }
        if n < 0 { die("钥匙库服务没有按时回应。") }
        raw.append(contentsOf: buffer[0..<n])
        if raw.count > 8 * 1024 * 1024 { die("钥匙库服务的回应过大。") }
    }
    guard let split = raw.range(of: Data("\r\n\r\n".utf8)),
          let header = String(data: raw[raw.startIndex..<split.lowerBound], encoding: .ascii),
          let status = header.split(separator: " ").dropFirst().first.flatMap({ Int($0) }) else {
        die("钥匙库服务的回应看不懂。")
    }
    switch status {
    case 200: break
    case 401: die("钥匙库不认本命令的配对令牌（可能已被撤销），需要重新配对。")
    case 404: die("钥匙库里找不到这条记录了，请更新对照表。")
    case 409: die("这条记录现在不允许读取（钥匙库拒绝）。")
    case 429: die("取得太频繁了，钥匙库限速中，过一分钟再试。")
    case 503: die("钥匙库暂时打不开（钥匙串或数据文件读不了）。")
    default: die("钥匙库服务返回了错误（状态码 \(status)）。")
    }
    guard let object = try? JSONSerialization.jsonObject(with: raw[split.upperBound...]) as? [String: Any] else {
        die("钥匙库服务的回应看不懂。")
    }
    return object
}

// MARK: - 对照表

struct Entry {
    let name, group, item, variable: String
    let urlVariable: String?
    let userVariable: String?
    let host: String
}

func loadTable() -> [Entry] {
    guard let data = FileManager.default.contents(atPath: tablePath) else { die("找不到对照表：\(tablePath)") }
    guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let rows = root["条目"] as? [[String: Any]] else { die("对照表格式不对：\(tablePath)") }
    var seen = Set<String>()
    return rows.map { row in
        guard let name = row["名称"] as? String, matches(name, "[a-z0-9][a-z0-9._-]{0,39}"),
              let item = row["条目"] as? String, matches(item, "[a-f0-9]{32}"),
              let variable = row["变量"] as? String, matches(variable, "[A-Z][A-Z0-9_]*_(API_KEY|KEY|TOKEN|SECRET|PASSWORD|NOTE)"),
              seen.insert(name).inserted else { die("对照表里有一行写错了（名称、条目或变量不合规，或名称重复）。") }
        let urlVariable = row["地址变量"] as? String
        if let u = urlVariable, !matches(u, "[A-Z][A-Z0-9_]*_BASE_URL") { die("对照表里「\(name)」的地址变量要以 _BASE_URL 结尾。") }
        let userVariable = row["账号变量"] as? String
        if let u = userVariable, !matches(u, "[A-Z][A-Z0-9_]*_(KEY_ID|USER|USERNAME)") {
            die("对照表里「\(name)」的账号变量要以 _KEY_ID、_USER 或 _USERNAME 结尾。")
        }
        return Entry(name: name, group: row["平台"] as? String ?? name, item: item, variable: variable,
                     urlVariable: urlVariable, userVariable: userVariable, host: row["主机"] as? String ?? "")
    }
}

// MARK: - 状态：用钥匙库算好的那一份，和网页同一套

// 服务端给了判定就照它说；没给（服务端退回了旧版）才用下面的旧简化版。
func judged(_ item: [String: Any], otherwise: () -> (String, String)) -> (String, String) {
    guard let verdict = item["verdict"] as? [String: Any], let word = verdict["word"] as? String else { return otherwise() }
    var why = verdict["why"] as? String ?? ""
    if let flagship = verdict["flagship"] as? String, !flagship.isEmpty { why = "✓旗舰可用 " + flagship + "；" + why }
    return (word, why)
}

// MARK: - 旧简化版

struct Row {
    let id, label, note, host, baseURL, apiBase, state, why, kind, username: String
}

func host(of url: String) -> String { URL(string: url)?.host ?? "" }

func classify(_ row: [String: Any]) -> (String, String) {
    func object(_ key: String) -> [String: Any] { row[key] as? [String: Any] ?? [:] }
    func flag(_ d: [String: Any], _ key: String) -> Bool? { d[key] as? Bool }
    func text(_ d: [String: Any], _ key: String) -> String { d[key] as? String ?? "" }
    let alive = object("alive"), usable = object("usable"), probe = object("auto_probe")
    let quota = object("quota"), health = object("health"), last = object("last_try")
    let deadCauses = ["key_invalid", "revoked", "paused", "paused_resume"]
    let aliveCause = flag(alive, "ok") == false ? text(alive, "cause") : ""
    let usableCause = flag(usable, "ok") == false ? text(usable, "cause") : ""
    let formatter = ISO8601DateFormatter()
    let expired = [row["expires_at"], quota["expires_at"]].contains {
        ($0 as? String).flatMap { formatter.date(from: $0) }.map { $0 <= Date() } ?? false
    }
    var money: Double?
    if text(quota, "state") == "available", flag(quota, "stale") != true, flag(quota, "unlimited") != true {
        money = (quota["remaining"] as? NSNumber)?.doubleValue
    }
    let hasMoney = (money ?? 0) > 0
    let hasPack = (quota["details"] as? [[String: Any]] ?? []).contains {
        ["次", "积分", "tokens"].contains($0["unit"] as? String ?? "") && (($0["remaining"] as? NSNumber)?.doubleValue ?? 0) > 0
    }

    if expired { return ("失效", "已经过期") }
    if deadCauses.contains(aliveCause) || deadCauses.contains(usableCause) { return ("失效", "对方不认这把钥匙") }
    if text(health, "state") == "error" && flag(usable, "ok") != true { return ("失效", "最近检查没通过") }
    let probeCause = flag(probe, "ok") == false ? text(probe, "cause") : ""
    if probeCause == "key_invalid" { return ("失效", "实测时对方说钥匙无效") }
    if probeCause == "arrears" { return ("欠费", "实测时对方说欠费") }
    if !hasMoney && (usableCause == "arrears" || aliveCause == "arrears") { return ("欠费", "对方说余额不足") }
    if let left = money, left <= 0, !hasPack { return ("欠费", "余额为 0") }
    if flag(probe, "ok") == true { return ("能用", "实测通过") }
    if probeCause.hasPrefix("quota") { return ("受限", "对方说额度用完了") }
    if flag(probe, "ok") == false { return ("未测出", "实测没通过") }
    if flag(quota, "platform_available") == false { return ("受限", "站点暂停了账户服务") }
    if ["source", "group", "model", "quota_model", "quota_daily", "quota_used"].contains(text(last, "result"))
        || text(last, "result").hasPrefix("scope") { return ("受限", "权限或额度受限") }
    if !usableCause.isEmpty && usableCause != "too_large" { return ("受限", "上次请求被拒") }
    if flag(usable, "ok") == true { return ("能用", "发过请求") }
    if flag(alive, "ok") == true { return ("能用", "只验过钥匙，没发过对话") }
    return ("未测出", "还没验过")
}

// 账号、令牌、备注：看钥匙库 Mac 端那一次官方接口检查的结果。
func checked(_ item: [String: Any]) -> (String, String) {
    let check = item["check"] as? [String: Any] ?? [:]
    let why = check["reason"] as? String ?? ""
    switch check["state"] as? String {
    case "ok": return ("能用", "官方接口认得")
    case "bad": return (why.hasPrefix("对方不认") || why.hasPrefix("AWS 不认") || why.contains("停用或过期") ? "失效" : "未测出", why)
    case "manual": return ("没法测", "这一类没法自动测")
    default: return ("未测出", "还没测")
    }
}

func overview(_ token: String) -> [String: Row] {
    let reply = request("GET", "/v2/overview", token: token)
    guard let items = reply["items"] as? [[String: Any]] else { die("钥匙库服务的回应看不懂。") }
    var rows: [String: Row] = [:]
    for item in items {
        // AI 密钥和账号/令牌/备注；目录标签、订阅账号、测绘类（fofa）一律不列。
        let kind = item["kind"] as? String ?? ""
        let other = ["password", "token", "note"].contains(kind)
        guard other || kind == "api_key" && item["testable"] != nil, item["provider"] as? String != "fofa",
              let id = item["id"] as? String else { continue }
        let base = item["base_url"] as? String ?? ""
        let (state, why) = judged(item) { other ? checked(item) : classify(item) }
        rows[id] = Row(id: id, label: item["label"] as? String ?? "", note: item["note"] as? String ?? "",
                       host: host(of: base), baseURL: base, apiBase: item["api_base"] as? String ?? base,
                       state: state, why: why, kind: kind, username: item["username"] as? String ?? "")
    }
    return rows
}

// 备注和名称是手填的文字：长得像钥匙的一律遮掉。
func scrub(_ text: String) -> String {
    var out = text.replacingOccurrences(of: "\n", with: "、")
    out = out.replacingOccurrences(of: "[A-Za-z0-9_+=~./-]{20,}", with: "〔已遮〕", options: .regularExpression)
    out = out.filter { !($0.unicodeScalars.first.map { $0.value < 32 || $0.value == 127 } ?? false) }
    return out.count > 40 ? String(out.prefix(40)) + "…" : out
}

// MARK: - 命令

func list() {
    let table = loadTable()
    let rows = overview(deviceToken())
    print("名称\t状态\t环境变量\t平台\t备注")
    for entry in table {
        guard let row = rows[entry.item] else {
            print("\(entry.name)\t已不在库里\t\(entry.variable)\t\(entry.host)\t-")
            continue
        }
        let variables = [entry.userVariable, entry.variable, entry.urlVariable].compactMap { $0 }.joined(separator: " + ")
        let remark = scrub(row.note.isEmpty || row.note == row.label ? row.label : row.label + "｜" + row.note)
        print("\(entry.name)\t\(row.state)（\(row.why)）\t\(variables)\t\(row.host)\t\(remark)")
    }
    let listed = Set(table.map(\.item))
    let outside = rows.values.filter { !listed.contains($0.id) }
    let keys = outside.filter { $0.kind == "api_key" }.count
    if keys > 0 { print("另有 \(keys) 把 AI 钥匙不在对照表里，本命令取不到。") }
    // 条目编号不是秘密：列出来，好在对照表里添一行。
    let kinds = ["password": "账号密码", "token": "令牌", "note": "备注"]
    for row in outside.filter({ $0.kind != "api_key" }).sorted(by: { $0.label < $1.label }) {
        print("不在对照表里：\(kinds[row.kind] ?? row.kind)\t\(scrub(row.label))\t条目 \(row.id)")
    }
}

func find(_ name: String, _ table: [Entry]) -> Entry {
    if let entry = table.first(where: { $0.name == name }) { return entry }
    let same = table.filter { $0.group == name }.map(\.name)
    if !same.isEmpty { die("「\(name)」有 \(same.count) 把，不会替你挑，请写明其中一个：\(same.joined(separator: "、"))") }
    die("对照表里没有「\(name)」。用 yaoshi list 看可用名称。")
}

func run(_ names: [String], _ command: [String]) -> Never {
    let table = loadTable()
    var chosen: [Entry] = []
    for name in names {
        let entry = find(name, table)
        if chosen.contains(where: { $0.name == entry.name }) { continue }
        for other in chosen {
            if other.variable == entry.variable
                || (entry.urlVariable != nil && other.urlVariable == entry.urlVariable)
                || (entry.userVariable != nil && other.userVariable == entry.userVariable) {
                die("「\(other.name)」和「\(entry.name)」要用同一个环境变量 \(entry.variable)，一次只能选一把。")
            }
        }
        chosen.append(entry)
    }
    let token = deviceToken()
    let rows = overview(token)
    // 先把状态全查完，有一把不行就一把也不取。
    for entry in chosen {
        guard let row = rows[entry.item] else { die("「\(entry.name)」对应的记录已经不在钥匙库里了。") }
        if row.state == "失效" { die("「\(entry.name)」已经失效（\(row.why)），没有取用。请换一把，或在钥匙库里重新实测。") }
        if row.state == "欠费" { die("「\(entry.name)」欠费了（\(row.why)），没有取用。充值后在钥匙库里重新实测一下。") }
        if !entry.host.isEmpty && row.host != entry.host {
            die("「\(entry.name)」在钥匙库里的地址变了（现在是 \(row.host.isEmpty ? "空" : row.host)，对照表写的是 \(entry.host)），为免发错地方没有取用。")
        }
    }
    var values: [(String, String)] = []
    var removals: [String] = []
    for entry in chosen {
        let row = rows[entry.item]!
        if row.state != "能用" && row.state != "没法测" { say("提醒：「\(entry.name)」当前是\(row.state)（\(row.why)）。") }
        let reply = request("POST", "/v1/items/\(entry.item)/reveal", token: token)
        guard let key = reply["api_key"] as? String, !key.isEmpty, !key.utf8.contains(0),
              host(of: reply["base_url"] as? String ?? "") == row.host else { die("钥匙库返回的内容不对，没有运行。") }
        values.append((entry.variable, key))
        if let userVariable = entry.userVariable { values.append((userVariable, row.username)) }
        // 另一个认证变量会盖过这把钥匙，还可能把它发给别的站点。
        if entry.variable == "ANTHROPIC_API_KEY" { removals.append("ANTHROPIC_AUTH_TOKEN") }
        if let urlVariable = entry.urlVariable {
            var url = row.apiBase
            // Anthropic 的客户端自己会接 /v1。
            if urlVariable.hasPrefix("ANTHROPIC") && url.hasSuffix("/v1") { url.removeLast(3) }
            if url.isEmpty { removals.append(urlVariable) } else { values.append((urlVariable, url)) }
        }
    }
    for name in removals { unsetenv(name) }
    for (name, value) in values { setenv(name, value, 1) }
    var argv: [UnsafeMutablePointer<CChar>?] = command.map { strdup($0) }
    argv.append(nil)
    execvp(command[0], argv)
    let missing = errno == ENOENT
    die(missing ? "找不到要运行的命令：\(command[0])" : "这个命令没法运行：\(command[0])", missing ? 127 : 126)
}

#if !YAOSHI_TEST
// 只给配对脚本用：从管道收令牌存进钥匙串。钥匙串默认只信任创建它的这个程序。
func storeToken() {
    var info = stat()
    guard fstat(0, &info) == 0, info.st_mode & S_IFMT == S_IFIFO,
          let line = readLine(strippingNewline: true), matches(line, tokenPattern) else { die("没有收到有效令牌。") }
    let add: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: keychainService,
        kSecAttrAccount as String: keychainAccount,
        kSecAttrLabel as String: "Mac 取用命令 yaoshi 的钥匙库配对令牌",
        kSecValueData as String: Data(line.utf8),
    ]
    let status = SecItemAdd(add as CFDictionary, nil)
    if status != errSecSuccess { die("写钥匙串失败（代码 \(status)）。已有旧令牌时请先 yaoshi forget。") }
}

func forget() {
    let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: keychainService,
        kSecAttrAccount as String: keychainAccount,
    ]
    let status = SecItemDelete(query as CFDictionary)
    if status != errSecSuccess && status != errSecItemNotFound { die("删钥匙串条目失败（代码 \(status)）。") }
    say("钥匙串里的令牌已删。钥匙库里的设备记录要另外撤销（见说明）。")
}
#endif

let help = """
用法：
  yaoshi list                              看有哪些钥匙可用（不显示密钥）
  yaoshi run 名称 [名称…] -- 命令 [参数…]    只给这一个命令带上钥匙运行
  yaoshi forget                            删掉钥匙串里本命令的配对令牌
"""

var core = rlimit(rlim_cur: 0, rlim_max: 0)
setrlimit(RLIMIT_CORE, &core)
let arguments = Array(CommandLine.arguments.dropFirst())
switch arguments.first {
case "list" where arguments.count == 1:
    list()
case "run":
    guard let split = arguments.firstIndex(of: "--"), split > 1, split + 1 < arguments.count else {
        die("写法是：yaoshi run 名称 [名称…] -- 命令")
    }
    run(Array(arguments[1..<split]), Array(arguments[(split + 1)...]))
#if !YAOSHI_TEST
case "_store-token" where arguments.count == 1:
    storeToken()
case "forget" where arguments.count == 1:
    forget()
#endif
case nil, "-h", "--help", "help", "帮助":
    print(help)
default:
    die("看不懂这个写法。\n" + help)
}
