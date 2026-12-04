# Development image: the Angular dev server, which proxies /v1 to the backend.
# A production image (static files behind a web server) comes with S-18.
FROM node:24-slim

ENV NG_CLI_ANALYTICS=false

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .

EXPOSE 4200
CMD ["npx", "ng", "serve", "--host", "0.0.0.0", "--port", "4200"]
