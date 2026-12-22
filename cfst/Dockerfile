FROM alpine:3.20
ARG CFST_VERSION=v2.3.5
ARG TARGETARCH
RUN apk add --no-cache tzdata ca-certificates coreutils curl \
 && curl -fsSL -o /tmp/cfst.tar.gz \
    "https://github.com/XIU2/CloudflareSpeedTest/releases/download/${CFST_VERSION}/cfst_linux_${TARGETARCH}.tar.gz" \
 && mkdir -p /tmp/x /opt/cfst && tar -xzf /tmp/cfst.tar.gz -C /tmp/x \
 && echo "压缩包内容:" && find /tmp/x \
 && BIN=$(find /tmp/x -type f \( -iname 'cfst' -o -iname 'CloudflareST' \) | head -n1) \
 && [ -n "$BIN" ] || { echo "未找到 cfst 可执行文件"; exit 1; } \
 && cp "$BIN" /opt/cfst/cfst && chmod +x /opt/cfst/cfst \
 && IPF=$(find /tmp/x -type f -name 'ip.txt' | head -n1) \
 && [ -n "$IPF" ] && cp "$IPF" /opt/cfst/ip.txt \
 && IP6F=$(find /tmp/x -type f -name 'ipv6.txt' | head -n1) \
 && { [ -z "$IP6F" ] || cp "$IP6F" /opt/cfst/ipv6.txt; } \
 && rm -rf /tmp/x /tmp/cfst.tar.gz && apk del curl
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh \
 # 确认 coreutils 的 date 支持 -d（GNU 语法）；镜像里 busybox 的 date 不支持，构建期直接失败比运行时死循环更早暴露问题
 && date -d "2000-01-01 00:00" +%s >/dev/null
ENV TZ=Asia/Shanghai RUN_AT=03:30,18:30 CFST_ARGS="-dn 5 -dt 5 -t 2 -tl 200 -sl 1" CFST_IPV6=1 OUT_DIR=/data
WORKDIR /opt/cfst
HEALTHCHECK --interval=1h --timeout=10s --start-period=2m --retries=3 \
  CMD if [ "$CF_AUTO" = "1" ] && [ "$(cat "$OUT_DIR/mode" 2>/dev/null)" = off ]; then exit 0; fi; \
      [ -f "$OUT_DIR/result.csv" ] && find "$OUT_DIR/result.csv" -mmin -2880 | grep -q . || exit 1
ENTRYPOINT ["/entrypoint.sh"]
