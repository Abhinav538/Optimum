# Optimum web app: the Vite build, served by nginx on port 8080. nginx also proxies
# /api to the backend container, so the browser talks to one origin.
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Leave empty when nginx proxies /api (docker-compose); set it to deploy the API elsewhere.
ARG VITE_API_BASE=
ENV VITE_API_BASE=${VITE_API_BASE}
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 8080
