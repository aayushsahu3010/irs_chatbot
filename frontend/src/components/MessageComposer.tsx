import React, { useEffect, useRef } from "react";
import type { UiCopy } from "../i18n";
import { CloseIcon, MicIcon, MicOffIcon, SendIcon, StopIcon } from "./Icons";

interface MessageComposerProps {
  value: string;
  onChange: (next: string) => void;
  onSend: () => void;
  onStop: () => void;
  isLoading: boolean;
  activeCategoryLabel: string | null;
  onClearCategory: () => void;
  voiceFeatureEnabled: boolean;
  voiceSupported: boolean;
  isListening: boolean;
  voiceNotice: string | null;
  onToggleVoice: () => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  copy: UiCopy;
}

const MAX_LENGTH = 1500;

export const MessageComposer: React.FC<MessageComposerProps> = ({
  value,
  onChange,
  onSend,
  onStop,
  isLoading,
  activeCategoryLabel,
  onClearCategory,
  voiceFeatureEnabled,
  voiceSupported,
  isListening,
  voiceNotice,
  onToggleVoice,
  inputRef,
  copy,
}) => {
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  }, [value, inputRef]);

  const trimmed = value.trim();
  const canSend = trimmed.length > 0 && !isLoading;
  const remaining = MAX_LENGTH - value.length;

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (canSend) {
        onSend();
      }
    }
  };

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (canSend) {
      onSend();
    }
  };

  return (
    <footer className="cg-composer-wrap">
      {(activeCategoryLabel || isListening || voiceNotice) && (
        <div className="cg-composer-meta">
          {activeCategoryLabel && (
            <span className="cg-active-filter">
              <span>
                {copy.activeFilterPrefix}: <strong>{activeCategoryLabel}</strong>
              </span>
              <button
                type="button"
                className="cg-active-filter-clear"
                onClick={onClearCategory}
                aria-label={copy.clearFilter}
                title={copy.clearFilter}
              >
                <CloseIcon size={12} />
              </button>
            </span>
          )}
          {isListening && (
            <span className="cg-voice-status" role="status">
              {copy.listeningStatus}
            </span>
          )}
          {!isListening && voiceNotice && (
            <span className="cg-voice-notice" role="status">
              {voiceNotice}
            </span>
          )}
        </div>
      )}

      <form ref={formRef} className="cg-composer" onSubmit={handleSubmit}>
        <textarea
          ref={inputRef}
          className="cg-composer-input"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={copy.inputPlaceholder}
          aria-label={copy.inputPlaceholder}
          maxLength={MAX_LENGTH}
          rows={1}
          disabled={isLoading}
        />

        <div className="cg-composer-actions">
          {voiceFeatureEnabled && (
            <button
              type="button"
              className={`cg-composer-btn cg-composer-btn--mic ${
                isListening ? "cg-composer-btn--recording" : ""
              }`}
              onClick={onToggleVoice}
              disabled={isLoading || !voiceSupported}
              title={
                !voiceSupported
                  ? copy.micUnavailable
                  : isListening
                    ? copy.micStop
                    : `${copy.micStart} (${copy.micDisclosure})`
              }
              aria-label={isListening ? copy.micStop : copy.micStart}
              aria-pressed={isListening}
            >
              {voiceSupported ? <MicIcon size={17} /> : <MicOffIcon size={17} />}
            </button>
          )}

          {isLoading ? (
            <button
              type="button"
              className="cg-composer-btn cg-composer-btn--stop"
              onClick={onStop}
              aria-label={copy.stop}
              title={copy.stop}
            >
              <StopIcon size={16} />
            </button>
          ) : (
            <button
              type="submit"
              className="cg-composer-btn cg-composer-btn--send"
              disabled={!canSend}
              aria-label={copy.send}
              title={copy.send}
            >
              <SendIcon size={17} />
            </button>
          )}
        </div>
      </form>

      <div className="cg-composer-footer">
        <span className="cg-footer-note">{copy.footerNotice}</span>
        {remaining <= 250 && (
          <span className="cg-char-count">
            {remaining} {copy.charLimitWarning}
          </span>
        )}
      </div>
    </footer>
  );
};
