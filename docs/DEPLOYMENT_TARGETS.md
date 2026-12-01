# Deployment targets and runtime boundary

## Supported runtime

Honeycomb Execution Core is a long-running Binance Futures HTTP/WebSocket service with authenticated routes, idempotency controls, risk checks and persistent audit/telemetry dependencies. Its documented production target is an Ubuntu Linux x64 VPS or a compatible long-running container service.

It is not a static-site project and does not have a frontend build artifact. A successful static-site build would not deploy the authenticated execution API.

## Netlify

The Netlify preview attached to this repository attempted to run a site build, but the repository has no `build` script and Netlify is not the supported execution host. The root `netlify.toml` therefore uses Netlify's documented ignore-build command to skip all Netlify builds for this service. This prevents misleading deploy-preview failures; it does not deploy or expose the execution API.

## GitHub Pages

GitHub Pages is reserved for the curated `docs/` directory only. It must never publish the repository root, secrets, environment files, engine state, or operational working directories.

## Production deployment boundary

- Use Node.js 24 on Ubuntu Linux x64 as documented in the repository README.
- Bind the service to loopback and expose it only behind TLS, authentication, firewall and rate-limit controls.
- Configure testnet and live credentials separately in a secret manager.
- Do not treat CI tests, a Netlify Pages preview, or a healthy HTTP process as proof of an exchange order.
- Live readiness requires a testnet order, venue acknowledgement, fill reconciliation, protective-order confirmation and post-trade position reconciliation.
