FROM python:3.12-alpine
RUN apk add --no-cache tzdata ca-certificates curl
WORKDIR /app
COPY app.py domains.txt ./
ENV PYTHONUNBUFFERED=1 TZ=Asia/Shanghai
EXPOSE 26110
HEALTHCHECK --interval=5m --timeout=5s --start-period=1m --retries=3 \
  CMD curl -fs "http://127.0.0.1:${PORT:-26110}/hosts.txt" >/dev/null && python /app/app.py --healthcheck || exit 1
CMD ["python", "app.py"]
