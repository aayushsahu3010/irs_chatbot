# CG Disaster Sahayak — Website Integration Guide

CG Disaster Sahayak can be embedded into any authorized website (plain HTML, React, PHP, ASP.NET, legacy government portals, and mobile-responsive sites) with a single `<script>` tag. No React, Tailwind CSS, or chatbot-specific dependencies are required on the host website.

## 1. Architecture Overview

- **Shadow DOM Launcher (`/widget.js`)**: Renders the floating launcher button, tooltip, and panel container inside an isolated Shadow DOM tree (`#cg-disaster-chatbot-host`) so host website styles cannot alter the launcher and widget styles cannot leak into the host page.
- **Isolated Iframe (`/widget/chat`)**: Runs the conversational application inside an origin-isolated iframe with strict `Content-Security-Policy` (`frame-ancestors` restricted to configured origins) and validated `postMessage` communication.
- **Standalone Access (`/`)**: Remains available for direct full-page access.
- **Administration (`/admin`)**: Kept completely separate from the public widget and protected by bearer token authentication.

## 2. Server Configuration

Authorize embedding websites in `.env.disaster` using explicit origins (HTTPS in production; local HTTP allowed only when `DISASTER_DEVELOPMENT=true`):

```env
DISASTER_WIDGET_ORIGINS=https://cgstate.gov.in,https://sdma.cg.gov.in
DISASTER_RATE_LIMIT_PER_MINUTE=30
```

Restart the application after updating `DISASTER_WIDGET_ORIGINS`. Unauthorized parent origins receive HTTP `403` and are blocked by `Content-Security-Policy: frame-ancestors`.

## 3. Quick Integration (Single Script Tag)

Add the following before `</body>` on any HTML, PHP, ASP.NET, or React page:

```html
<script
  src="https://CHATBOT-DOMAIN/widget.js"
  data-title="CG Disaster Sahayak"
  data-subtitle="Chhattisgarh Disaster Management"
  data-theme="#114A9B"
  data-language="auto"
  data-position="bottom-right"
  data-offset-x="24"
  data-offset-y="24"
  defer>
</script>
```

### Supported `data-*` Attributes

| Attribute | Default | Description |
|---|---|---|
| `data-title` | `CG Disaster Sahayak` | Header title and accessible dialog label. |
| `data-subtitle` | `Chhattisgarh Disaster Management` | Department subtitle under the title. |
| `data-logo` | Built-in emblem SVG | Optional HTTPS or `data:image/*` logo URL. |
| `data-theme` | `#114A9B` | Primary hex color (`#RRGGBB`). |
| `data-language` | `auto` | Default language: `auto`, `en`, `hi`, or `hinglish`. |
| `data-position` | `bottom-right` | Launcher corner: `bottom-right` or `bottom-left`. |
| `data-offset-x` | `20` | Horizontal edge offset in pixels (`0`–`200`). |
| `data-offset-y` | `20` | Vertical edge offset in pixels (`0`–`200`). |
| `data-width` | `420` | Desktop panel width in pixels (`360`–`520`). |
| `data-open` | `false` | Set `"true"` to auto-open on page load. |
| `data-tenant` | `""` | Optional website identifier for host telemetry/branding. |
| `data-features` | All enabled | Comma-separated allowlist: `voice,tts,feedback,citations,categories,history`. |
| `data-tooltip` | `Ask CG Disaster Sahayak` | Hover/focus tooltip label; pass `""` to hide. |
| `data-auto-init` | `true` | Set `"false"` to initialize manually via `DisasterChatbot.init()`. |

## 4. Programmatic JavaScript API

When loaded, `/widget.js` exposes `window.DisasterChatbot`:

```javascript
// Initialize manually (only needed when data-auto-init="false" or after destroy())
DisasterChatbot.init({
  title: "CG Disaster Sahayak",
  theme: "#114A9B",
  language: "hi",
  position: "bottom-right",
  open: false,
});

// Control panel state
DisasterChatbot.open();
DisasterChatbot.close();
DisasterChatbot.toggle();
DisasterChatbot.maximize();
DisasterChatbot.restore();

// Switch language ("auto", "en", "hi", "hinglish")
DisasterChatbot.setLanguage("hi");

// Inspect state
DisasterChatbot.isOpen();

// Cleanly remove DOM nodes, Shadow DOM, and all event listeners
DisasterChatbot.destroy();
```

## 5. Framework-Specific Notes

- **Plain HTML / PHP / ASP.NET**: Place the `<script ... defer>` tag in the shared layout/master footer template.
- **React / SPA**: Either include the `<script>` tag in `index.html` or inject it in a top-level `useEffect` and call `window.DisasterChatbot?.destroy()` on unmount.
- **Mobile & Safe Areas**: On viewports `<= 640px` wide, the widget automatically adapts to a full-screen `100dvh` sheet respecting `env(safe-area-inset-*)` and preventing background page scroll while open.

## 6. Building the Frontend Bundle

From `frontend/`:

```sh
npm install
npm run build
```

This compiles TypeScript and outputs `disaster_app/static/chat-ui/app.js` and `app.css`.
