# my-hosts

每天自动测速 GitHub / Steam / TMDB 等域名的最快可用 IP，生成 AdGuard Home 可订阅的规则。

## 原理
1. 用多个 DoH（阿里、腾讯、Cloudflare、Google）收集候选 IP
2. 对每个 IP 做 TCP+TLS 握手并校验证书（过滤污染 IP），取 3 次中位数
3. 生成 `hosts.txt` 和 `adguard.txt`（`$dnsrewrite` 格式），通过 HTTP 26110 端口提供

## 部署
```bash
docker compose up -d --build
docker logs -f my-hosts
curl http://<机器IP>:26110/adguard.txt
```

## AdGuard Home 订阅
过滤器 → DNS 黑名单 → 添加黑名单 → 自定义列表：

- `http://<机器IP>:26110/adguard.txt`（推荐）
- 或 `http://<机器IP>:26110/hosts.txt`

同一 Docker 网络下可用 `http://my-hosts:26110/adguard.txt`。

## 配置
| 变量 | 默认 | 说明 |
|---|---|---|
| `RUN_AT` | `04:00` | 每天运行时间（启动时也会立即跑一次） |
| `TIMEOUT` | `3` | 单次连接超时（秒） |
| `PORT` | `26110` | HTTP 端口 |

增加域名：新建 `config/domains.txt`（格式同仓库里的 `domains.txt`），然后 `docker restart my-hosts`；没有这个文件时使用镜像自带列表。

compose 默认使用 `network_mode: host`，26110 直接监听在宿主机，端口冲突时用 `PORT` 环境变量修改。

## 注意
- 必须部署在与 ADGH 相同的网络（家里/局域网），不要放海外服务器。
- 容器自身 DNS 不要走 ADGH 的这份规则。
- 对 SNI 阻断无效，此时仍需代理。
