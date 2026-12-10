# Shared chatbot UI

The original chatbot and the department panel use the same UI components:

- `core/05_webui/nodejs/public/chat-ui.js`: welcome screen, composer markup,
  message rows/avatars, safe Markdown and thinking display, textarea resizing,
  Recent chats and pin/delete menus.
- `core/05_webui/nodejs/public/style.css`: the original sidebar, welcome screen,
  conversation and composer styles. The bot uses the original `style.css` static
  URL; department sessions use the public `chat-ui.css` alias. Keeping the bot's
  original URL also works when its Node process predates the new alias route.
- `core/05_webui/nodejs/chat-history.js`: persistent conversations, pinning and
  deletion. The department router reuses it after department-session validation.

Controllers retain their own APIs and authentication:

- `public/app.js`: bot sessions, streaming, thinking mode, Evaluation and admin
  processing details.
- `platform/public/assets/dept-chat.js`: department sessions, `api/ask`, source
  documents and the department's history API.
- `platform/public/assets/dept-panel.js`: department navigation, uploads,
  processing, accounts and password changes.
- `platform/public/assets/dept-chat.css`: department-only layout adaptations,
  management panels and mobile navigation.

The department page shows Documents and Accounts only to department admins.
Every department account keeps private chats. History is stored in
`<RAG_DATA_ROOT>/departments/<department-id>/history/<sha256(account-id)>/`.
The account ID and department ID come from the validated department session.
Department sessions do not grant access to another department or a bot account.

No retrieval, generation or model-serving settings change. Department answers
continue using their existing API; a thinking-mode control is shown only by the
original bot controller, which implements that mode.
