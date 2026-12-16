# CG Disaster Sahayak — Website Integration Guide

CG Disaster Sahayak can be embedded into any authorized website (plain HTML, React, PHP, ASP.NET, legacy government portals, and mobile-responsive sites) with a single `<script>` tag. No React, Tailwind CSS, or chatbot-specific dependencies are required on the host website.

## 1. Architecture Overview

- **Shadow DOM Launcher (`/widget.js`)**: Renders the floating launcher button, tooltip, and panel container inside an isolated Shadow DOM tree (`#cg-disaster-chatbot-host`) so host website styles cannot alter the launcher and widget styles cannot leak into the host page.
- **Isolated Iframe (`/widget/chat`)**: Runs the conversational application inside an origin-isolated iframe with strict `Content-Security-Policy` (`frame-ancestors` restricted to configured origins) and validated `postMessage` communication.
- **Public launcher (`/`)**: A minimal page that loads only the floating chatbot.
- **Development fixture (`/widget/demo`)**: The host and integration controls are available only with `DISASTER_DEVELOPMENT=true`.
- **Administration (`/admin`)**: Kept completely separate from the public widget and protected by bearer token authentication.

## 2. Server Configuration

Authorize embedding websites in `.env.disaster` using explicit origins (HTTPS in production; local HTTP allowed only when `DISASTER_DEVELOPMENT=true`):

```env
DISASTER_WIDGET_ORIGINS=https://cgstate.gov.in,https://sdma.cg.gov.in
DISASTER_WIDGET_VOICE_ENABLED=false
DISASTER_RATE_LIMIT_PER_MINUTE=30
```

Restart the application after updating `DISASTER_WIDGET_ORIGINS`. Unauthorized parent origins receive HTTP `403` and are blocked by `Content-Security-Policy: frame-ancestors`.
Include the chatbot site's own HTTPS origin in this list to use its public launcher page in production.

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
| `data-width` | `440` | Desktop panel width in pixels (`400`–`460`). |
| `data-height` | `650` | Desktop panel height in pixels (`600`–`720`), constrained by the viewport. |
| `data-expandable` | `true` | Set to `false` to disable desktop expansion. |
| `data-welcome-message` | Department default | Plain-text welcome message. |
| `data-tenant` | `""` | Optional website identifier for host telemetry/branding. |
| `data-features` | `tts,feedback,citations,categories,history` | Include `voice` only with deployment approval. |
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
  welcomeMessage: "Ask about approved disaster preparedness guidance.",
  suggestions: ["What do the approved flood preparedness documents say?"],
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
- **Microphone**: Enable `DISASTER_WIDGET_VOICE_ENABLED=true` on the chatbot server and include `voice` in the host feature list. The browser must support speech recognition and the website's permissions policy must permit microphone access. Listen is a separate text-to-speech feature.

## 6. Building the Frontend Bundle

From `frontend/`:

```sh
npm install
npm run build
```

This compiles TypeScript and outputs `disaster_app/static/chat-ui/app.js` and `app.css`.
