FROM alpine:3.20
ARG CFST_VERSION=v2.3.5
ARG TARGETARCH
RUN apk add --no-cache tzdata ca-certificates coreutils curl \
 && curl -fsSL -o /tmp/cfst.tar.gz \
    "https://github.com/XIU2/CloudflareSpeedTest/releases/download/${CFST_VERSION}/cfst_linux_${TARGETARCH}.tar.gz" \
 && mkdir -p /opt/cfst && tar -xzf /tmp/cfst.tar.gz -C /opt/cfst \
 && rm /tmp/cfst.tar.gz && chmod +x /opt/cfst/cfst \
 && apk del curl
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENV TZ=Asia/Shanghai RUN_AT=03:30 CFST_ARGS="-dn 10 -tl 250 -sl 1" OUT_DIR=/data
WORKDIR /opt/cfst
ENTRYPOINT ["/entrypoint.sh"]
