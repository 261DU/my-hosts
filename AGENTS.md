# AGENTS.md — my-hosts

AI 助手接手本项目前请先读本文件。

## 项目简介
my-hosts 是一个 Docker 服务。它默认每天检测两次 GitHub、Steam、TMDB 等域名的可用 IP，挑出最快的那个，并对 `[cloudflare]` 分组里的域名做 IPv4 + IPv6 双栈优选，生成 AdGuard Home（ADGH）可订阅的规则，并通过 HTTP 提供订阅地址。

- 仓库：GitHub `261du/my-hosts`
- 镜像：`ghcr.io/261du/my-hosts:latest`、`ghcr.io/261du/my-hosts-cfst:latest`，推送到 main 后由 GitHub Actions（matrix）构建，支持 amd64 和 arm64
- 同时推送到 Docker Hub：`261du/my-hosts`、`261du/my-hosts-cfst`（需仓库 Secrets `DOCKERHUB_USERNAME`、`DOCKERHUB_TOKEN`）。compose 默认从 Docker Hub 拉取，ghcr 作备用。
- 每次构建同时打 `latest` 和 `YYYYMMDD-<短sha>` 两个标签，便于回退。
- 端口：**26110**，镜像默认监听 `127.0.0.1`，仓库 Compose 按用户需求设置 `BIND=0.0.0.0`，请保留
- 本地路径：`D:\ai\my-hosts`

## 文件结构
```
app.py                       主程序（只用 Python 标准库，无第三方依赖）
domains.txt                  需要优选的域名，一行一个，# 为注释；[cloudflare] 之后为 CF 优选组
Dockerfile                   python:3.12-alpine 镜像，含 HEALTHCHECK
cfst/Dockerfile              sidecar：下载 XIU2 官方 CloudflareST 二进制（CFST_VERSION 参数，按 TARGETARCH 选架构），含 HEALTHCHECK
cfst/entrypoint.sh           sidecar 调度：启动跑一次、RUN_AT 的每个时间点跑，结果原子写入 result.csv / result6.csv
docker-compose.yml           部署配置，直接拉取 Docker Hub 镜像，不在本地构建
.github/workflows/docker.yml 构建并推送镜像到 ghcr + Docker Hub；仅 app.py/test_app.py/domains.txt/Dockerfile/cfst/**/工作流本身变化才触发
.gitattributes               统一使用 LF 换行，不要改
README.md                    给用户看的说明
```

## 工作流程（app.py）
1. `candidates()`：并发查询 4 个 DoH（阿里、腾讯 doh.pub、Cloudflare、Google）和系统 DNS，收集 A 记录作为候选 IP；GitHub 静态资源域名固定附加 Fastly 185.199.108-111.133。
2. `tls_latency()` / `score_ips()`：候选 IP 并发做 TLS 握手并校验证书过滤污染 IP；首次失败即放弃，2 次结果相差 ≤30% 取平均，否则补第 3 次取中位数。
3. `pick()`：选出最终 IP；旧 IP 会重新加入候选一起比较，只有新 IP 快于旧 IP × `SWITCH_RATIO` 才切换；延迟上限按 `MAX_LATENCY_MAP` 逐域名覆盖 `MAX_LATENCY`；全部失败时在 `KEEP_DAYS` 内沿用 `state.json` 里的上次结果。
4. `run()`：生成 `/data/hosts.txt`（hosts 格式）、`/data/adguard.txt`（A/AAAA `$dnsrewrite`）与 `/data/state.json`（供下次 `pick()` 使用）。先写 `.tmp` 文件，再用 `os.replace` 原子替换。
5. `scheduler()`：容器启动时立即运行一次，之后在 `RUN_AT` 的各个时间点运行；等待期间每 `CF_WATCH` 秒检查 cfst 结果 mtime，变化且存在 CF 域名时提前重跑。
6. CF 分支：`parse_domains()` 把 `[cloudflare]` 后的域名分到 CF 组（同一域名重复出现时以先出现的分组为准，并打印 `[warn]`）；`load_cf_ips()` 读 `CF_RESULT` / `CF_RESULT6`（取第一列指定协议 IP 前 `CF_TOP` 个，超过 `CF_MAX_AGE` 小时视为过期）；`best_cf_ip()` / `best_cf_ip6()` 做 TLS 复核选最快，全部失败时 IPv4 回退 `best_ip()`，IPv6 不写 AAAA。
7. cfst sidecar 与 my-hosts 通过共享目录 `./data/cf` 交换数据，两者互不依赖；cfst 失败时保留上次的 result.csv / result6.csv。
8. `PublicOnlyHandler`：HTTP 层只放行 `hosts.txt`、`adguard.txt`，其余路径（`state.json`、`cf/` 子目录、目录列表）一律 404。

## 环境变量
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `04:00,19:00` | 每天的运行时间，逗号分隔多个，按 `TZ` 解析 |
| `BIND` | `127.0.0.1` | HTTP 监听地址 |
| `TZ` | `Asia/Shanghai` | 时区；启动时会打印 `time.tzname` 和当前本地时间，便于核实时区是否生效 |
| `PORT` | `26110` | HTTP 端口 |
| `TIMEOUT` | `3` | 连接超时（秒） |
| `WORKERS` | `8` | 同时测速的域名数 |
| `IP_WORKERS` | `4` | 单个域名内同时测速的候选 IP 数；总并发约 WORKERS×IP_WORKERS（默认 32） |
| `MAX_LATENCY` | `800` | 最快 IP 的 TLS 延迟（ms）超过此值不写入规则；`0` 为不限制 |
| `MAX_LATENCY_MAP` | 空 | 逗号分隔的 `域名=ms` 列表，按域名覆盖 `MAX_LATENCY` |
| `KEEP_DAYS` | `3` | 测速失败 / 超过延迟上限时沿用 state.json 中上次 IP 的最长天数 |
| `SWITCH_RATIO` | `0.8` | 旧 IP 会加入候选重测；新 IP 延迟 < 旧 × 此值才切换 |
| `CF_WATCH` | `300` | 秒；cfst 结果 mtime 变化且有 CF 域名时提前重跑，0 关闭 |
| `DATA_DIR` | `/data` | 输出目录 |
| `DOMAINS_FILE` | `/config/domains.txt` | 自定义域名列表；不存在、是目录或为空时回退到镜像内 `/app/domains.txt` |
| `CF_RESULT` | `/data/cf/result.csv` | cfst 结果文件 |
| `CF_RESULT6` | `/data/cf/result6.csv` | cfst IPv6 结果 |
| `CF_IPV6` | `1` | CF 域名同时优选 IPv6 并写 AAAA；无结果或复核失败时只写 A |
| `CF_TOP` | `5` | 取前几个优选 IP 复核 |
| `CF_MAX_AGE` | `48` | 结果过期时间（小时） |

cfst 容器：`RUN_AT`（默认 `03:30,18:30`）、`CFST_ARGS`（默认 `-dn 5 -dt 5 -t 2 -tl 200 -sl 1`）、`CFST_IPV6`（默认 `1`）、`OUT_DIR`（默认 `/data`）。升级 CloudflareST 改 `cfst/Dockerfile` 里的 `CFST_VERSION`。

## 约定
- 保持零第三方依赖，只用 Python 标准库（根镜像另装了 `curl` 仅用于 HEALTHCHECK）。
- Cloudflare 扫描交给 cfst sidecar，不要在 app.py 里重写扫描；app.py 只做读取、复核和兜底。
- 改端口时要同步改 `app.py`、`Dockerfile`、`docker-compose.yml`、`README.md` 这四处。
- 名称统一用 `my-hosts`（容器名、镜像名、规则标题）。镜像名取自仓库名，所以 GitHub 仓库名必须是 `my-hosts`。
- `data/` 目录已加入 `.gitignore`，不要提交。
- compose 默认 `network_mode: host`，不写 `ports`；对外只暴露 `BIND:PORT` 且 HTTP 层只放行 `hosts.txt`/`adguard.txt`，新增输出文件前要先确认是否需要加入 `PUBLIC_FILES` 的公开白名单。
- 不要把单个文件挂载到镜像里已有的文件路径（宿主机缺文件时 Docker 会建目录导致启动失败），自定义配置统一挂 `./config:/config` 目录。
- `cfst/entrypoint.sh` 依赖 GNU 风格的 `date -d`；Alpine 自带的 busybox date 不支持，必须确保 `coreutils` 的 `date` 生效，`cfst/Dockerfile` 构建期已加自检（`date -d ... +%s`），镜像改动后不要去掉这一步。
- 镜像构建每次打 `latest` 和 `YYYYMMDD-<短sha>` 两个标签；只在 `app.py`/`test_app.py`/`domains.txt`/`Dockerfile`/`cfst/**`/工作流本身变化时触发，避免改文档也重新构建镜像。
- 两个容器都配了 `logging.max-size`/`max-file` 和 `HEALTHCHECK`；新增服务时也要带上，避免日志无限增长、异常退出发现不及时。
- 用户用 GitHub Desktop 提交和推送。改完代码后提醒用户 Commit 并 Push，推送后才会触发镜像构建。
- 每次改完都要给出一份可直接粘贴到 GitHub Desktop 的提交信息：Summary 一行（Conventional Commits 风格，如 `fix: ...`），Description 列出改动要点。
- 部署机必须和 ADGH 在同一个网络，测速结果才有意义；容器自身的 DNS 不能走本规则。
- 项目文档（README、本文件、代码注释）不要使用"翻墙"等规避审查/VPN 相关措辞，改用"代理"等中性说法。

## 验证和联动
- 构建前执行 `python -m unittest -v` 和 `sh -n cfst/entrypoint.sh`。
- 配套 Compose 开启 `CF_AUTO=1`，主服务按实际分组写 `CF_MODE_FILE=/data/cf/mode`，off 时 cfst 暂停且健康检查放行。
- `HEALTH_MAX_AGE` 默认 26 小时，主服务检查输出时效、非空状态与 HTTP。

## 已知局限 / 待办
- 普通域名只测 IPv4；CF 域名支持 IPv4 + IPv6 双栈优选（cfst 分两次测，`CFST_IPV6`）。
- 对 SNI 阻断无效。
- 不支持通配符域名（如 `*.example.com`），需手动列出每个子域名。
- 容器内用 `python /app/app.py --status` 查看延迟，HTTP 不公开状态页。
- cfst 压缩包里是否包含 `ipv6.txt`、可执行文件具体名称，仍以构建日志中的"压缩包内容"为准，没有脱离 CI 单独验证过。
- 还没有在真实环境里完整验证过本次改动（HTTP 404 白名单、健康检查、版本标签、cfst 的 date 自检等）。
