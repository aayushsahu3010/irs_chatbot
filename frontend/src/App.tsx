import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  checkServiceHealth,
  createConversation,
  deleteConversationById,
  fetchApprovedDocuments,
  fetchConversationHistory,
  listConversations,
  sendChatQuery,
  submitFeedback,
} from "./api";
import { createHostBridge } from "./bridge";
import { getCategoryById } from "./categories";
import { ChatHeader } from "./components/ChatHeader";
import { HistoryDrawer } from "./components/HistoryDrawer";
import { MessageBubble } from "./components/MessageBubble";
import { MessageComposer } from "./components/MessageComposer";
import { WelcomeScreen } from "./components/WelcomeScreen";
import { getUiCopy, resolveUiLanguage } from "./i18n";
import { applyThemeVariables, DEFAULT_THEME_COLOR } from "./theme";
import type {
  ApiHazard,
  CategoryId,
  ChatTurn,
  ConversationSummary,
  DocumentCatalogItem,
  LanguageCode,
  ServiceHealth,
  WidgetConfig,
  WidgetFeature,
} from "./types";
import {
  isTtsSupported,
  isVoiceRecognitionSupported,
  speakText,
  startVoiceRecognition,
  stopSpeaking,
  type VoiceSession,
} from "./voice";

interface AppProps {
  parentOrigin: string;
  isEmbedded: boolean;
}

const DEFAULT_FEATURES: WidgetFeature[] = [
  "voice",
  "tts",
  "feedback",
  "citations",
  "categories",
  "history",
];

function makeId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

export const App: React.FC<AppProps> = ({ parentOrigin, isEmbedded }) => {
  const [config, setConfig] = useState<WidgetConfig>({
    title: "CG Disaster Sahayak",
    subtitle: "Chhattisgarh Disaster Management",
    logo: "",
    theme: DEFAULT_THEME_COLOR,
    language: "auto",
    tenant: "",
    features: DEFAULT_FEATURES,
    maximized: false,
    open: !isEmbedded,
    isMobile: false,
  });

  const [health, setHealth] = useState<ServiceHealth>("checking");
  const [documents, setDocuments] = useState<DocumentCatalogItem[]>([]);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [draft, setDraft] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<CategoryId | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [statelessMode, setStatelessMode] = useState(false);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);

  const [isListening, setIsListening] = useState(false);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);
  const [speakingTurnId, setSpeakingTurnId] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const voiceRef = useRef<VoiceSession | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const bridgeRef = useRef<ReturnType<typeof createHostBridge> | null>(null);

  const copy = useMemo(() => getUiCopy(config.language), [config.language]);
  const uiLang = useMemo(() => resolveUiLanguage(config.language), [config.language]);
  const featureSet = useMemo(() => new Set(config.features), [config.features]);
  const voiceSupported = useMemo(() => isVoiceRecognitionSupported(), []);
  const ttsSupported = useMemo(() => isTtsSupported(), []);

  const hasSnakebiteDocs = useMemo(
    () => documents.some((doc) => doc.hazard === "snakebite"),
    [documents]
  );

  const isLoading = useMemo(
    () => turns.some((turn) => turn.status === "pending"),
    [turns]
  );

  const activeCategoryObj = useMemo(
    () => getCategoryById(selectedCategory),
    [selectedCategory]
  );

  useEffect(() => {
    applyThemeVariables(config.theme);
  }, [config.theme]);

  useEffect(() => {
    document.documentElement.lang =
      uiLang === "hi" ? "hi" : uiLang === "hinglish" ? "hi-Latn" : "en";
  }, [uiLang]);

  useEffect(() => {
    const bridge = createHostBridge(parentOrigin, {
      onInitConfig: (next) => {
        setConfig((prev) => ({
          ...prev,
          ...next,
          features: next.features && next.features.length > 0 ? next.features : prev.features,
        }));
      },
      onSetLanguage: (lang) => {
        setConfig((prev) => ({ ...prev, language: lang }));
      },
      onVisibility: (open, maximized, isMobile) => {
        setConfig((prev) => ({ ...prev, open, maximized, isMobile }));
        if (open) {
          window.setTimeout(() => inputRef.current?.focus(), 120);
        } else {
          stopSpeaking();
          setSpeakingTurnId(null);
          if (voiceRef.current) {
            voiceRef.current.stop();
            voiceRef.current = null;
            setIsListening(false);
          }
        }
      },
    });
    bridgeRef.current = bridge;
    return () => {
      bridge.cleanup();
      bridgeRef.current = null;
    };
  }, [parentOrigin]);

  const refreshHealthAndCatalog = useCallback(async () => {
    const [status, docs] = await Promise.all([
      checkServiceHealth(),
      fetchApprovedDocuments(),
    ]);
    setHealth(status);
    setDocuments(docs);
  }, []);

  const refreshHistory = useCallback(async () => {
    const rows = await listConversations();
    if (rows !== null) {
      setConversations(rows);
    }
  }, []);

  useEffect(() => {
    refreshHealthAndCatalog();
    refreshHistory();
    const timer = window.setInterval(() => {
      checkServiceHealth().then(setHealth);
    }, 45000);
    return () => {
      window.clearInterval(timer);
      abortRef.current?.abort();
      voiceRef.current?.stop();
      stopSpeaking();
    };
  }, [refreshHealthAndCatalog, refreshHistory]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns]);

  const mapApiError = useCallback(
    (err: unknown): string => {
      if (err instanceof ApiError) {
        if (err.code === "rate_limited") return copy.rateLimitedError;
        if (err.code === "source_unavailable") return copy.sourceUnavailableError;
        if (err.code === "service_unavailable") return copy.serviceUnavailableError;
        if (err.code === "timeout") return copy.timeoutError;
      }
      return copy.networkError;
    },
    [copy]
  );

  const executeQuery = useCallback(
    async (
      turnId: string,
      questionText: string,
      hazard: ApiHazard | null,
      replaceTurn: boolean
    ) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      const previousTurns = turns.filter(
        (t) => t.id !== turnId && t.status === "done"
      );
      const lastPreviousQuestion =
        previousTurns.length > 0
          ? previousTurns[previousTurns.length - 1].question
          : "";

      if (replaceTurn) {
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId
              ? { ...t, status: "pending", errorMessage: undefined, feedback: null }
              : t
          )
        );
      } else {
        setTurns((prev) => [
          ...prev,
          {
            id: turnId,
            question: questionText,
            hazard,
            status: "pending",
            createdAt: Date.now(),
          },
        ]);
      }

      try {
        let activeConvId = conversationId;
        let useStateless = statelessMode;

        if (!activeConvId && !useStateless) {
          try {
            const created = await createConversation();
            if (created.persistent) {
              activeConvId = created.id;
              setConversationId(created.id);
            } else {
              useStateless = true;
              setStatelessMode(true);
            }
          } catch {
            useStateless = true;
            setStatelessMode(true);
          }
        }

        let result;
        try {
          result = await sendChatQuery({
            question: questionText,
            language: config.language,
            hazard,
            conversationId: useStateless ? null : activeConvId,
            previousQuestion: lastPreviousQuestion,
            signal: controller.signal,
          });
        } catch (err) {
          if (err instanceof ApiError && err.code === "conversation_missing") {
            setConversationId(null);
            setStatelessMode(true);
            result = await sendChatQuery({
              question: questionText,
              language: config.language,
              hazard,
              conversationId: null,
              previousQuestion: lastPreviousQuestion,
              signal: controller.signal,
            });
          } else {
            throw err;
          }
        }

        setHealth("online");
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId
              ? { ...t, status: "done", response: result, errorMessage: undefined }
              : t
          )
        );
        if (!useStateless) {
          refreshHistory();
        }
      } catch (err) {
        if ((err as Error)?.name === "AbortError") {
          setTurns((prev) =>
            prev.map((t) =>
              t.id === turnId
                ? { ...t, status: "cancelled", errorMessage: copy.cancelledMessage }
                : t
            )
          );
          return;
        }
        if (err instanceof ApiError && err.code === "service_unavailable") {
          setHealth("offline");
        }
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId
              ? { ...t, status: "error", errorMessage: mapApiError(err) }
              : t
          )
        );
      }
    },
    [
      config.language,
      conversationId,
      copy.cancelledMessage,
      mapApiError,
      refreshHistory,
      statelessMode,
      turns,
    ]
  );

  const handleSendText = useCallback(
    (questionText: string, explicitHazard?: ApiHazard | null) => {
      const cleaned = questionText.trim();
      if (!cleaned || isLoading) return;
      if (voiceRef.current) {
        voiceRef.current.stop();
        voiceRef.current = null;
        setIsListening(false);
      }
      setVoiceNotice(null);
      setDraft("");
      const hazardToUse =
        explicitHazard !== undefined
          ? explicitHazard
          : activeCategoryObj?.apiHazard ?? null;
      if (explicitHazard !== undefined && explicitHazard !== activeCategoryObj?.apiHazard) {
        setSelectedCategory(explicitHazard);
      }
      executeQuery(makeId(), cleaned, hazardToUse, false);
    },
    [activeCategoryObj, executeQuery, isLoading]
  );

  const handleStop = () => {
    abortRef.current?.abort();
  };

  const handleNewChat = () => {
    abortRef.current?.abort();
    stopSpeaking();
    setSpeakingTurnId(null);
    setTurns([]);
    setConversationId(null);
    setSelectedCategory(null);
    setDraft("");
    setVoiceNotice(null);
    inputRef.current?.focus();
  };

  const handleSelectConversation = async (id: string) => {
    abortRef.current?.abort();
    stopSpeaking();
    setSpeakingTurnId(null);
    try {
      const rows = await fetchConversationHistory(id);
      setConversationId(id);
      setTurns(
        rows.map((row) => ({
          id: makeId(),
          question: row.question,
          hazard: null,
          status: "done",
          response: row.response,
          createdAt: Date.now(),
        }))
      );
    } catch {
      // Keep current view if loading fails
    }
  };

  const handleDeleteConversation = async (id: string) => {
    if (!window.confirm(copy.confirmDelete)) return;
    try {
      await deleteConversationById(id);
      if (id === conversationId) {
        handleNewChat();
      }
      refreshHistory();
    } catch {
      // Ignore deletion failure
    }
  };

  const handleFeedback = async (turnId: string, rating: 1 | -1) => {
    setTurns((prev) =>
      prev.map((t) => (t.id === turnId ? { ...t, feedback: rating } : t))
    );
    try {
      await submitFeedback(rating);
    } catch {
      // Keep UI responsive; clear optimistic state only on hard failure if desired
    }
  };

  const handleToggleSpeak = (turnId: string, text: string, lang: LanguageCode) => {
    if (speakingTurnId === turnId) {
      stopSpeaking();
      setSpeakingTurnId(null);
      return;
    }
    setSpeakingTurnId(turnId);
    const started = speakText(text, lang, () => {
      setSpeakingTurnId((current) => (current === turnId ? null : current));
    });
    if (!started) {
      setSpeakingTurnId(null);
    }
  };

  const handleToggleVoice = () => {
    if (!voiceSupported) {
      setVoiceNotice(copy.micUnavailable);
      return;
    }
    if (isListening && voiceRef.current) {
      voiceRef.current.stop();
      voiceRef.current = null;
      setIsListening(false);
      return;
    }

    setVoiceNotice(null);
    const baseDraft = draft.trim();
    const session = startVoiceRecognition(config.language, {
      onTranscript: (transcript) => {
        const combined = baseDraft ? `${baseDraft} ${transcript}` : transcript;
        setDraft(combined.slice(0, 1500));
      },
      onError: (code) => {
        setIsListening(false);
        voiceRef.current = null;
        if (code === "denied") {
          setVoiceNotice(copy.micDenied);
        } else if (code === "unavailable") {
          setVoiceNotice(copy.micUnavailable);
        }
      },
      onEnd: () => {
        setIsListening(false);
        voiceRef.current = null;
        inputRef.current?.focus();
      },
    });

    if (session) {
      voiceRef.current = session;
      setIsListening(true);
    }
  };

  const shellClass = isEmbedded ? "cg-shell cg-shell--embedded" : "cg-shell cg-shell--standalone";
  const wrapperClass = isEmbedded ? "cg-viewport cg-viewport--embedded" : "cg-viewport cg-viewport--standalone";

  return (
    <div className={wrapperClass}>
      <div className={shellClass} role="application" aria-label={config.title}>
        <ChatHeader
          title={config.title || copy.defaultTitle}
          subtitle={config.subtitle || copy.defaultSubtitle}
          logo={config.logo}
          health={health}
          language={config.language}
          onLanguageChange={(lang) => setConfig((prev) => ({ ...prev, language: lang }))}
          onNewChat={handleNewChat}
          showHistoryButton={featureSet.has("history")}
          onToggleHistory={() => {
            refreshHistory();
            setHistoryOpen((v) => !v);
          }}
          isEmbedded={isEmbedded}
          isMobileHost={Boolean(config.isMobile)}
          isMaximized={config.maximized}
          onMinimize={() => bridgeRef.current?.requestMinimize()}
          onToggleMaximize={() =>
            config.maximized
              ? bridgeRef.current?.requestRestore()
              : bridgeRef.current?.requestMaximize()
          }
          onClose={() => bridgeRef.current?.requestClose()}
          copy={copy}
        />

        <main className="cg-messages" aria-live="polite">
          {turns.length === 0 ? (
            <WelcomeScreen
              language={config.language}
              copy={copy}
              selectedCategory={selectedCategory}
              showCategories={featureSet.has("categories")}
              hasSnakebiteDocs={hasSnakebiteDocs}
              onSelectCategory={setSelectedCategory}
              onAskQuestion={(q, hazard) => handleSendText(q, hazard)}
            />
          ) : (
            <div className="cg-turns-list">
              {turns.map((turn, idx) => (
                <MessageBubble
                  key={turn.id}
                  turn={turn}
                  isLatest={idx === turns.length - 1}
                  language={config.language}
                  copy={copy}
                  showCitations={featureSet.has("citations")}
                  showFeedback={featureSet.has("feedback")}
                  ttsEnabled={featureSet.has("tts") && ttsSupported}
                  isSpeakingThis={speakingTurnId === turn.id}
                  onToggleSpeak={handleToggleSpeak}
                  onFeedback={handleFeedback}
                  onRegenerate={(t) => executeQuery(t.id, t.question, t.hazard, true)}
                  onRetry={(t) => executeQuery(t.id, t.question, t.hazard, true)}
                  onFollowUp={(q, hazard) => handleSendText(q, hazard)}
                />
              ))}
              <div ref={messagesEndRef} />
            </div>
          )}
        </main>

        <MessageComposer
          value={draft}
          onChange={setDraft}
          onSend={() => handleSendText(draft)}
          onStop={handleStop}
          isLoading={isLoading}
          activeCategoryLabel={activeCategoryObj ? activeCategoryObj.labels[uiLang] : null}
          onClearCategory={() => setSelectedCategory(null)}
          voiceFeatureEnabled={featureSet.has("voice")}
          voiceSupported={voiceSupported}
          isListening={isListening}
          voiceNotice={voiceNotice}
          onToggleVoice={handleToggleVoice}
          inputRef={inputRef}
          copy={copy}
        />

        <HistoryDrawer
          open={historyOpen}
          conversations={conversations}
          activeId={conversationId}
          statelessMode={statelessMode}
          copy={copy}
          onClose={() => setHistoryOpen(false)}
          onSelect={handleSelectConversation}
          onDelete={handleDeleteConversation}
          onNewChat={handleNewChat}
        />
      </div>
    </div>
  );
};
