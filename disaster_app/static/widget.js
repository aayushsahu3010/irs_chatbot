(function (global) {
  "use strict";

  var VALID_LANGUAGES = { auto: true, en: true, hi: true, hinglish: true };
  var VALID_POSITIONS = { "bottom-right": true, "bottom-left": true };
  var VALID_FEATURES = {
    voice: true,
    tts: true,
    feedback: true,
    citations: true,
    categories: true,
    history: true,
  };
  var HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;
  var TENANT_RE = /^[a-zA-Z0-9._-]{1,64}$/;
  var DEFAULT_THEME = "#114A9B";
  var DEFAULT_TITLE = "CG Disaster Sahayak";
  var DEFAULT_SUBTITLE = "Chhattisgarh Disaster Management";
  var DEFAULT_TOOLTIP = "Ask CG Disaster Sahayak";

  function findWidgetScript() {
    if (document.currentScript && document.currentScript.src) {
      return document.currentScript;
    }
    var scripts = document.querySelectorAll("script[src]");
    for (var i = scripts.length - 1; i >= 0; i -= 1) {
      if (/\/widget\.js(?:[?#]|$)/.test(scripts[i].getAttribute("src") || "")) {
        return scripts[i];
      }
    }
    return null;
  }

  var initialScript = findWidgetScript();

  function clampInt(value, fallback, min, max) {
    var parsed = parseInt(String(value), 10);
    if (Number.isNaN(parsed)) return fallback;
    return Math.min(max, Math.max(min, parsed));
  }

  function sanitizeTheme(value) {
    if (typeof value === "string" && HEX_COLOR_RE.test(value.trim())) {
      return value.trim();
    }
    return DEFAULT_THEME;
  }

  function sanitizeLogo(value, widgetOrigin) {
    if (typeof value !== "string") return "";
    var trimmed = value.trim();
    if (!trimmed) return "";
    if (/^data:image\/(?:png|jpeg|webp|svg\+xml);base64,[a-zA-Z0-9+/=]+$/.test(trimmed)) {
      return trimmed;
    }
    try {
      var parsed = new URL(trimmed, window.location.href);
      if (parsed.protocol === "https:" || parsed.origin === widgetOrigin || parsed.origin === window.location.origin) {
        return parsed.href;
      }
    } catch (_err) {
      return "";
    }
    return "";
  }

  function parseFeatures(raw) {
    var all = ["tts", "feedback", "citations", "categories", "history"];
    if (!raw) return all;
    var list = Array.isArray(raw) ? raw : String(raw).split(",");
    var out = [];
    for (var i = 0; i < list.length; i += 1) {
      var item = String(list[i]).trim().toLowerCase();
      if (VALID_FEATURES[item] && out.indexOf(item) === -1) {
        out.push(item);
      }
    }
    return out;
  }

  function deriveOrigin(scriptEl, explicitBase) {
    if (explicitBase) {
      try {
        return new URL(explicitBase, window.location.href).origin;
      } catch (_err) {
        // Fallback below
      }
    }
    if (scriptEl && scriptEl.src) {
      try {
        return new URL(scriptEl.src, window.location.href).origin;
      } catch (_err) {
        // Fallback below
      }
    }
    return window.location.origin;
  }

  function readDatasetConfig(scriptEl) {
    if (!scriptEl || !scriptEl.dataset) return {};
    var d = scriptEl.dataset;
    return {
      title: d.title,
      subtitle: d.subtitle,
      logo: d.logo,
      theme: d.theme,
      language: d.language,
      position: d.position,
      offsetX: d.offsetX,
      offsetY: d.offsetY,
      width: d.width,
      height: d.height,
      expandable: d.expandable,
      welcomeMessage: d.welcomeMessage,
      tenant: d.tenant || d.siteId,
      features: d.features,
      tooltip: d.tooltip,
      apiBase: d.apiBase,
      autoInit: d.autoInit !== "false",
    };
  }

  function normalizeConfig(options, scriptEl) {
    var ds = readDatasetConfig(scriptEl);
    var merged = Object.assign({}, ds, options || {});
    var widgetOrigin = deriveOrigin(scriptEl, merged.apiBase);
    var lang = VALID_LANGUAGES[merged.language] ? merged.language : "auto";
    var pos = VALID_POSITIONS[merged.position] ? merged.position : "bottom-right";
    var tenant = typeof merged.tenant === "string" && TENANT_RE.test(merged.tenant.trim())
      ? merged.tenant.trim()
      : "";
    return {
      widgetOrigin: widgetOrigin,
      title: (typeof merged.title === "string" && merged.title.trim()) ? merged.title.trim().slice(0, 60) : DEFAULT_TITLE,
      subtitle: (typeof merged.subtitle === "string" && merged.subtitle.trim()) ? merged.subtitle.trim().slice(0, 80) : DEFAULT_SUBTITLE,
      logo: sanitizeLogo(merged.logo || "", widgetOrigin),
      theme: sanitizeTheme(merged.theme),
      language: lang,
      position: pos,
      offsetX: clampInt(merged.offsetX, 20, 0, 200),
      offsetY: clampInt(merged.offsetY, 20, 0, 200),
      width: clampInt(merged.width, 440, 400, 460),
      height: clampInt(merged.height, 650, 600, 720),
      expandable: merged.expandable !== false && merged.expandable !== "false",
      welcomeMessage: typeof merged.welcomeMessage === "string" ? merged.welcomeMessage.trim().slice(0, 240) : "",
      suggestions: Array.isArray(merged.suggestions) ? merged.suggestions
        .filter(function (text) { return typeof text === "string" && text.trim(); })
        .slice(0, 4).map(function (text) { return text.trim().slice(0, 160); }) : undefined,
      tenant: tenant,
      features: parseFeatures(merged.features),
      tooltip: typeof merged.tooltip === "string" ? merged.tooltip.trim().slice(0, 80) : DEFAULT_TOOLTIP,
    };
  }

  function createLauncherSvg(isClose) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "26");
    svg.setAttribute("height", "26");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");

    if (isClose) {
      var p1 = document.createElementNS("http://www.w3.org/2000/svg", "path");
      p1.setAttribute("d", "M6 6l12 12M18 6L6 18");
      svg.appendChild(p1);
    } else {
      var bubble = document.createElementNS("http://www.w3.org/2000/svg", "path");
      bubble.setAttribute("d", "M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z");
      var spark = document.createElementNS("http://www.w3.org/2000/svg", "path");
      spark.setAttribute("d", "M9.5 11.5h.01M12.5 11.5h.01M15.5 11.5h.01");
      svg.appendChild(bubble);
      svg.appendChild(spark);
    }
    return svg;
  }

  function buildStyles(cfg) {
    var isLeft = cfg.position === "bottom-left";
    var sideProp = isLeft ? "left" : "right";
    var sideInset = isLeft ? "env(safe-area-inset-left, 0px)" : "env(safe-area-inset-right, 0px)";
    return [
      ":host {",
      "  all: initial;",
      "  font-family: system-ui, -apple-system, 'Segoe UI', Roboto, 'Noto Sans Devanagari', sans-serif;",
      "}",
      ".cg-root {",
      "  --cg-theme: " + cfg.theme + ";",
      "  --cg-offset-x: " + cfg.offsetX + "px;",
      "  --cg-offset-y: " + cfg.offsetY + "px;",
      "  --cg-width: " + cfg.width + "px;",
      "  --cg-height: " + cfg.height + "px;",
      "}",
      ".cg-root * { box-sizing: border-box; }",
      ".cg-launcher-wrap {",
      "  position: fixed;",
      "  z-index: 2147483000;",
      "  bottom: calc(var(--cg-offset-y) + env(safe-area-inset-bottom, 0px));",
      "  " + sideProp + ": calc(var(--cg-offset-x) + " + sideInset + ");",
      "  display: flex;",
      "  align-items: center;",
      "  gap: 10px;",
      "  flex-direction: " + (isLeft ? "row-reverse" : "row") + ";",
      "}",
      ".cg-tooltip {",
      "  position: absolute;",
      "  top: 50%;",
      "  " + (isLeft ? "left" : "right") + ": calc(100% + 10px);",
      "  background: #0F172A;",
      "  color: #FFFFFF;",
      "  font-size: 13px;",
      "  font-weight: 500;",
      "  line-height: 1.3;",
      "  padding: 7px 12px;",
      "  border-radius: 8px;",
      "  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.22);",
      "  white-space: nowrap;",
      "  opacity: 0;",
      "  transform: translateY(-50%) translateX(" + (isLeft ? "-4px" : "4px") + ");",
      "  pointer-events: none;",
      "  transition: opacity 160ms ease, transform 160ms ease;",
      "}",
      ".cg-launcher-wrap:hover .cg-tooltip,",
      ".cg-launcher:focus-visible + .cg-tooltip,",
      ".cg-tooltip.cg-tooltip--visible {",
      "  opacity: 1;",
      "  transform: translateY(-50%) translateX(0);",
      "}",
      ".cg-launcher-wrap.cg-open .cg-tooltip { opacity: 0 !important; pointer-events: none; }",
      ".cg-launcher {",
      "  position: relative;",
      "  width: 60px;",
      "  height: 60px;",
      "  border-radius: 9999px;",
      "  border: 2px solid rgba(255, 255, 255, 0.22);",
      "  background: var(--cg-theme);",
      "  color: #FFFFFF;",
      "  display: inline-flex;",
      "  align-items: center;",
      "  justify-content: center;",
      "  cursor: pointer;",
      "  padding: 0;",
      "  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.24), 0 2px 6px rgba(17, 74, 155, 0.28);",
      "  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 180ms ease, filter 180ms ease;",
      "}",
      ".cg-launcher:hover {",
      "  transform: translateY(-2px) scale(1.03);",
      "  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.28);",
      "  filter: brightness(1.06);",
      "}",
      ".cg-launcher:active { transform: scale(0.96); }",
      ".cg-launcher:focus-visible {",
      "  outline: 3px solid #F59E0B;",
      "  outline-offset: 3px;",
      "}",
      ".cg-panel {",
      "  position: fixed;",
      "  z-index: 2147482999;",
      "  bottom: calc(var(--cg-offset-y) + 72px + env(safe-area-inset-bottom, 0px));",
      "  " + sideProp + ": calc(var(--cg-offset-x) + " + sideInset + ");",
      "  width: min(var(--cg-width), calc(100vw - var(--cg-offset-x) - 24px));",
      "  height: min(var(--cg-height), calc(100dvh - var(--cg-offset-y) - 92px - env(safe-area-inset-bottom, 0px)));",
      "  max-height: calc(100dvh - 24px);",
      "  border-radius: 16px;",
      "  background: #FFFFFF;",
      "  border: 1px solid rgba(15, 23, 42, 0.12);",
      "  box-shadow: 0 18px 48px rgba(15, 23, 42, 0.22), 0 4px 12px rgba(15, 23, 42, 0.08);",
      "  overflow: hidden;",
      "  opacity: 0;",
      "  visibility: hidden;",
      "  pointer-events: none;",
      "  transform: translateY(14px) scale(0.97);",
      "  transform-origin: bottom " + (isLeft ? "left" : "right") + ";",
      "  transition: opacity 200ms cubic-bezier(0.22, 1, 0.36, 1), transform 200ms cubic-bezier(0.22, 1, 0.36, 1), visibility 0s linear 200ms, width 200ms ease, height 200ms ease;",
      "}",
      ".cg-panel.cg-panel--open {",
      "  opacity: 1;",
      "  visibility: visible;",
      "  pointer-events: auto;",
      "  transform: translateY(0) scale(1);",
      "  transition: opacity 200ms cubic-bezier(0.22, 1, 0.36, 1), transform 200ms cubic-bezier(0.22, 1, 0.36, 1), visibility 0s linear 0s, width 200ms ease, height 200ms ease;",
      "}",
      ".cg-panel.cg-panel--maximized {",
      "  width: min(720px, calc(100vw - var(--cg-offset-x) - 24px));",
      "  height: min(780px, calc(100dvh - var(--cg-offset-y) - 92px - env(safe-area-inset-bottom, 0px)));",
      "}",
      ".cg-iframe {",
      "  display: block;",
      "  width: 100%;",
      "  height: 100%;",
      "  border: 0;",
      "  background: #FFFFFF;",
      "}",
      "@media (max-width: 640px), (max-height: 500px) {",
      "  .cg-launcher { width: 52px; height: 52px; }",
      "  .cg-tooltip { display: none; }",
      "  .cg-panel {",
      "    top: 0;",
      "    left: 0;",
      "    right: 0;",
      "    bottom: 0;",
      "    width: 100%;",
      "    height: 100%;",
      "    max-height: 100dvh;",
      "    border-radius: 0;",
      "    border: none;",
      "    transform: none;",
      "    z-index: 2147483001;",
      "  }",
      "  .cg-panel.cg-panel--open { transform: none; }",
      "  .cg-panel.cg-panel--maximized { width: 100%; height: 100%; }",
      "}",
      "@media (prefers-reduced-motion: reduce) {",
      "  .cg-launcher, .cg-panel, .cg-tooltip { transition: none !important; }",
      "}",
    ].join("\n");
  }

  var state = null;

  function isMobileViewport() {
    return window.innerWidth <= 640 || window.innerHeight <= 500;
  }

  function updateBodyScrollLock() {
    if (!state) return;
    var shouldLock = state.open && isMobileViewport();
    if (shouldLock && !state.scrollLocked) {
      state.prevBodyOverflow = document.body.style.overflow;
      state.prevHtmlOverflow = document.documentElement.style.overflow;
      document.body.style.overflow = "hidden";
      document.documentElement.style.overflow = "hidden";
      state.scrollLocked = true;
    } else if (!shouldLock && state.scrollLocked) {
      document.body.style.overflow = state.prevBodyOverflow;
      document.documentElement.style.overflow = state.prevHtmlOverflow;
      state.scrollLocked = false;
    }
  }

  function postToIframe(type, payload) {
    if (!state || !state.iframe || !state.iframe.contentWindow) return;
    try {
      state.iframe.contentWindow.postMessage(
        { source: "cg-disaster-widget-host", type: type, payload: payload || {} },
        state.config.widgetOrigin
      );
    } catch (_err) {
      // Ignore if iframe is unloading
    }
  }

  function syncUi() {
    if (!state) return;
    state.panel.classList.toggle("cg-panel--open", state.open);
    state.panel.classList.toggle("cg-panel--maximized", state.maximized && !isMobileViewport());
    state.panel.setAttribute("aria-hidden", state.open ? "false" : "true");
    state.panel.inert = !state.open;
    state.launcherWrap.classList.toggle("cg-open", state.open);
    state.launcher.setAttribute("aria-expanded", state.open ? "true" : "false");
    state.launcher.setAttribute(
      "aria-label",
      state.open ? "Close " + state.config.title : "Open " + state.config.title
    );
    state.launcher.replaceChildren(createLauncherSvg(state.open));
    updateBodyScrollLock();
    postToIframe("cg-widget:visibility", {
      open: state.open,
      maximized: state.maximized,
      isMobile: isMobileViewport(),
    });
  }

  function sendInitConfig() {
    if (!state) return;
    postToIframe("cg-widget:init", {
      title: state.config.title,
      subtitle: state.config.subtitle,
      logo: state.config.logo,
      theme: state.config.theme,
      language: state.config.language,
      tenant: state.config.tenant,
      features: state.config.features,
      welcomeMessage: state.config.welcomeMessage,
      suggestions: state.config.suggestions,
      expandable: state.config.expandable,
      maximized: state.maximized,
      open: state.open,
      isMobile: isMobileViewport(),
    });
  }

  function handleMessage(event) {
    if (!state || !state.iframe) return;
    if (event.origin !== state.config.widgetOrigin) return;
    if (event.source !== state.iframe.contentWindow) return;
    var data = event.data;
    if (!data || typeof data !== "object" || data.source !== "cg-disaster-widget-frame") return;

    switch (data.type) {
      case "cg-widget:ready":
        state.ready = true;
        sendInitConfig();
        if (state.pendingLanguage) {
          postToIframe("cg-widget:set-language", { language: state.pendingLanguage });
          state.pendingLanguage = null;
        }
        break;
      case "cg-widget:close":
      case "cg-widget:minimize":
        api.close();
        state.launcher.focus();
        break;
      case "cg-widget:maximize":
        api.maximize();
        break;
      case "cg-widget:restore":
        api.restore();
        break;
      default:
        break;
    }
  }

  function handleKeyDown(event) {
    if (!state || !state.open) return;
    if (event.key === "Escape") {
      api.close();
      state.launcher.focus();
    }
  }

  function handleResize() {
    updateBodyScrollLock();
    if (state) {
      state.panel.classList.toggle("cg-panel--maximized", state.maximized && !isMobileViewport());
      postToIframe("cg-widget:visibility", {
        open: state.open,
        maximized: state.maximized,
        isMobile: isMobileViewport(),
      });
    }
  }

  function mount(options) {
    if (state) {
      return api;
    }
    var cfg = normalizeConfig(options, initialScript);
    var host = document.createElement("div");
    host.id = "cg-disaster-chatbot-host";
    host.setAttribute("data-cg-widget", "true");
    var shadow = host.attachShadow({ mode: "open" });

    var cssText = buildStyles(cfg);
    var sheetApplied = false;
    if (typeof CSSStyleSheet !== "undefined" && "adoptedStyleSheets" in shadow) {
      try {
        var sheet = new CSSStyleSheet();
        sheet.replaceSync(cssText);
        shadow.adoptedStyleSheets = [sheet];
        sheetApplied = true;
      } catch (_err) {
        sheetApplied = false;
      }
    }
    if (!sheetApplied) {
      var styleEl = document.createElement("style");
      styleEl.textContent = cssText;
      shadow.appendChild(styleEl);
    }

    var root = document.createElement("div");
    root.className = "cg-root";

    var panel = document.createElement("section");
    panel.id = "cg-disaster-chatbot-panel";
    panel.className = "cg-panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", cfg.title);
    panel.setAttribute("aria-hidden", "true");

    var iframe = document.createElement("iframe");
    iframe.className = "cg-iframe";
    iframe.title = cfg.title;
    iframe.style.width = "100%";
    iframe.style.height = "100%";
    iframe.style.border = "0";
    iframe.style.display = "block";
    iframe.src = cfg.widgetOrigin + "/widget/chat?parent=" + encodeURIComponent(window.location.origin);
    if (cfg.features.indexOf("voice") !== -1) {
      iframe.setAttribute("allow", "microphone 'src'");
    }
    if (cfg.widgetOrigin !== window.location.origin) {
      iframe.setAttribute(
        "sandbox",
        "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox"
      );
    }
    panel.appendChild(iframe);

    var launcherWrap = document.createElement("div");
    launcherWrap.className = "cg-launcher-wrap";

    var launcher = document.createElement("button");
    launcher.type = "button";
    launcher.className = "cg-launcher";
    launcher.style.backgroundColor = cfg.theme;
    launcher.style.color = "#FFFFFF";
    launcher.setAttribute("aria-controls", "cg-disaster-chatbot-panel");
    launcher.setAttribute("aria-expanded", "false");
    launcher.setAttribute("aria-label", "Open " + cfg.title);
    launcher.appendChild(createLauncherSvg(false));
    launcher.addEventListener("click", function () {
      api.toggle();
    });

    launcherWrap.appendChild(launcher);

    if (cfg.tooltip) {
      var tooltip = document.createElement("span");
      tooltip.className = "cg-tooltip";
      tooltip.setAttribute("role", "tooltip");
      tooltip.textContent = cfg.tooltip;
      launcherWrap.appendChild(tooltip);
    }

    root.appendChild(panel);
    root.appendChild(launcherWrap);
    shadow.appendChild(root);

    document.body.appendChild(host);

    state = {
      config: cfg,
      host: host,
      shadow: shadow,
      panel: panel,
      iframe: iframe,
      launcherWrap: launcherWrap,
      launcher: launcher,
      open: false,
      maximized: false,
      ready: false,
      pendingLanguage: null,
      scrollLocked: false,
      prevBodyOverflow: "",
      prevHtmlOverflow: "",
    };

    window.addEventListener("message", handleMessage);
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", handleResize);
    syncUi();
    return api;
  }

  var api = {
    init: function (options) {
      if (state) return api;
      if (document.body) {
        return mount(options);
      }
      document.addEventListener(
        "DOMContentLoaded",
        function onReady() {
          document.removeEventListener("DOMContentLoaded", onReady);
          mount(options);
        },
        { once: true }
      );
      return api;
    },
    open: function () {
      if (!state) return api;
      state.open = true;
      syncUi();
      return api;
    },
    close: function () {
      if (!state) return api;
      state.open = false;
      syncUi();
      return api;
    },
    toggle: function () {
      if (!state) return api;
      state.open = !state.open;
      syncUi();
      return api;
    },
    maximize: function () {
      if (!state || !state.config.expandable) return api;
      state.maximized = true;
      syncUi();
      sendInitConfig();
      return api;
    },
    restore: function () {
      if (!state) return api;
      state.maximized = false;
      syncUi();
      sendInitConfig();
      return api;
    },
    setLanguage: function (lang) {
      if (!state || !VALID_LANGUAGES[lang]) return api;
      state.config.language = lang;
      if (state.ready) {
        postToIframe("cg-widget:set-language", { language: lang });
      } else {
        state.pendingLanguage = lang;
      }
      return api;
    },
    isOpen: function () {
      return Boolean(state && state.open);
    },
    isReady: function () {
      return Boolean(state && state.ready);
    },
    destroy: function () {
      if (!state) return;
      window.removeEventListener("message", handleMessage);
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", handleResize);
      if (state.scrollLocked) {
        document.body.style.overflow = state.prevBodyOverflow;
        document.documentElement.style.overflow = state.prevHtmlOverflow;
      }
      if (state.host && state.host.parentNode) {
        state.host.parentNode.removeChild(state.host);
      }
      state = null;
    },
  };

  global.DisasterChatbot = api;

  var ds = readDatasetConfig(initialScript);
  if (ds.autoInit !== false) {
    if (document.body) {
      mount();
    } else {
      document.addEventListener(
        "DOMContentLoaded",
        function () {
          mount();
        },
        { once: true }
      );
    }
  }
})(window);
