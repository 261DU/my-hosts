import csv, json, os, socket, ssl, statistics, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial

DATA = os.getenv("DATA_DIR", "/data")
DOMAINS_FILE = os.getenv("DOMAINS_FILE", "/config/domains.txt")
DEFAULT_DOMAINS = "/app/domains.txt"
RUN_AT = os.getenv("RUN_AT", "04:00")
PORT = int(os.getenv("PORT", "26110"))
TIMEOUT = float(os.getenv("TIMEOUT", "3"))
MAX_LATENCY = float(os.getenv("MAX_LATENCY", "800"))  # ms，超过不写入规则；0 = 不限制
CF_RESULT = os.getenv("CF_RESULT", "/data/cf/result.csv")
CF_TOP = int(os.getenv("CF_TOP", "5"))
CF_MAX_AGE = float(os.getenv("CF_MAX_AGE", "48"))  # 小时
# GitHub 静态资源（Fastly）固定候选，弥补 DoH 返回 IP 过少
GITHUB_FASTLY = {f"185.199.{n}.133" for n in range(108, 112)}
GITHUB_FASTLY_SUFFIX = ("githubusercontent.com", "githubassets.com")
DOH = [
    "https://dns.alidns.com/resolve?name={}&type=A",
    "https://doh.pub/resolve?name={}&type=A",
    "https://cloudflare-dns.com/dns-query?name={}&type=A",
    "https://dns.google/resolve?name={}&type=A",
]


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
    for u in DOH:
        ips |= doh_query(u, domain)
    try:
        ips |= {i[4][0] for i in socket.getaddrinfo(domain, 443, socket.AF_INET)}
    except Exception:
        pass
    return ips


def tls_latency(ip, domain):
    ctx = ssl.create_default_context()  # 校验证书，过滤污染 IP
    res = []
    for _ in range(3):
        try:
            t = time.perf_counter()
            with socket.create_connection((ip, 443), timeout=TIMEOUT) as s:
                with ctx.wrap_socket(s, server_hostname=domain):
                    res.append((time.perf_counter() - t) * 1000)
        except Exception:
            pass
    return statistics.median(res) if len(res) >= 2 else None


def accept(domain, lat, ip, tag, ok, total):
    """延迟超过 MAX_LATENCY 时丢弃，让该域名走默认解析。"""
    if MAX_LATENCY and lat > MAX_LATENCY:
        log(f"[slow] {domain}: 最快 {ip} {lat:.0f}ms > {MAX_LATENCY:.0f}ms，不写入")
        return domain, None
    log(f"[{tag}] {domain} -> {ip} {lat:.0f}ms （{ok}/{total} 可用）")
    return domain, ip


def best_ip(domain):
    ips = candidates(domain)
    scored = [(lat, ip) for ip in ips if (lat := tls_latency(ip, domain)) is not None]
    if not scored:
        log(f"[x] {domain}: 无可用 IP（候选 {len(ips)}）")
        return domain, None
    lat, ip = min(scored)
    return accept(domain, lat, ip, "ok", len(scored), len(ips))


def parse_domains(path):
    """返回 (普通域名, CF 域名)。[cloudflare] 之后归入 CF 组，其他 [xxx] 切回普通组。"""
    normal, cf = [], []
    target = normal
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                target = cf if line[1:-1].strip().lower() == "cloudflare" else normal
                continue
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


def load_cf_ips():
    """读取 cfst 的 result.csv（已按下载速度排序），取前 CF_TOP 个 IPv4；缺失或过期返回空。"""
    if not os.path.isfile(CF_RESULT):
        log(f"[cf] 未找到 {CF_RESULT}，CF 域名回退 DoH 测速")
        return []
    age = (time.time() - os.path.getmtime(CF_RESULT)) / 3600
    if age > CF_MAX_AGE:
        log(f"[cf] 结果已过期 {age:.0f}h > {CF_MAX_AGE:.0f}h，CF 域名回退 DoH 测速")
        return []
    ips = []
    try:
        with open(CF_RESULT, encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f)
            next(rows, None)  # 表头
            for row in rows:
                ip = row[0].strip() if row else ""
                if ip and ":" not in ip and ip not in ips:
                    ips.append(ip)
                if len(ips) >= CF_TOP:
                    break
    except Exception as e:
        log("[cf] 读取结果失败:", e)
        return []
    log(f"[cf] 优选 IP: {', '.join(ips) or '无'}")
    return ips


def best_cf_ip(domain, cf_ips):
    """用优选 IP 对域名做 TLS 复核（校验证书），选可用且最快的；全部失败回退普通测速。"""
    scored = [(lat, ip) for ip in cf_ips if (lat := tls_latency(ip, domain)) is not None]
    if scored:
        lat, ip = min(scored)
        return accept(domain, lat, ip, "cf", len(scored), len(cf_ips))
    if cf_ips:
        log(f"[cf] {domain}: 优选 IP 均不可用，回退 DoH 测速")
    return best_ip(domain)


def run():
    normal, cf = load_domains()
    cf_ips = load_cf_ips() if cf else []
    log(f"开始检测 {len(normal)} 个普通域名、{len(cf)} 个 CF 域名")
    with ThreadPoolExecutor(8) as ex:
        futs = [ex.submit(best_ip, d) for d in normal] + \
               [ex.submit(best_cf_ip, d, cf_ips) for d in cf]
        results = [r for r in (f.result() for f in futs) if r[1]]
    stamp = datetime.now().strftime("%F %T")
    hosts = [f"# Updated: {stamp}"] + [f"{ip} {d}" for d, ip in results]
    adg = ["! Title: my-hosts", f"! Updated: {stamp}"] + \
          [f"||{d}^$dnsrewrite=NOERROR;A;{ip}" for d, ip in results]
    for name, lines in (("hosts.txt", hosts), ("adguard.txt", adg)):
        tmp = os.path.join(DATA, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, os.path.join(DATA, name))  # 原子替换
    log(f"完成，写入 {len(results)} 条")


def scheduler():
    while True:
        try:
            run()
        except Exception as e:
            log("运行出错:", e)
        h, m = map(int, RUN_AT.split(":"))
        now = datetime.now()
        nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        log(f"下次运行: {nxt}")
        time.sleep((nxt - now).total_seconds())


if __name__ == "__main__":
    os.makedirs(DATA, exist_ok=True)
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT),
                        partial(SimpleHTTPRequestHandler, directory=DATA)).serve_forever()
