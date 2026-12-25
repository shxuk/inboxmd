FROM node:20-bookworm-slim

# 取流 sidecar 要 python3；抽音频要 ffmpeg（都在镜像里，宿主不用装）
# python3-venv：bookworm 是 PEP 668 环境，yutto 装进独立 venv 最省事，也不污染系统 python
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*

# B站取流用 yutto；版本写死，免得上游改 CLI 参数把侧车打哑
RUN python3 -m venv /opt/yutto \
    && /opt/yutto/bin/pip install --no-cache-dir "yutto==2.3.1" \
    && ln -sf /opt/yutto/bin/yutto /usr/local/bin/yutto

WORKDIR /app
COPY app/package.json app/package-lock.json ./
RUN npm install --omit=dev

COPY app/ .

# 部分 SMB / 跨平台挂载文件 POSIX 权限可能是 000，COPY 会原样带进镜像；容器以非 root 跑时读不了，
# 会在启动时报 Cannot find module。这里统一放行。
RUN chmod -R a+rX /app

EXPOSE 8080
CMD ["node", "src/index.js"]
