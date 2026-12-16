import type { LanguageCode, WidgetConfig, WidgetFeature } from "./types";

const VALID_LANGUAGES = new Set<LanguageCode>(["auto", "en", "hi", "hinglish"]);
const VALID_FEATURES = new Set<WidgetFeature>([
  "voice",
  "tts",
  "feedback",
  "citations",
  "categories",
  "history",
]);

export interface BridgeHandlers {
  onInitConfig: (config: Partial<WidgetConfig>) => void;
  onSetLanguage: (lang: LanguageCode) => void;
  onVisibility: (open: boolean, maximized: boolean, isMobile: boolean) => void;
}

export function createHostBridge(parentOrigin: string, handlers: BridgeHandlers) {
  const isEmbedded = Boolean(parentOrigin) && window.parent !== window;

  function postToParent(type: string, payload: Record<string, unknown> = {}) {
    if (!isEmbedded) return;
    try {
      window.parent.postMessage(
        { source: "cg-disaster-widget-frame", type, payload },
        parentOrigin
      );
    } catch {
      // Ignore if parent frame is gone
    }
  }

  function handleMessage(event: MessageEvent) {
    if (!isEmbedded) return;
    if (event.origin !== parentOrigin) return;
    if (event.source !== window.parent) return;
    const data = event.data;
    if (!data || typeof data !== "object" || data.source !== "cg-disaster-widget-host") return;

    const payload = (data.payload && typeof data.payload === "object" ? data.payload : {}) as Record<
      string,
      unknown
    >;

    if (data.type === "cg-widget:init") {
      const next: Partial<WidgetConfig> = {};
      if (typeof payload.title === "string" && payload.title.trim()) {
        next.title = payload.title.trim().slice(0, 60);
      }
      if (typeof payload.subtitle === "string" && payload.subtitle.trim()) {
        next.subtitle = payload.subtitle.trim().slice(0, 80);
      }
      if (typeof payload.logo === "string") {
        next.logo = payload.logo;
      }
      if (typeof payload.theme === "string") {
        next.theme = payload.theme;
      }
      const welcome = typeof payload.welcomeMessage === "string" ? payload.welcomeMessage.trim() : "";
      if (welcome) next.welcome = { welcomeSubtext: welcome.slice(0, 240) };
      if (Array.isArray(payload.suggestions)) {
        next.suggestions = payload.suggestions
          .filter((text): text is string => typeof text === "string" && Boolean(text.trim()))
          .slice(0, 4)
          .map((text) => ({ text: text.trim().slice(0, 160), hazard: null }));
      }
      if (typeof payload.language === "string" && VALID_LANGUAGES.has(payload.language as LanguageCode)) {
        next.language = payload.language as LanguageCode;
      }
      if (typeof payload.tenant === "string") {
        next.tenant = payload.tenant;
      }
      if (Array.isArray(payload.features)) {
        next.features = payload.features.filter(
          (f): f is WidgetFeature => typeof f === "string" && VALID_FEATURES.has(f as WidgetFeature)
        );
      }
      if (typeof payload.maximized === "boolean") {
        next.maximized = payload.maximized;
      }
      if (typeof payload.open === "boolean") {
        next.open = payload.open;
      }
      if (typeof payload.isMobile === "boolean") {
        next.isMobile = payload.isMobile;
      }
      if (typeof payload.expandable === "boolean") {
        next.expandable = payload.expandable;
      }
      handlers.onInitConfig(next);
    } else if (data.type === "cg-widget:set-language") {
      if (typeof payload.language === "string" && VALID_LANGUAGES.has(payload.language as LanguageCode)) {
        handlers.onSetLanguage(payload.language as LanguageCode);
      }
    } else if (data.type === "cg-widget:visibility") {
      handlers.onVisibility(
        Boolean(payload.open),
        Boolean(payload.maximized),
        Boolean(payload.isMobile)
      );
    }
  }

  if (isEmbedded) {
    window.addEventListener("message", handleMessage);
    postToParent("cg-widget:ready");
  }

  return {
    isEmbedded,
    requestClose: () => postToParent("cg-widget:close"),
    requestMinimize: () => postToParent("cg-widget:minimize"),
    requestMaximize: () => postToParent("cg-widget:maximize"),
    requestRestore: () => postToParent("cg-widget:restore"),
    cleanup: () => {
      if (isEmbedded) {
        window.removeEventListener("message", handleMessage);
      }
    },
  };
}
