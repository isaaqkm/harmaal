# Deployment notes

The Compose stack is a local/self-hosted starting point, not a fully provisioned
production environment. It binds PostgreSQL, the API, and the frontend to
loopback; put a TLS reverse proxy in front of the frontend on the host. The
frontend Nginx serves the app and proxies `/api/` to FastAPI.

## Required production configuration

Keep the real `.env` outside version control. At minimum:

- Set `ENVIRONMENT=production`, a unique `JWT_SECRET` of at least 32 characters,
  and a strong `ROOT_PASSWORD`.
- Set `SEED_DEMO_DATA=false`; demo data is skipped in production regardless,
  but explicitly disabling it protects against future configuration changes.
- Set `FRONTEND_URL` and `CORS_ORIGINS` to the exact public HTTPS app origin.
  Configure the outer proxy to preserve the browser's `Host` and to set a
  trustworthy `X-Forwarded-Proto` value.
- Set `MANAGED_DATABASE_URL` to a managed PostgreSQL URL and enable provider
  backups/retention. Compose keeps its local `db` service available, but the
  application uses `MANAGED_DATABASE_URL` when it is set.
- Configure SMTP (`SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM_EMAIL`, and, if required,
  `SMTP_USERNAME`/`SMTP_PASSWORD`). Password reset messages remain queued until
  SMTP is available.
- Enable WaafiPay only after receiving production merchant credentials, setting
  the production API/HPP hosts, and registering the HTTPS webhook URL. Verify
  the provider's signed event, refund, and void payload fields before enabling
  live payments.

## Startup and operations

`docker compose up -d --build` runs the one-shot `migrate` service before the
API. The API bootstraps roles and the root user once, then runs under Gunicorn
with Uvicorn workers (`WEB_CONCURRENCY`, default `2`). The separate `scheduler`
service generates monthly charges idempotently and drains the email outbox.
For a migration-only deployment step, run `docker compose run --rm migrate`
before updating the API service.

The `/health` endpoint currently verifies that the API process responds; it
does not check database readiness. The Compose health check is useful for local
startup ordering, not a substitute for production monitoring.

## Still required before public launch

Provision the real payment and email accounts, domain/TLS and reverse-proxy
rate limits, managed-database backups, and monitoring/error reporting. The app
does not yet send scheduled rent reminders or work-order notifications, store
documents/photos in object storage, or provide a complete Somali/English
translation of every screen. Test live payment and webhook behavior with the
provider before accepting real money.
