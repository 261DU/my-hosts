#!/bin/sh
# 启动时跑一次，之后在 RUN_AT 的每个时间点运行（逗号分隔，如 03:30,18:30）
# IPv4 结果 -> $OUT_DIR/result.csv；CFST_IPV6=1 时 IPv6 结果 -> $OUT_DIR/result6.csv（原子写入）
# 注意：date 用的是 coreutils 版本（支持 -d），而不是 busybox 自带的 date。
mkdir -p "$OUT_DIR"
echo "date 版本检查: $(date --version 2>&1 | head -n1)"

test_once() {  # $1=IP 段文件 $2=输出文件 $3=标签
  echo "$(date '+%F %T') 开始 $3 测速: $CFST_ARGS"
  # shellcheck disable=SC2086
  if ./cfst -f "$1" -o "$2.tmp" $CFST_ARGS -p 0 && [ -s "$2.tmp" ]; then
    mv -f "$2.tmp" "$2"
    echo "$(date '+%F %T') $3 完成，前几名:"
    head -n 6 "$2"
  else
    rm -f "$2.tmp"
    echo "$(date '+%F %T') $3 测速失败，保留上次结果"
  fi
}

run() {
  test_once ./ip.txt "$OUT_DIR/result.csv" IPv4
  if [ "$CFST_IPV6" = "1" ]; then
    if [ -f ./ipv6.txt ]; then
      test_once ./ipv6.txt "$OUT_DIR/result6.csv" IPv6
    else
      echo "$(date '+%F %T') 未找到 ipv6.txt，跳过 IPv6"
    fi
  fi
}

# 计算 RUN_AT 中最近的下一个时间点（epoch 秒）。date -d 不可用时整体回退到 +86400。
next_ts() {
  now=$(date +%s)
  best=0
  today=$(date +%F)
  for t in $(echo "$RUN_AT" | tr ',' ' '); do
    ts=$(date -d "$today $t" +%s 2>/dev/null)
    if [ -z "$ts" ]; then
      echo "忽略无效或不受支持的时间: $t" >&2
      continue
    fi
    [ "$ts" -le "$now" ] && ts=$((ts + 86400))
    if [ "$best" -eq 0 ] || [ "$ts" -lt "$best" ]; then best=$ts; fi
  done
  if [ "$best" -eq 0 ]; then
    echo "RUN_AT 解析全部失败，回退为 24 小时后重跑" >&2
    best=$((now + 86400))
  fi
  echo "$best"
}

# 仅在配套 Compose 中开启联动，独立运行时沿用原有调度。
if [ "$CF_AUTO" = "1" ]; then
  # 首次启动等待主服务加载配置，兼容尚未升级的主服务。
  attempts=0
  while [ ! -f "$OUT_DIR/mode" ] && [ "$attempts" -lt 12 ]; do
    sleep 5
    attempts=$((attempts + 1))
  done
fi

while true; do
  if [ "$CF_AUTO" = "1" ] && [ "$(cat "$OUT_DIR/mode" 2>/dev/null)" = off ]; then
    echo "Cloudflare 分组为空，暂停测速"
    while [ "$(cat "$OUT_DIR/mode" 2>/dev/null)" = off ]; do
      sleep 60
    done
  fi
  run
  next=$(next_ts)
  now=$(date +%s)
  wait=$((next - now))
  [ "$wait" -lt 60 ] && wait=60  # next_ts 解析失败等异常情况下的最小等待，避免忙循环
  echo "$(date '+%F %T') 下次运行: $(date -d "@$next" '+%F %T' 2>/dev/null || echo "+${wait}s 后")"
  sleep "$wait"
done
