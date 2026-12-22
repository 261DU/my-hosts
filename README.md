# my-hosts

每天自动测速 GitHub / Steam / TMDB 等域名的最快可用 IP，并支持 Cloudflare 站点 IPv4 + IPv6 双栈优选，生成 AdGuard Home 可订阅的规则。

## 原理
1. 普通域名：用多个 DoH（阿里、腾讯、Cloudflare、Google，并发查询）收集候选 IP
2. Cloudflare 域名：由 `cfst` 容器（[CloudflareSpeedTest](https://github.com/XIU2/CloudflareSpeedTest)）每天分别测 IPv4 / IPv6，输出 `data/cf/result.csv`、`data/cf/result6.csv`，my-hosts 取前几名复核
3. 对每个 IP 做 TCP+TLS 握手并校验证书（过滤污染 / 不可用 IP）；候选 IP 并发测速，首次失败即放弃，2 次结果接近取平均，否则补测一次取中位数
4. 新旧 IP 比较：旧 IP 会重新加入候选，只有新 IP 明显更快（见 `SWITCH_RATIO`）才切换，减少规则抖动；测速全部失败时按 `KEEP_DAYS` 沿用上次结果
5. 生成 `hosts.txt` 和 `adguard.txt`（`$dnsrewrite` 格式），对外只开放这两个文件（HTTP，仓库 Compose 监听所有 IPv4 网卡）

## 部署
```bash
docker compose pull
docker compose up -d
docker logs -f my-hosts-cfst   # 看 CF 优选
docker logs -f my-hosts
curl http://127.0.0.1:26110/adguard.txt
```

> 内置列表的 Cloudflare 分组为空，配套 Compose 下 cfst 会暂停测速。启用该分组后，处于暂停状态的 cfst 会在 60 秒内开始测速，耗时几分钟；my-hosts 可能先于它完成，此时 CF 域名先用 DoH 结果，检测到 cfst 结果更新后（默认每 5 分钟检查）会自动重新生成规则。

## AdGuard Home 订阅
过滤器 → DNS 黑名单 → 添加黑名单 → 自定义列表：

- `http://<宿主机IP>:26110/adguard.txt`（推荐）
- 或 `http://<宿主机IP>:26110/hosts.txt`

仓库 Compose 使用 `network_mode: host` 和 `BIND=0.0.0.0`，方便局域网订阅。请用防火墙将 26110 端口限制在可信网络内。仅供宿主机本机访问时可改为 `127.0.0.1`。`hosts.txt`、`adguard.txt` 之外的路径（包括 `state.json`、`cf/` 子目录）一律返回 404，不会对外泄露。

## 自定义域名
新建 `config/domains.txt`（格式同仓库里的 `domains.txt`），然后 `docker restart my-hosts`；没有这个文件时使用镜像自带列表。

`[cloudflare]` 之后的域名走 CF 优选：
```
github.com
[cloudflare]
example.com
```
同一个域名只能属于一个分组，重复出现时以第一次为准，并在日志里提示。

## 配置
**my-hosts**
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `04:00,19:00` | 每天运行时间，逗号分隔多个（启动时也会立即跑一次，无效时间跳过，全部无效时使用 04:00） |
| `BIND` | `127.0.0.1` | 镜像默认值，Compose 覆盖为 `0.0.0.0`，留空或 `0.0.0.0` 监听所有网卡 |
| `TIMEOUT` | `3` | 单次连接超时（秒） |
| `WORKERS` | `8` | 同时测速的域名数 |
| `IP_WORKERS` | `4` | 单个域名内同时测速的候选 IP 数；总并发约 WORKERS×IP_WORKERS |
| `PORT` | `26110` | HTTP 端口 |
| `MAX_LATENCY` | `800` | 最快 IP 延迟超过多少 ms 不写入规则（走默认解析），`0` 不限制 |
| `MAX_LATENCY_MAP` | 空 | 按域名单独设上限，如 `a.com=1500,b.com=1200`，优先于 `MAX_LATENCY` |
| `KEEP_DAYS` | `3` | 测速失败或超过延迟上限时，沿用上次 IP 的最长天数，`0` 不沿用 |
| `SWITCH_RATIO` | `0.8` | 旧 IP 在延迟上限内时，新 IP 延迟低于旧 IP × 此值才切换，`1` 为总是选最快 |
| `HEALTH_MAX_AGE` | `26` | 输出文件允许的最大年龄（小时），0 关闭时效检查。建议大于两次运行的最长间隔 |
| `CF_MODE_FILE` | 空 | Compose 设置为 `/data/cf/mode`，根据实际域名分组写入 on 或 off |
| `CF_WATCH` | `300` | 每隔多少秒检查 cfst 结果，更新后自动重新生成规则，`0` 关闭 |
| `CF_RESULT` / `CF_RESULT6` | `/data/cf/result.csv` / `result6.csv` | cfst 结果文件 |
| `CF_IPV6` | `1` | CF 域名同时写 AAAA 优选规则，`0` 只写 A |
| `CF_TOP` | `5` | 取前几个优选 IP 做复核 |
| `CF_MAX_AGE` | `48` | 结果超过多少小时视为过期，回退 DoH |

**cfst**
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `03:30,18:30` | 每天运行时间，逗号分隔多个，建议早于 my-hosts |
| `CF_AUTO` | 关闭 | Compose 设为 1，按共享目录里的 mode 文件暂停或恢复测速。首次等待文件最多 60 秒，超时则照常测速 |
| `CFST_IPV6` | `1` | 测完 IPv4 后再测 IPv6（需宿主机有 IPv6），`0` 关闭 |
| `CFST_ARGS` | `-dn 5 -dt 5 -t 2 -tl 200 -sl 1` | 传给 CloudflareST 的参数；默认测速地址失效时加 `-url https://你的测速地址` |

## 镜像与版本
每次推送会同时打两个标签：`latest` 和 `日期-commit短哈希`（如 `20261222-a1b2c3d`）。需要回退时把 compose 里的 `:latest` 改成具体版本标签再 `docker compose up -d`。构建前会运行离线单元测试和 Shell 语法检查。只有 `app.py`、`test_app.py`、`domains.txt`、`Dockerfile`、`cfst/**` 或工作流本身变化时才会触发构建，改 README / AGENTS.md 不会。

## 健康检查
my-hosts 检查本机 HTTP、规则数量和三个输出文件的更新时间。沿用的旧 IP 也计入规则数量。cfst 暂停时视为健康，启用时检查 IPv4 结果是否在 48 小时内更新过。

```bash
docker exec my-hosts python /app/app.py --status
```

命令显示每条记录的 IP、延迟（毫秒）和上次成功测速时间。规则缺失、为空或过期时返回非零退出码。状态仅在容器内查看。

从旧版本升级时请同步更新 Compose 中的 `CF_AUTO` 和 `CF_MODE_FILE`，再拉取镜像并重建容器。

## 注意
- 必须部署在与 ADGH 相同的网络（家里/局域网），不要放海外服务器。
- 容器自身 DNS 不要走 ADGH 的这份规则。
- cfst 测速会短时间占满带宽，默认放在凌晨和晚高峰前。
- 只对开启了 Cloudflare 代理（橙色云朵）的站点有效。
- 对 SNI 阻断无效，此时仍需使用代理工具。
