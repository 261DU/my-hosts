#!/bin/sh
# 启动时跑一次，之后每天 RUN_AT 运行；结果原子写入 $OUT_DIR/result.csv
mkdir -p "$OUT_DIR"

run() {
  echo "$(date '+%F %T') 开始 Cloudflare 优选测速: $CFST_ARGS"
  # shellcheck disable=SC2086
  if ./cfst -f ./ip.txt -o "$OUT_DIR/result.csv.tmp" $CFST_ARGS -p 0 \
     && [ -s "$OUT_DIR/result.csv.tmp" ]; then
    mv -f "$OUT_DIR/result.csv.tmp" "$OUT_DIR/result.csv"
    echo "$(date '+%F %T') 完成，前几名:"
    head -n 6 "$OUT_DIR/result.csv"
  else
    rm -f "$OUT_DIR/result.csv.tmp"
    echo "$(date '+%F %T') 测速失败，保留上次结果"
  fi
}

while true; do
  run
  now=$(date +%s)
  next=$(date -d "$(date +%F) $RUN_AT" +%s 2>/dev/null || date -D '%Y-%m-%d %H:%M' -d "$(date +%F) $RUN_AT" +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  echo "$(date '+%F %T') 下次运行: $(date -d "@$next" '+%F %T' 2>/dev/null || date -D '%s' -d "$next" '+%F %T')"
  sleep $((next - now))
done
