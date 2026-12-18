FROM node:24-bookworm-slim

# Install git, ripgrep, OpenJDK 21 (for remote Gradle APK builds), and Playwright Chromium deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    git ripgrep openjdk-21-jdk-headless ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY package.json tsconfig.json ./
RUN npm install --omit=dev
COPY src ./src

ENV SANDBOX_PORT=8787 \
    WORKSPACE_ROOT=/workspace \
    NODE_ENV=production

VOLUME ["/workspace"]
EXPOSE 8787

CMD ["node", "src/server.ts"]
