# Disaster chatbot API

Emergency replies use `status: "emergency_guidance"`. They can include
`emergency_contacts` with a `number`, localized `label` and official
`source_url` for each relevant service. An `emergency_followup` may ask for
missing context after the contacts are displayed. The registry in
`disaster_app/emergency.py` records the official verification date and
approval status. These responses bypass retrieval and model inference.

| Method and path | Behavior |
|---|---|
| `GET /health/live`, `GET /health/ready` | Process and database/schema health. |
| `GET /api/documents` | Approved and effective document catalog. |
| `POST /api/chat` | JSON with `question`, optional `previous_question`, `language` (`auto`, `en`, `hi`, `hinglish`), `hazard`, and up to three `document_ids`. Returns `status`, `answer` and numbered `sources`. |
| `GET/POST /api/conversations` | List or create conversations scoped to the signed browser session. |
| `GET/DELETE /api/conversations/<conversation UUID>` | Read or delete a conversation belonging to the current browser session. |
| `GET /sources/<version UUID>` | Approved source file. PDF citations can link with a page fragment. Bearer-admin access permits review of inactive versions. |
| `POST /api/feedback` | JSON `rating` of 1 or -1. |
| `GET/POST /api/admin/documents` | List all versions or upload multipart `file`, `authority`, `hazard`, optional `title`, dates and replacement `document_id`. POST queues a version. |
| `GET /api/admin/documents/<version UUID>/review` | Review up to 100 indexed passages. |
| `PATCH /api/admin/documents/<version UUID>` | Update title, hazard, authority and review notes before initial publication. |
| `POST /api/admin/documents/<version UUID>/<action>` | `approve`, `reject`, `withdraw`, `retry`, or `reindex` when valid for the version state. |
| `GET /api/admin/jobs` | Job queue counts, version counts, passage totals, and recent job stages. |
| `POST /api/admin/reconcile` | Trigger incremental reconciliation of the configured `incoming/` directory. |
| `POST /api/admin/jobs/retry-failed` | Requeue a failed job (`version_id`) or all failed jobs. |
| `POST /api/admin/test-chat` | Internal reviewer query console supporting `include_pending: true` for pre-approval testing. |
| `GET /api/admin/analytics`, `GET /api/admin/provider` | Aggregate metrics or model discovery. |
| `GET /widget.js`, `GET /widget/chat`, `GET /widget/demo` | Universal embeddable widget loader, CSP-restricted iframe endpoint, and development-only integration fixture. |

Admin endpoints require `Authorization: Bearer <admin token>`. Provider
and database failures return 503. They are never represented as a factual
result or an empty incident count.

Conversation writes require `X-Disaster-Request: 1`. Include
`conversation_id` and that same header when calling chat with persisted context.
Saved user turns provide query context. They are never used as source passages.
