import sys
import csv, json, os, socket, ssl, statistics, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial

DATA = os.getenv("DATA_DIR", "/data")
DOMAINS_FILE = os.getenv("DOMAINS_FILE", "/config/domains.txt")
DEFAULT_DOMAINS = "/app/domains.txt"
RUN_AT = os.getenv("RUN_AT", "04:00,19:00")  # 多个时间用逗号分隔
BIND = os.getenv("BIND", "127.0.0.1")  # HTTP 监听地址；留空或 0.0.0.0 监听所有网卡
PORT = int(os.getenv("PORT", "26110"))
PUBLIC_FILES = {"hosts.txt", "adguard.txt"}  # 对外只暴露这两个文件，其余（state.json、cf/*）一律 404
TIMEOUT = float(os.getenv("TIMEOUT", "3"))
WORKERS = int(os.getenv("WORKERS", "8"))  # 并发域名数
IP_WORKERS = int(os.getenv("IP_WORKERS", "4"))  # 单域名内候选 IP 并发数；总并发约 WORKERS×IP_WORKERS
MAX_LATENCY = float(os.getenv("MAX_LATENCY", "800"))  # ms，超过不写入规则；0 = 不限制
MAX_LATENCY_OVERRIDE = {}  # 域名 -> 单独的 ms 上限，解析自 MAX_LATENCY_MAP
for _item in os.getenv("MAX_LATENCY_MAP", "").split(","):
    if "=" in _item:
        _d, _v = _item.split("=", 1)
        try:
            MAX_LATENCY_OVERRIDE[_d.strip()] = float(_v)
        except ValueError:
            pass
KEEP_DAYS = float(os.getenv("KEEP_DAYS", "3"))  # 测速失败时沿用上次 IP 的最长天数；0 = 不沿用
SWITCH_RATIO = float(os.getenv("SWITCH_RATIO", "0.8"))  # 新 IP 延迟 < 旧 IP × 此值才切换；1 = 总是选最快
CF_WATCH = int(os.getenv("CF_WATCH", "300"))  # 秒，检查 cfst 结果是否更新；0 = 关闭
CF_RESULT = os.getenv("CF_RESULT", "/data/cf/result.csv")
CF_RESULT6 = os.getenv("CF_RESULT6", "/data/cf/result6.csv")
CF_IPV6 = os.getenv("CF_IPV6", "1") != "0"  # CF 域名同时优选 IPv6（AAAA）
CF_TOP = int(os.getenv("CF_TOP", "5"))
CF_MAX_AGE = float(os.getenv("CF_MAX_AGE", "48"))  # 小时
HEALTH_MAX_AGE = float(os.getenv("HEALTH_MAX_AGE", "26"))  # 小时
CF_MODE_FILE = os.getenv("CF_MODE_FILE", "")
STATE_FILE = os.path.join(DATA, "state.json")
# GitHub 静态资源（Fastly）固定候选，弥补 DoH 返回 IP 过少
GITHUB_FASTLY = {f"185.199.{n}.133" for n in range(108, 112)}
GITHUB_FASTLY_SUFFIX = ("githubusercontent.com", "githubassets.com")
DOH = [
    "https://dns.alidns.com/resolve?name={}&type=A",
    "https://doh.pub/resolve?name={}&type=A",
    "https://cloudflare-dns.com/dns-query?name={}&type=A",
    "https://dns.google/resolve?name={}&type=A",
]
last_cf_count = 0


def log(*a):
    print(datetime.now().strftime("%F %T"), *a, flush=True)


def doh_query(url, domain):
    try:
        req = urllib.request.Request(url.format(domain), headers={"accept": "application/dns-json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return {a["data"] for a in json.load(r).get("Answer", []) if a.get("type") == 1}
    except Exception:
        return set()


def candidates(domain):
    ips = set()
    if domain.endswith(GITHUB_FASTLY_SUFFIX):
        ips |= GITHUB_FASTLY
    with ThreadPoolExecutor(len(DOH)) as ex:  # 多个 DoH 同时查询
        for r in ex.map(lambda u: doh_query(u, domain), DOH):
            ips |= r
    try:
        ips |= {i[4][0] for i in socket.getaddrinfo(domain, 443, socket.AF_INET)}
    except Exception:
        pass
    return ips


def tls_handshake(ip, domain, ctx):
    try:
        t = time.perf_counter()
        with socket.create_connection((ip, 443), timeout=TIMEOUT) as s:
            with ctx.wrap_socket(s, server_hostname=domain):
                return (time.perf_counter() - t) * 1000
    except Exception:
        return None


def tls_latency(ip, domain):
    """TLS 握手延迟（毫秒），并用证书校验过滤污染 IP。
    首次失败直接放弃；先测 2 次，结果接近（相差 ≤30%）就取平均，否则补第 3 次取中位数。"""
    ctx = ssl.create_default_context()  # 校验证书，过滤污染 IP
    first = tls_handshake(ip, domain, ctx)
    if first is None:
        return None
    second = tls_handshake(ip, domain, ctx)
    if second is None:
        return None
    if abs(first - second) <= max(first, second) * 0.3:
        return (first + second) / 2
    third = tls_handshake(ip, domain, ctx)
    res = [x for x in (first, second, third) if x is not None]
    return statistics.median(res)


def score_ips(ips, domain):
    """同一域名的候选 IP 并发测速（最多 IP_WORKERS 个），返回 [(延迟, IP)]。"""
    ips = list(ips)
    if not ips:
        return []
    with ThreadPoolExecutor(min(len(ips), IP_WORKERS)) as ex:
        lats = list(ex.map(lambda ip: tls_latency(ip, domain), ips))
    return [(lat, ip) for lat, ip in zip(lats, ips) if lat is not None]


def with_old(ips, old, v6=False):
    """把上次使用的 IP 加入候选，便于比较是否值得切换。"""
    ips = list(ips)
    if old and ((":" in old["ip"]) == v6) and old["ip"] not in ips:
        ips.append(old["ip"])
    return ips


def pick(domain, rtype, scored, old, tag, total):
    """选出最终 IP。返回 {"ip", "lat", "ts"} 或 None。
    - 新 IP 没有比旧 IP 快到 SWITCH_RATIO 以上时保持旧 IP
    - 测速失败或超过该域名的延迟上限时，在 KEEP_DAYS 内沿用上次结果"""
    now = time.time()
    limit = MAX_LATENCY_OVERRIDE.get(domain, MAX_LATENCY)
    if scored:
        lat, ip = min(scored)
        if old and ip != old["ip"]:
            old_lat = next((l for l, i in scored if i == old["ip"]), None)
            if (old_lat is not None and (not limit or old_lat <= limit)
                    and lat >= old_lat * SWITCH_RATIO):
                lat, ip, tag = old_lat, old["ip"], tag + "/保持"
        if not (limit and lat > limit):
            log(f"[{tag}] {domain} -> {ip} {lat:.0f}ms （{len(scored)}/{total} 可用）")
            return {"ip": ip, "lat": round(lat), "ts": now}
        log(f"[slow] {domain}: 最快 {ip} {lat:.0f}ms > {limit:.0f}ms")
    else:
        log(f"[x] {domain}: 无可用 {rtype}（候选 {total}）")
    if old and KEEP_DAYS and now - old["ts"] <= KEEP_DAYS * 86400:
        log(f"[keep] {domain} 沿用上次 {old['ip']}（{(now - old['ts']) / 3600:.0f}h 前测得）")
        return old
    return None


def best_ip(domain, old=None):
    ips = with_old(candidates(domain), old)
    return pick(domain, "IP", score_ips(ips, domain), old, "ok", len(ips))


def best_cf_ip(domain, cf_ips, old=None):
    """用优选 IP 做 TLS 复核（校验证书）；全部失败时回退普通测速。"""
    ips = with_old(cf_ips, old)
    scored = score_ips(ips, domain)
    if scored:
        return pick(domain, "IP", scored, old, "cf", len(ips))
    if cf_ips:
        log(f"[cf] {domain}: 优选 IP 均不可用，回退 DoH 测速")
    return best_ip(domain, old)


def best_cf_ip6(domain, cf_ips6, old=None):
    """IPv6 优选；失败且无可沿用结果时不写 AAAA（走默认解析）。"""
    ips = with_old(cf_ips6, old, v6=True)
    if not ips:
        return None
    return pick(domain, "IPv6", score_ips(ips, domain), old, "cf6", len(ips))


def parse_domains(path):
    """返回 (普通域名, CF 域名)。[cloudflare] 之后归入 CF 组，其他 [xxx] 切回普通组。
    同一个域名重复出现（含跨组重复）时，只保留第一次出现的分组，并打印一次告警。"""
    normal, cf = [], []
    seen = {}
    target_name = "normal"
    target = normal
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                is_cf = line[1:-1].strip().lower() == "cloudflare"
                target, target_name = (cf, "cloudflare") if is_cf else (normal, "normal")
                continue
            if line in seen:
                if seen[line] != target_name:
                    log(f"[warn] {line} 同时出现在 {seen[line]} 和 {target_name} 分组，按先出现的为准")
                continue
            seen[line] = target_name
            target.append(line)
    return normal, cf


def load_domains():
    """优先读挂载的 DOMAINS_FILE；不存在、是目录或为空时回退到镜像自带列表。"""
    for path in (DOMAINS_FILE, DEFAULT_DOMAINS):
        if not os.path.isfile(path):
            continue
        normal, cf = parse_domains(path)
        if normal or cf:
            log(f"使用域名列表: {path}")
            return normal, cf
    raise RuntimeError("没有可用的域名列表")


def load_cf_ips(path, v6=False):
    """读取 cfst 结果（已按下载速度排序），取前 CF_TOP 个指定协议的 IP；缺失或过期返回空。"""
    tag = "cf6" if v6 else "cf"
    if not os.path.isfile(path):
        log(f"[{tag}] 未找到 {path}" + ("，CF 域名只写 A 记录" if v6 else "，CF 域名回退 DoH 测速"))
        return []
    age = (time.time() - os.path.getmtime(path)) / 3600
    if age > CF_MAX_AGE:
        log(f"[{tag}] 结果已过期 {age:.0f}h > {CF_MAX_AGE:.0f}h，不使用")
        return []
    ips = []
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f)
            next(rows, None)  # 表头
            for row in rows:
                ip = row[0].strip() if row else ""
                if ip and ((":" in ip) == v6) and ip not in ips:
                    ips.append(ip)
                if len(ips) >= CF_TOP:
                    break
    except Exception as e:
        log(f"[{tag}] 读取结果失败:", e)
        return []
    log(f"[{tag}] 优选 IP: {', '.join(ips) or '无'}")
    return ips


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def write_atomic(name, text):
    tmp = os.path.join(DATA, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, os.path.join(DATA, name))  # 原子替换


def notify_cfst(enabled):
    if not CF_MODE_FILE:
        return
    try:
        os.makedirs(os.path.dirname(os.path.abspath(CF_MODE_FILE)), exist_ok=True)
        tmp = CF_MODE_FILE + ".tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write("on" if enabled else "off")
        os.replace(tmp, CF_MODE_FILE)
    except OSError as e:
        log("[warn] 无法更新 cfst 开关:", e)


def run():
    global last_cf_count
    t0 = time.perf_counter()
    normal, cf = load_domains()
    last_cf_count = len(cf)
    notify_cfst(bool(cf))
    state = load_state()
    cf_ips = load_cf_ips(CF_RESULT) if cf else []
    cf_ips6 = load_cf_ips(CF_RESULT6, v6=True) if cf and CF_IPV6 else []
    log(f"开始检测 {len(normal)} 个普通域名、{len(cf)} 个 CF 域名")
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {}
        for d in normal:
            futs[f"{d}|A"] = ex.submit(best_ip, d, state.get(f"{d}|A"))
        for d in cf:
            futs[f"{d}|A"] = ex.submit(best_cf_ip, d, cf_ips, state.get(f"{d}|A"))
            if CF_IPV6:
                futs[f"{d}|AAAA"] = ex.submit(best_cf_ip6, d, cf_ips6, state.get(f"{d}|AAAA"))
        new_state = {}
        for key, f in futs.items():
            r = f.result()
            if r:
                new_state[key] = r
    results = [(k.split("|")[0], v["ip"]) for k, v in new_state.items()]
    stamp = datetime.now().strftime("%F %T")
    hosts = [f"# Updated: {stamp}"] + [f"{ip} {d}" for d, ip in results]
    adg = ["! Title: my-hosts", f"! Updated: {stamp}"] + \
          [f"||{d}^$dnsrewrite=NOERROR;{'AAAA' if ':' in ip else 'A'};{ip}" for d, ip in results]
    write_atomic("hosts.txt", "\n".join(hosts) + "\n")
    write_atomic("adguard.txt", "\n".join(adg) + "\n")
    write_atomic("state.json", json.dumps(new_state, ensure_ascii=False, indent=1))
    log(f"完成，写入 {len(results)} 条，用时 {time.perf_counter() - t0:.0f}s")


def run_times():
    times = set()
    for x in RUN_AT.split(","):
        try:
            h, m = map(int, x.strip().split(":"))
            if not (0 <= h < 24 and 0 <= m < 60):
                raise ValueError
            times.add((h, m))
        except ValueError:
            if x.strip():
                log(f"忽略无效的 RUN_AT 时间: {x!r}")
    return sorted(times) or [(4, 0)]


def next_run(now):
    best = None
    for h, m in run_times():
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t <= now:
            t += timedelta(days=1)
        best = t if best is None or t < best else best
    return best


def cf_mtime():
    return tuple(os.path.getmtime(p) if os.path.isfile(p) else 0 for p in (CF_RESULT, CF_RESULT6))


def scheduler():
    while True:
        seen = cf_mtime()
        try:
            run()
        except Exception as e:
            log("运行出错:", e)
        nxt = next_run(datetime.now())
        log(f"下次运行: {nxt}")
        while True:
            now = datetime.now()
            if now >= nxt:
                break
            wait = (nxt - now).total_seconds()
            if CF_WATCH > 0:
                wait = min(wait, CF_WATCH)
            time.sleep(wait)
            if CF_WATCH > 0 and last_cf_count and cf_mtime() != seen:
                log("[cf] 检测到 cfst 结果更新，重新生成规则")
                break


class PublicOnlyHandler(SimpleHTTPRequestHandler):
    """只对外提供 PUBLIC_FILES 里列出的文件，其余路径一律 404（含 state.json、cf/ 子目录）。"""

    def _allowed(self):
        name = self.path.split("?", 1)[0].lstrip("/")
        return name in PUBLIC_FILES

    def do_GET(self):
        if not self._allowed():
            self.send_error(404, "File not found")
            return
        super().do_GET()

    def do_HEAD(self):
        if not self._allowed():
            self.send_error(404, "File not found")
            return
        super().do_HEAD()

    def list_directory(self, path):
        self.send_error(404, "File not found")
        return None


def check_results(verbose=False):
    """检查输出更新时间和规则数量，允许 KEEP_DAYS 内的回退。"""
    state = load_state()
    now = time.time()
    try:
        updated = min(os.path.getmtime(os.path.join(DATA, name))
                      for name in ("hosts.txt", "adguard.txt", "state.json"))
    except OSError:
        print("规则文件不完整")
        return False
    if verbose:
        print(f"最近生成 {datetime.fromtimestamp(updated):%Y-%m-%d %H:%M:%S}  共 {len(state)} 条")
        print(f"{'Domain':42} {'Type':5} {'IP':39} {'ms':>6}  Last success")
        for key, entry in sorted(state.items()):
            domain, _, kind = key.partition("|")
            stamp = datetime.fromtimestamp(entry["ts"])
            print(f"{domain:42} {kind:5} {entry['ip']:39} {entry['lat']:6}  {stamp:%Y-%m-%d %H:%M:%S}")
    if not state:
        print("没有可用规则")
        return False
    if HEALTH_MAX_AGE > 0 and now - updated > HEALTH_MAX_AGE * 3600:
        print("规则已过期")
        return False
    return True


if __name__ == "__main__":
    if sys.argv[1:] in (["--status"], ["--healthcheck"]):
        sys.exit(0 if check_results("--status" in sys.argv) else 1)
    os.makedirs(DATA, exist_ok=True)
    log(f"时区: {time.tzname}，当前本地时间: {datetime.now()}")
    threading.Thread(target=scheduler, daemon=True).start()
    bind_addr = BIND or "0.0.0.0"
    log(f"HTTP 监听 {bind_addr}:{PORT}，仅提供: {', '.join(sorted(PUBLIC_FILES))}")
    ThreadingHTTPServer((bind_addr, PORT),
                        partial(PublicOnlyHandler, directory=DATA)).serve_forever()
