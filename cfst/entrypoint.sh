#!/bin/sh
# 启动时跑一次，之后在 RUN_AT 的每个时间点运行（逗号分隔，如 03:30,18:30）
# IPv4 结果 -> $OUT_DIR/result.csv；CFST_IPV6=1 时 IPv6 结果 -> $OUT_DIR/result6.csv（原子写入）
mkdir -p "$OUT_DIR"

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

next_ts() {  # 计算 RUN_AT 中最近的下一个时间点
  now=$(date +%s); best=0
  for t in $(echo "$RUN_AT" | tr ',' ' '); do
    ts=$(date -d "$(date +%F) $t" +%s 2>/dev/null) || { echo "忽略无效时间: $t" >&2; continue; }
    [ "$ts" -le "$now" ] && ts=$((ts + 86400))
    if [ "$best" -eq 0 ] || [ "$ts" -lt "$best" ]; then best=$ts; fi
  done
  [ "$best" -eq 0 ] && best=$((now + 86400))
  echo "$best"
}

while true; do
  run
  next=$(next_ts)
  echo "$(date '+%F %T') 下次运行: $(date -d "@$next" '+%F %T')"
  sleep $((next - $(date +%s)))
done
