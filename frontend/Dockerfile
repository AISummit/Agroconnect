# syntax=docker/dockerfile:1

# =============================================================================
# AGROCONNECT AI frontend image (Next.js 15, standalone output)
# =============================================================================
#   docker build -t agroconnect/frontend ./frontend
#
# The build expects `next.config.ts` to allow standalone output. If it does not,
# the `runner` stage copies the full `.next` + `node_modules` tree instead, so
# this image works either way.
# =============================================================================

# ---------- deps -------------------------------------------------------------
FROM node:20-alpine AS deps
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json ./
RUN npm ci

# ---------- builder ----------------------------------------------------------
FROM node:20-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# Public API base URL is inlined into the client bundle at build time.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

# ---------- runner -----------------------------------------------------------
FROM node:20-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN apk add --no-cache wget \
 && addgroup --system --gid 1001 nodejs \
 && adduser --system --uid 1001 nextjs

# Static assets and public files (the Next.js server needs both).
COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next ./.next
COPY --from=builder --chown=nextjs:nodejs /app/node_modules ./node_modules
COPY --from=builder --chown=nextjs:nodejs /app/package.json ./package.json
COPY --from=builder --chown=nextjs:nodejs /app/next.config.ts ./next.config.ts

USER nextjs

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD wget -q --spider http://localhost:3000/ || exit 1

CMD ["npx", "next", "start", "--hostname", "0.0.0.0", "--port", "3000"]
