import React, { useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { getFollowUpSuggestions } from "../categories";
import { getUiCopy, type UiCopy } from "../i18n";
import type { ApiHazard, ChartPayload, ChatTurn, LanguageCode } from "../types";
import { CitationCards } from "./CitationCards";
import {
  AlertTriangleIcon,
  CheckIcon,
  CopyIcon,
  EmblemIcon,
  RefreshIcon,
  ThumbDownIcon,
  ThumbUpIcon,
  VolumeIcon,
} from "./Icons";

interface MessageBubbleProps {
  turn: ChatTurn;
  isLatest: boolean;
  language: LanguageCode;
  copy: UiCopy;
  showCitations: boolean;
  showFeedback: boolean;
  ttsEnabled: boolean;
  isSpeakingThis: boolean;
  onToggleSpeak: (turnId: string, text: string, lang: LanguageCode) => void;
  onFeedback: (turnId: string, rating: 1 | -1) => void;
  onRegenerate: (turn: ChatTurn) => void;
  onRetry: (turn: ChatTurn) => void;
  onFollowUp: (question: string, hazard: ApiHazard | null) => void;
}

const AuthorizedChart: React.FC<{ chart: ChartPayload }> = ({ chart }) => {
  if (!chart.items || chart.items.length === 0) return null;
  const maxVal = Math.max(...chart.items.map((i) => Math.max(0, i.value)), 1);
  return (
    <figure className="cg-chart" aria-label={chart.title}>
      <figcaption className="cg-chart-title">
        {chart.title}
        {chart.unit ? ` (${chart.unit})` : ""}
      </figcaption>
      <div className="cg-chart-bars">
        {chart.items.map((item) => {
          const pct = Math.max(2, Math.round((Math.max(0, item.value) / maxVal) * 100));
          return (
            <div key={item.label} className="cg-chart-row">
              <span className="cg-chart-label" title={item.label}>
                {item.label}
              </span>
              <div className="cg-chart-track">
                <div className="cg-chart-fill" style={{ width: `${pct}%` }} />
              </div>
              <span className="cg-chart-val">{item.value}</span>
            </div>
          );
        })}
      </div>
    </figure>
  );
};

export const MessageBubble: React.FC<MessageBubbleProps> = ({
  turn,
  isLatest,
  language,
  copy,
  showCitations,
  showFeedback,
  ttsEnabled,
  isSpeakingThis,
  onToggleSpeak,
  onFeedback,
  onRegenerate,
  onRetry,
  onFollowUp,
}) => {
  const [copied, setCopied] = useState(false);
  const [highlightedSource, setHighlightedSource] = useState<number | null>(null);
  const renderedAnswer = useRef<HTMLDivElement>(null);

  const response = turn.response;
  const answerText = response?.answer || "";
  const answerLang = response?.language || "en";
  const emergencyCopy = getUiCopy(answerLang);
  const emergencyContacts = response?.status === "emergency_guidance"
    ? (response.emergency_contacts ?? []).filter((contact) => /^[0-9]{3,4}$/.test(contact.number))
    : [];
  const contactSources = [...new Set(emergencyContacts.map((contact) => contact.source_url))]
    .filter((url) => typeof url === "string" && url.startsWith("https://"));
  const langAttr = answerLang === "hi" ? "hi" : answerLang === "hinglish" ? "hi-Latn" : "en";
  const sourceNumbers = new Set((response?.sources || []).map((s) => s.number));

  const handleCopy = async () => {
    if (!answerText) return;
    try {
      await navigator.clipboard.writeText(emergencyContacts.length
        ? renderedAnswer.current?.innerText ?? answerText
        : answerText);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard blocked in restricted frame
    }
  };

  // Replace [1] style citation markers with interactive citation buttons in markdown paragraphs
  const renderWithCitations = (children: React.ReactNode): React.ReactNode => {
    return React.Children.map(children, (child) => {
      if (typeof child !== "string" || sourceNumbers.size === 0) {
        return child;
      }
      const parts = child.split(/(\[\d+\])/g);
      return parts.map((part, idx) => {
        const match = /^\[(\d+)\]$/.exec(part);
        if (match) {
          const num = Number(match[1]);
          if (sourceNumbers.has(num)) {
            return (
              <button
                key={`${idx}-${num}`}
                type="button"
                className="cg-inline-cite"
                onClick={() => setHighlightedSource((prev) => (prev === num ? null : num))}
                title={`${copy.sourcesLabel} [${num}]`}
              >
                {part}
              </button>
            );
          }
        }
        return part;
      });
    });
  };

  const statusBanner = (() => {
    if (!response) return null;
    if (response.status === "emergency_guidance") {
      return { tone: "emergency", title: emergencyCopy.emergencyBannerTitle };
    }
    if (response.status === "approved_live_source_required") {
      return { tone: "notice", title: copy.liveSourceNoticeTitle };
    }
    if (response.status === "insufficient_evidence") {
      return { tone: "notice", title: copy.insufficientEvidenceTitle };
    }
    return null;
  })();

  const followUps =
    isLatest && turn.status === "done" && response?.status === "answered" && response.sources.length
      ? getFollowUpSuggestions(response.language, response.topic, turn.question)
      : [];

  return (
    <div className="cg-turn">
      <div className="cg-msg cg-msg--user">
        <div className="cg-bubble cg-bubble--user">{turn.question}</div>
      </div>

      <div className="cg-msg cg-msg--assistant">
        <span className="cg-assistant-mark" aria-hidden="true"><EmblemIcon size={17} /></span>
        {turn.status === "pending" && (
          <div className="cg-bubble cg-bubble--assistant cg-bubble--loading" role="status" aria-live="polite">
            <span className="cg-typing-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span className="cg-loading-text">{copy.searchingStatus}</span>
          </div>
        )}

        {(turn.status === "error" || turn.status === "cancelled") && (
          <div className="cg-bubble cg-bubble--assistant cg-bubble--error" role="alert">
            <div className="cg-status-banner cg-status-banner--error">
              <AlertTriangleIcon size={15} />
              <span>{turn.errorMessage || copy.networkError}</span>
            </div>
            <div className="cg-msg-actions">
              <button type="button" className="cg-action-btn" onClick={() => onRetry(turn)}>
                <RefreshIcon size={13} />
                <span>{copy.retry}</span>
              </button>
            </div>
          </div>
        )}

        {turn.status === "done" && response && (
          <div className="cg-bubble cg-bubble--assistant" lang={langAttr}>
            {statusBanner && (
              <div className={`cg-status-banner cg-status-banner--${statusBanner.tone}`}>
                <AlertTriangleIcon size={15} />
                <span>{statusBanner.title}</span>
              </div>
            )}

            {(response.answer_mode === "verbatim" || response.answer_mode === "related_excerpts") && response.sources.length > 0 && (
              <div className="cg-mode-pill">{copy.verbatimNotice}</div>
            )}

            <div className="cg-markdown" ref={renderedAnswer}>
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  p: ({ children }) => <p>{renderWithCitations(children)}</p>,
                  li: ({ children }) => <li>{renderWithCitations(children)}</li>,
                  table: ({ children }) => (
                    <div className="cg-table-wrap">
                      <table>{children}</table>
                    </div>
                  ),
                  a: ({ href, children }) => (
                    <a href={href} target="_blank" rel="noopener noreferrer">
                      {children}
                    </a>
                  ),
                }}
              >
                {answerText}
              </ReactMarkdown>
              {emergencyContacts.length > 0 && (
                <section className="cg-emergency-contacts" aria-label={emergencyCopy.emergencyContacts}>
                  <strong>{emergencyCopy.emergencyContacts}</strong>
                  <ul>
                    {emergencyContacts.map(({ number, label }) => (
                      <li key={number}><a href={`tel:${number}`}>{number}</a> {label}</li>
                    ))}
                  </ul>
                  {contactSources.map((url) => (
                    <a className="cg-emergency-source" key={url} href={url} target="_blank" rel="noopener noreferrer">
                      {emergencyCopy.emergencyContactSource}
                    </a>
                  ))}
                </section>
              )}
              {response.status === "emergency_guidance" && response.emergency_followup && (
                <p>{response.emergency_followup}</p>
              )}
            </div>

            {response.chart && <AuthorizedChart chart={response.chart} />}

            {showCitations && response.sources.length > 0 && (
              <CitationCards
                sources={response.sources}
                copy={copy}
                highlightedNumber={highlightedSource}
              />
            )}

            <div className="cg-msg-actions">
              <button
                type="button"
                className="cg-action-btn"
                onClick={handleCopy}
                aria-label={copy.copy}
              >
                {copied ? <CheckIcon size={13} /> : <CopyIcon size={13} />}
                <span>{copied ? copy.copied : copy.copy}</span>
              </button>

              {ttsEnabled && (
                <button
                  type="button"
                  className={`cg-action-btn ${isSpeakingThis ? "cg-action-btn--active" : ""}`}
                  onClick={() => onToggleSpeak(turn.id, renderedAnswer.current?.innerText ?? "", answerLang)}
                >
                  <VolumeIcon size={13} />
                  <span>{isSpeakingThis ? copy.stopListening : copy.listen}</span>
                </button>
              )}

              <button
                type="button"
                className="cg-action-btn"
                onClick={() => onRegenerate(turn)}
              >
                <RefreshIcon size={13} />
                <span>{copy.regenerate}</span>
              </button>

              {showFeedback && (
                <div className="cg-feedback-group">
                  <button
                    type="button"
                    className={`cg-icon-action-btn ${turn.feedback === 1 ? "cg-icon-action-btn--up" : ""}`}
                    onClick={() => onFeedback(turn.id, 1)}
                    aria-label={copy.helpful}
                    title={copy.helpful}
                    aria-pressed={turn.feedback === 1}
                  >
                    <ThumbUpIcon size={13} />
                  </button>
                  <button
                    type="button"
                    className={`cg-icon-action-btn ${turn.feedback === -1 ? "cg-icon-action-btn--down" : ""}`}
                    onClick={() => onFeedback(turn.id, -1)}
                    aria-label={copy.notHelpful}
                    title={copy.notHelpful}
                    aria-pressed={turn.feedback === -1}
                  >
                    <ThumbDownIcon size={13} />
                  </button>
                  {turn.feedback != null && (
                    <span className="cg-feedback-saved">{copy.feedbackSaved}</span>
                  )}
                </div>
              )}
            </div>

            {followUps.length > 0 && (
              <div className="cg-followups" aria-label={copy.followUpHeading}>
                {followUps.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    className="cg-followup-chip"
                    onClick={() => onFollowUp(item.query, item.hazard)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
