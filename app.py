import json, os, socket, ssl, statistics, threading, time, urllib.request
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


def best_ip(domain):
    ips = candidates(domain)
    scored = [(lat, ip) for ip in ips if (lat := tls_latency(ip, domain)) is not None]
    if not scored:
        log(f"[x] {domain}: 无可用 IP（候选 {len(ips)}）")
        return domain, None
    lat, ip = min(scored)
    log(f"[ok] {domain} -> {ip} {lat:.0f}ms （{len(scored)}/{len(ips)} 可用）")
    return domain, ip


def load_domains():
    """优先读挂载的 DOMAINS_FILE；不存在、是目录或为空时回退到镜像自带列表。"""
    for path in (DOMAINS_FILE, DEFAULT_DOMAINS):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            domains = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
        if domains:
            log(f"使用域名列表: {path}")
            return domains
    raise RuntimeError("没有可用的域名列表")


def run():
    domains = load_domains()
    log(f"开始检测 {len(domains)} 个域名")
    with ThreadPoolExecutor(8) as ex:
        results = [r for r in ex.map(best_ip, domains) if r[1]]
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
