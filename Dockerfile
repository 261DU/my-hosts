FROM python:3.12-alpine
RUN apk add --no-cache tzdata ca-certificates
WORKDIR /app
COPY app.py domains.txt ./
ENV PYTHONUNBUFFERED=1 TZ=Asia/Shanghai
EXPOSE 26110
CMD ["python", "app.py"]
