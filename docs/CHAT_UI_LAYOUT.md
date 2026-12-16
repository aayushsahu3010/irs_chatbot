# Embeddable chat interface

The public chatbot opens from a floating launcher on an authorized departmental website. The default page at `/` loads only that launcher. The integration test host at `/widget/demo` requires development mode. Conversation history opens in a temporary drawer inside the widget.

The launcher starts closed. The desktop panel defaults to 440 by 650 pixels and stays within the available viewport. Expanded mode makes longer replies easier to read and can be disabled by the host. On narrow or short viewports the panel fills the screen. The shared React view renders Markdown, inline citations, source cards and a fixed composer below the scrollable conversation.

The launcher and panel container are isolated in Shadow DOM. The chat runs inside an iframe with a parent-origin allowlist and validation of messages sent across the frame boundary. The host can configure branding, panel dimensions, welcome text and suggested questions. See [the widget integration guide](WIDGET_INTEGRATION.md).

Microphone controls require the server voice setting and the host voice feature. Browser permission is also required. The Listen action reads the displayed text and uses a separate feature flag.

Browser coverage includes sizing, fullscreen behavior, keyboard focus, host customization, language changes, citations, feedback and origin restrictions. The widget and sample page were also exercised with the running RackRoom and PostgreSQL application in desktop and mobile Chrome viewports.
