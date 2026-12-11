# Verity web app (Next.js standalone server).
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine AS build
WORKDIR /app
# The /api/v1 proxy target is fixed at build time (Next.js rewrites are compiled into the build).
ARG VERITY_API_URL=http://api:8000
ENV VERITY_API_URL=${VERITY_API_URL} \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS run
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
RUN addgroup -S verity && adduser -S verity -G verity
COPY --from=build --chown=verity:verity /app/.next/standalone ./
COPY --from=build --chown=verity:verity /app/.next/static ./.next/static
COPY --from=build --chown=verity:verity /app/public ./public
USER verity
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD wget -qO- http://127.0.0.1:3000/login >/dev/null || exit 1
CMD ["node", "server.js"]
