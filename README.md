# my-hosts

每天自动测速 GitHub / Steam / TMDB 等域名的最快可用 IP，并支持 Cloudflare 站点优选，生成 AdGuard Home 可订阅的规则。

## 原理
1. 普通域名：用多个 DoH（阿里、腾讯、Cloudflare、Google）收集候选 IP
2. Cloudflare 域名：由 `cfst` 容器（[CloudflareSpeedTest](https://github.com/XIU2/CloudflareSpeedTest)）每天扫描 CF IP 段，输出 `data/cf/result.csv`，my-hosts 取前几名
3. 对每个 IP 做 TCP+TLS 握手并校验证书（过滤污染 / 不可用 IP），取 3 次中位数，选最快的
4. 生成 `hosts.txt` 和 `adguard.txt`（`$dnsrewrite` 格式），通过 HTTP 26110 端口提供

## 部署
```bash
docker compose pull
docker compose up -d
docker logs -f my-hosts-cfst   # 看 CF 优选
docker logs -f my-hosts
curl http://127.0.0.1:26110/adguard.txt
```

> cfst 首次启动会马上测一次，耗时几分钟；my-hosts 可能先于它完成，此时 CF 域名先用 DoH 结果，检测到 cfst 结果更新后（默认每 5 分钟检查）会自动重新生成规则。

## AdGuard Home 订阅
过滤器 → DNS 黑名单 → 添加黑名单 → 自定义列表：

- `http://<宿主机IP>:26110/adguard.txt`（推荐）
- 或 `http://<宿主机IP>:26110/hosts.txt`

compose 默认 `network_mode: host`，不能用容器名访问；ADGH 在同一台机器上可填 `http://127.0.0.1:26110/adguard.txt`。

## 自定义域名
新建 `config/domains.txt`（格式同仓库里的 `domains.txt`），然后 `docker restart my-hosts`；没有这个文件时使用镜像自带列表。

`[cloudflare]` 之后的域名走 CF 优选：
```
github.com
[cloudflare]
example.com
```

## 配置
**my-hosts**
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `04:00,19:00` | 每天运行时间，逗号分隔多个（启动时也会立即跑一次） |
| `KEEP_DAYS` | `3` | 测速失败或超过延迟上限时，沿用上次 IP 的最长天数，`0` 不沿用 |
| `SWITCH_RATIO` | `0.8` | 新 IP 延迟低于旧 IP × 此值才切换，`1` 为总是选最快 |
| `CF_WATCH` | `300` | 每隔多少秒检查 cfst 结果，更新后自动重新生成规则，`0` 关闭 |
| `TIMEOUT` | `3` | 单次连接超时（秒） |
| `WORKERS` | `8` | 同时测速的域名数 |
| `IP_WORKERS` | `4` | 单个域名内同时测速的候选 IP 数；总并发约 WORKERS×IP_WORKERS（默认 32） |
| `PORT` | `26110` | HTTP 端口 |
| `CF_RESULT` | `/data/cf/result.csv` | cfst 结果文件 |
| `CF_TOP` | `5` | 取前几个优选 IP 做复核 |
| `CF_MAX_AGE` | `48` | 结果超过多少小时视为过期，回退 DoH |
| `CF_RESULT6` | `/data/cf/result6.csv` | cfst IPv6 结果文件 |
| `CF_IPV6` | `1` | CF 域名同时写 AAAA 优选规则，`0` 只写 A |
| `MAX_LATENCY` | `800` | 最快 IP 延迟超过多少 ms 不写入规则（走默认解析），`0` 不限制 |

**cfst**
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `03:30,18:30` | 每天运行时间，逗号分隔多个，建议早于 my-hosts |
| `CFST_IPV6` | `1` | 测完 IPv4 后再测 IPv6（需宿主机有 IPv6），`0` 关闭 |
| `CFST_ARGS` | `-dn 5 -dt 5 -t 2 -tl 200 -sl 1` | 传给 CloudflareST 的参数；默认测速地址失效时加 `-url https://你的测速地址` |

## 注意
- 必须部署在与 ADGH 相同的网络（家里/局域网），不要放海外服务器。
- 容器自身 DNS 不要走 ADGH 的这份规则。
- cfst 测速会短时间占满带宽，默认放在凌晨。
- 只对开启了 Cloudflare 代理（橙色云朵）的站点有效。
- 对 SNI 阻断无效，此时仍需代理。
