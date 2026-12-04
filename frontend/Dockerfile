# Development image: the Angular dev server, which proxies /v1 to the backend.
# Production uses Dockerfile.prod (static files behind nginx, S-18).
FROM node:26-slim

ENV NG_CLI_ANALYTICS=false

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .

EXPOSE 4200
CMD ["npx", "ng", "serve", "--host", "0.0.0.0", "--port", "4200"]
