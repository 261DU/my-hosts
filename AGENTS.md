# AGENTS.md — my-hosts

AI 助手接手本项目前请先读本文件。

## 项目简介
my-hosts 是一个 Docker 服务。它每天检测一次 GitHub、Steam、TMDB 等域名的可用 IP，挑出最快的那个，生成 AdGuard Home（ADGH）可订阅的规则，并通过 HTTP 提供订阅地址。

- 仓库：GitHub `261du/my-hosts`
- 镜像：`ghcr.io/261du/my-hosts:latest`，推送到 main 后由 GitHub Actions 构建，支持 amd64 和 arm64
- 端口：**26110**（容器内外相同）
- 本地路径：`D:\ai\my-hosts`

## 文件结构
```
app.py                       主程序（只用 Python 标准库，无第三方依赖）
domains.txt                  需要优选的域名，一行一个，# 开头为注释
Dockerfile                   python:3.12-alpine 镜像
docker-compose.yml           部署配置，直接拉取 ghcr 镜像，不在本地构建
.github/workflows/docker.yml 构建并推送镜像到 ghcr
.gitattributes               统一使用 LF 换行，不要改
README.md                    给用户看的说明
```

## 工作流程（app.py）
1. `candidates()`：通过 4 个 DoH（阿里、腾讯 doh.pub、Cloudflare、Google）和系统 DNS 收集 A 记录作为候选 IP。
2. `tls_latency()`：对每个候选 IP 做 3 次 TCP+TLS 握手并校验证书（`server_hostname=域名`），用来过滤被污染的 IP。至少成功 2 次才取中位数。
3. `best_ip()`：选出延迟最低的 IP。8 个线程并发处理。
4. `run()`：生成 `/data/hosts.txt`（hosts 格式）和 `/data/adguard.txt`（`||domain^$dnsrewrite=NOERROR;A;ip`）。先写到 `.tmp` 文件，再用 `os.replace` 原子替换。
5. `scheduler()`：容器启动时立即运行一次，之后每天在 `RUN_AT` 指定的时间运行。
6. 主线程用 `ThreadingHTTPServer` 静态提供 `/data` 目录。

## 环境变量
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `04:00` | 每天的运行时间，按 `TZ` 解析 |
| `TZ` | `Asia/Shanghai` | 时区 |
| `PORT` | `26110` | HTTP 端口 |
| `TIMEOUT` | `3` | 连接超时（秒） |
| `DATA_DIR` | `/data` | 输出目录 |
| `DOMAINS_FILE` | `/config/domains.txt` | 自定义域名列表；不存在、是目录或为空时回退到镜像内 `/app/domains.txt` |

## 约定
- 保持零第三方依赖，只用 Python 标准库。
- 改端口时要同步改 `app.py`、`Dockerfile`、`docker-compose.yml`、`README.md` 这四处。
- 名称统一用 `my-hosts`（容器名、镜像名、规则标题）。镜像名取自仓库名，所以 GitHub 仓库名必须是 `my-hosts`。
- `data/` 目录已加入 `.gitignore`，不要提交。
- compose 默认 `network_mode: host`，不写 `ports`。
- 不要把单个文件挂载到镜像里已有的文件路径（宿主机缺文件时 Docker 会建空目录导致启动失败），自定义配置统一挂 `./config:/config` 目录。
- 用户用 GitHub Desktop 提交和推送。改完代码后提醒用户 Commit 并 Push，推送后才会触发镜像构建。
- 每次改完都要给出一份可直接粘贴到 GitHub Desktop 的提交信息：Summary 一行（Conventional Commits 风格，如 `fix: ...`），Description 列出改动要点。
- 部署机必须和 ADGH 在同一个网络，测速结果才有意义；容器自身的 DNS 不能走本规则。

## 已知局限 / 待办
- 只测 IPv4，不处理 AAAA（可以加 IPv6 支持）。
- 对 SNI 阻断无效。
- 没有通知和状态页（可以加）。
- 还没有在真实环境里实测过构建和运行。
