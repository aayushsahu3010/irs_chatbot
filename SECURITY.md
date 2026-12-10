# Disaster chatbot security

- Store secrets in deployment configuration. `.env.disaster`, source blobs,
  and all legacy environment files must be excluded from version control and
  from the build context.
- The production provider configuration requires verified HTTPS. Use the
  HTTP opt-in only in development with synthetic or authorized public input.
- The administration API uses a dedicated bearer token. The admin UI accepts
  it in page memory. Before deployment, restrict admin routes at the proxy and
  integrate approved departmental identity with per-user roles and audit
  attribution. The token is not a substitute for the production SSO contract.
- The proposed proxy rate-limits chat and feedback. Validate deployment
  topology and proxy client IP handling before relying on those limits.
- Only approved active materials are public. Confirmation that a source is
  authorized for public release is part of approval. There is no private
  tenant corpus in the current app.
- Generated selection is constrained to exact excerpts. Prompt injection can
  still influence retrieval or selections. Review the sources and test
  adversarial content before launch.
- The current emergency/live patterns are a limited guard. Enable a public
  service only after the department approves policy text, intent coverage and
  a current-alert source contract. No emergency numbers are built in.
- Use separate least-privilege roles for database migrations and runtime
  access. Give the application a dedicated credential for the chatbot database.
- Metrics omit question text, documents, credentials and conversation history.
  Conversations are separately stored under a signed, HTTP-only browser
  cookie and expire according to `DISASTER_CONVERSATION_DAYS` when the worker
  runs. Configure separate production retention for metrics, uploads, backups
  and audit logs.
