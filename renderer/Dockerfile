FROM nvidia/cuda:12.1.0-cudnn8-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive

# Chrome shared library dependencies for Ubuntu 22.04
RUN apt-get update && apt-get install -y --no-install-recommends \
    libnss3 libatk1.0-0 libatk-bridge2.0-0 libdrm2 libxkbcommon0 \
    libgtk-3-0 libgbm1 libasound2 libxrandr2 libxdamage1 libxfixes3 \
    libxcomposite1 libxcursor1 libxi6 libxtst6 libx11-xcb1 libxcb-dri3-0 \
    libglib2.0-0 fonts-liberation \
    libegl1 libegl-mesa0 libgl1-mesa-dri \
    curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Node.js 20.x
RUN curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y nodejs && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV PUPPETEER_CACHE_DIR=/app/.cache/puppeteer

COPY package.json ./
# npm install triggers Puppeteer's postinstall which downloads Chrome (~300MB)
RUN npm install

COPY tsconfig.json vite.config.ts index.html ./
COPY src/ ./src/
RUN npm run build && \
    cp /app/node_modules/@met4citizen/talkinghead/modules/lipsync-*.mjs /app/dist/assets/ && \
    cp /app/node_modules/@met4citizen/talkinghead/modules/ssml.mjs /app/dist/assets/ && \
    cp /app/node_modules/@met4citizen/talkinghead/modules/dynamicbones.mjs /app/dist/assets/ && \
    cp /app/node_modules/@met4citizen/talkinghead/modules/facetracking.mjs /app/dist/assets/

RUN chmod +x src/start.sh

CMD ["./src/start.sh"]
