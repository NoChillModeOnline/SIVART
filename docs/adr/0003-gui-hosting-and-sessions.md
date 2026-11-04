# 0003. GUI served by the API, hash routes, cookie sessions

Status: accepted, 2026-11-02

## Context

The brief asked for React, Vite and shadcn/ui; the README had planned Next.js. The owner API authenticates with one
static bearer token, which a browser page must not hold in storage.

## Decision

- Vite builds static files that FastAPI serves at `/` with a strict CSP. No Node server runs in production.
- Pages use hash routes (`/#/runs`), so a page can never collide with an API path of the same name.
- The page exchanges the owner token once at `POST /session` for a signed `HttpOnly`, `SameSite=Strict` cookie. The
  key derives from the token, so rotating it ends all sessions. Cookie requests also need an allowed Host, an allowed
  Origin if present, and a CSRF header on writes.
- API types are written by hand in `apps/web/src/lib/types.ts` for now. Generating them from OpenAPI is deferred.

## Consequences

- Next.js is dropped; the placeholder `web` service in `compose.yaml` has since been removed.
- The cookie is not `Secure` over plain localhost HTTP. Exposing the API beyond localhost needs a new design.
