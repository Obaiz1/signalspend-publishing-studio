# Video Publishing Studio — web front end (Next.js). Built by ../compose.yaml.
# Rewrites and security headers are resolved at BUILD time, so the API/storage origins are build args.
# None of these values are secrets and none are exposed as NEXT_PUBLIC_*.

FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine AS build
WORKDIR /app
ARG P4_API_INTERNAL_URL=http://api:8004
ARG P4_API_ORIGIN=http://localhost:8004
ARG P4_STORAGE_ORIGINS=
ENV P4_API_INTERNAL_URL=${P4_API_INTERNAL_URL} \
    P4_API_ORIGIN=${P4_API_ORIGIN} \
    P4_STORAGE_ORIGINS=${P4_STORAGE_ORIGINS} \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build && npm prune --omit=dev --no-audit --no-fund

FROM node:22-alpine AS run
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=node:node /app/package.json /app/next.config.ts ./
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/.next ./.next
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3004
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD wget -qO- http://127.0.0.1:3004/ >/dev/null || exit 1
CMD ["node", "node_modules/next/dist/bin/next", "start", "--hostname", "0.0.0.0", "--port", "3004"]
