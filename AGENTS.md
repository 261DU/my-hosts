# AGENTS.md — my-hosts

AI 助手接手本项目前请先读本文件。

## 项目简介
my-hosts 是一个 Docker 服务。它每天检测一次 GitHub、Steam、TMDB 等域名的可用 IP，挑出最快的那个，生成 AdGuard Home（ADGH）可订阅的规则，并通过 HTTP 提供订阅地址。

- 仓库：GitHub `261du/my-hosts`
- 镜像：`ghcr.io/261du/my-hosts:latest` 和 `ghcr.io/261du/my-hosts-cfst:latest`，推送到 main 后由 GitHub Actions（matrix）构建，支持 amd64 和 arm64
- 同时推送到 Docker Hub：`261du/my-hosts`、`261du/my-hosts-cfst`（需仓库 Secrets `DOCKERHUB_USERNAME`、`DOCKERHUB_TOKEN`）。compose 默认从 Docker Hub 拉取，ghcr 作备用。
- 端口：**26110**（容器内外相同）
- 本地路径：`D:\ai\my-hosts`

## 文件结构
```
app.py                       主程序（只用 Python 标准库，无第三方依赖）
domains.txt                  需要优选的域名，一行一个，# 为注释；[cloudflare] 之后为 CF 优选组
Dockerfile                   python:3.12-alpine 镜像
cfst/Dockerfile              sidecar：下载 XIU2 官方 CloudflareST 二进制（CFST_VERSION 参数，按 TARGETARCH 选架构）
cfst/entrypoint.sh           sidecar 调度：启动跑一次、每天 RUN_AT 跑，结果原子写入 /data/result.csv
docker-compose.yml           部署配置，直接拉取 ghcr 镜像，不在本地构建
.github/workflows/docker.yml 构建并推送镜像到 ghcr
.gitattributes               统一使用 LF 换行，不要改
README.md                    给用户看的说明
```

## 工作流程（app.py）
1. `candidates()`：通过 4 个 DoH（阿里、腾讯 doh.pub、Cloudflare、Google）和系统 DNS 收集 A 记录作为候选 IP。
2. `tls_latency()`：对每个候选 IP 做 TCP+TLS 握手并校验证书（`server_hostname=域名`），用来过滤被污染的 IP。首次失败即放弃；先测 2 次，相差 30% 以内取平均，否则补第 3 次取中位数。DoH 并发查询，候选 IP 并发测速。
3. `best_ip()`：选出延迟最低的 IP。8 个线程并发处理。
4. `run()`：生成 `/data/hosts.txt`（hosts 格式）和 `/data/adguard.txt`（`||domain^$dnsrewrite=NOERROR;A;ip`）。先写到 `.tmp` 文件，再用 `os.replace` 原子替换。
5. `scheduler()`：容器启动时立即运行一次，之后在 `RUN_AT` 的各个时间点运行；等待期间每 `CF_WATCH` 秒检查 cfst 结果，更新后提前重跑。
   - 每次结果保存到 `/data/state.json`（`域名|A` / `域名|AAAA` → ip、lat、ts），下次用于防抖切换（`pick()`）和失败兜底。
6. 主线程用 `ThreadingHTTPServer` 静态提供 `/data` 目录。
7. CF 分支：`parse_domains()` 把 `[cloudflare]` 后的域名分到 CF 组；`load_cf_ips()` 读 `CF_RESULT`（cfst 已按速度排序，取第一列 IPv4 前 `CF_TOP` 个，超过 `CF_MAX_AGE` 小时视为过期）；`best_cf_ip()` 用这些 IP 做 TLS 复核选最快，全部失败或无结果时回退 `best_ip()`。
8. cfst sidecar 与 my-hosts 通过共享目录 `./data/cf` 交换数据，两者互不依赖；cfst 失败时保留上次的 result.csv。

## 环境变量
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `04:00,19:00` | 每天的运行时间，逗号分隔多个，按 `TZ` 解析 |
| `KEEP_DAYS` | `3` | 测速失败 / 超过 MAX_LATENCY 时沿用 state.json 中上次 IP 的最长天数 |
| `SWITCH_RATIO` | `0.8` | 旧 IP 会加入候选重测；新 IP 延迟 < 旧 × 此值才切换 |
| `CF_WATCH` | `300` | 秒；cfst 结果 mtime 变化且有 CF 域名时提前重跑，0 关闭 |
| `TZ` | `Asia/Shanghai` | 时区 |
| `PORT` | `26110` | HTTP 端口 |
| `TIMEOUT` | `3` | 连接超时（秒） |
| `WORKERS` | `8` | 同时测速的域名数 |
| `IP_WORKERS` | `4` | 单个域名内同时测速的候选 IP 数；总并发约 WORKERS×IP_WORKERS（默认 32） |
| `DATA_DIR` | `/data` | 输出目录 |
| `DOMAINS_FILE` | `/config/domains.txt` | 自定义域名列表；不存在、是目录或为空时回退到镜像内 `/app/domains.txt` |
| `CF_RESULT` | `/data/cf/result.csv` | cfst 结果文件 |
| `CF_TOP` | `5` | 取前几个优选 IP 复核 |
| `CF_MAX_AGE` | `48` | 结果过期时间（小时） |
| `CF_RESULT6` | `/data/cf/result6.csv` | cfst IPv6 结果 |
| `CF_IPV6` | `1` | CF 域名同时优选 IPv6 并写 AAAA；无结果或复核失败时只写 A |
| `MAX_LATENCY` | `800` | 最快 IP 的 TLS 延迟（ms）超过此值不写入规则，走默认解析；`0` 为不限制 |

cfst 容器：`RUN_AT`（默认 `03:30`）、`CFST_ARGS`（默认 `-dn 5 -dt 5 -t 2 -tl 200 -sl 1`）、`OUT_DIR`（默认 `/data`）。升级 CloudflareST 改 `cfst/Dockerfile` 里的 `CFST_VERSION`。

## 约定
- 保持零第三方依赖，只用 Python 标准库。
- Cloudflare 扫描交给 cfst sidecar，不要在 app.py 里重写扫描；app.py 只做读取、复核和兜底。
- 改端口时要同步改 `app.py`、`Dockerfile`、`docker-compose.yml`、`README.md` 这四处。
- 名称统一用 `my-hosts`（容器名、镜像名、规则标题）。镜像名取自仓库名，所以 GitHub 仓库名必须是 `my-hosts`。
- `data/` 目录已加入 `.gitignore`，不要提交。
- compose 默认 `network_mode: host`，不写 `ports`。
- 不要把单个文件挂载到镜像里已有的文件路径（宿主机缺文件时 Docker 会建空目录导致启动失败），自定义配置统一挂 `./config:/config` 目录。
- 用户用 GitHub Desktop 提交和推送。改完代码后提醒用户 Commit 并 Push，推送后才会触发镜像构建。
- 每次改完都要给出一份可直接粘贴到 GitHub Desktop 的提交信息：Summary 一行（Conventional Commits 风格，如 `fix: ...`），Description 列出改动要点。
- 部署机必须和 ADGH 在同一个网络，测速结果才有意义；容器自身的 DNS 不能走本规则。

## 已知局限 / 待办
- 普通域名只测 IPv4；CF 域名支持 IPv4 + IPv6 双栈优选（cfst 分两次测，`CFST_IPV6`）。
- 对 SNI 阻断无效。
- 没有通知和状态页（可以加）。
- 还没有在真实环境里实测过构建和运行。
