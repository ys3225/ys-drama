# 前端镜像：Vite 构建 → nginx 静态托管 + 反代后端
# 构建：docker build -t ai-drama-frontend ./frontend
FROM node:22-alpine AS build

WORKDIR /app

# 先装依赖，改源码不必重装
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .
RUN npm run build

FROM nginx:stable-alpine AS runtime

COPY --from=build /app/dist /usr/share/nginx/html
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1

CMD ["nginx", "-g", "daemon off;"]
