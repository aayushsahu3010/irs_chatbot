import React from "react";
import type { UiCopy } from "../i18n";
import type { LanguageCode, ServiceHealth } from "../types";
import {
  CloseIcon,
  EmblemIcon,
  HistoryIcon,
  MaximizeIcon,
  MinimizeIcon,
  PlusIcon,
  RestoreIcon,
} from "./Icons";

interface ChatHeaderProps {
  title: string;
  subtitle: string;
  logo: string;
  health: ServiceHealth;
  language: LanguageCode;
  languages: LanguageCode[];
  onLanguageChange: (lang: LanguageCode) => void;
  onNewChat: () => void;
  showHistoryButton: boolean;
  historyExpanded: boolean;
  onToggleHistory: () => void;
  isMobileHost?: boolean;
  expandable?: boolean;
  isMaximized: boolean;
  onMinimize: () => void;
  onToggleMaximize: () => void;
  onClose: () => void;
  copy: UiCopy;
}

export const ChatHeader: React.FC<ChatHeaderProps> = ({
  title,
  subtitle,
  logo,
  health,
  language,
  languages,
  onLanguageChange,
  onNewChat,
  showHistoryButton,
  historyExpanded,
  onToggleHistory,
  isMobileHost = false,
  expandable = true,
  isMaximized,
  onMinimize,
  onToggleMaximize,
  onClose,
  copy,
}) => {
  const healthLabel =
    health === "online"
      ? copy.serviceOnline
      : health === "offline"
        ? copy.serviceOffline
        : copy.serviceChecking;

  const healthClass =
    health === "online"
      ? "cg-status-dot cg-status-dot--online"
      : health === "offline"
        ? "cg-status-dot cg-status-dot--offline"
        : "cg-status-dot cg-status-dot--checking";

  return (
    <header className="cg-header">
      <div className="cg-header-brand">
        <div className="cg-header-logo" aria-hidden="true">
          {logo ? <img src={logo} alt="" className="cg-header-logo-img" /> : <EmblemIcon size={20} />}
        </div>
        <div className="cg-header-titles">
          <div className="cg-header-title-row">
            <h1 className="cg-header-title">{title}</h1>
            <span
              className={healthClass}
              title={healthLabel}
              aria-label={healthLabel}
              role="status"
            />
          </div>
          <p className="cg-header-subtitle">{subtitle}</p>
        </div>
      </div>

      <div className="cg-header-actions">
        <label className="cg-lang-wrap">
          <span className="cg-sr-only">{copy.languageLabel}</span>
          <select
            className="cg-lang-select"
            value={language}
            onChange={(e) => onLanguageChange(e.target.value as LanguageCode)}
            aria-label={copy.languageLabel}
          >
            {[...new Set([...languages, language])].map((code) => (
              <option key={code} value={code}>
                {copy.languageOptions[code]}
              </option>
            ))}
          </select>
        </label>

        {showHistoryButton && (
          <button
            type="button"
            className="cg-icon-btn"
            onClick={onToggleHistory}
            title={copy.history}
            aria-label={copy.history}
            aria-expanded={historyExpanded}
          >
            <HistoryIcon size={16} />
          </button>
        )}

        <button
          type="button"
          className="cg-icon-btn"
          onClick={onNewChat}
          title={copy.newChat}
          aria-label={copy.newChat}
        >
          <PlusIcon size={16} />
        </button>
            <button
              type="button"
              className="cg-icon-btn"
              onClick={onMinimize}
              title={copy.minimize}
              aria-label={copy.minimize}
            >
              <MinimizeIcon size={16} />
            </button>
            {!isMobileHost && expandable && (
              <button
                type="button"
                className="cg-icon-btn"
                onClick={onToggleMaximize}
                title={isMaximized ? copy.restore : copy.maximize}
                aria-label={isMaximized ? copy.restore : copy.maximize}
              >
                {isMaximized ? <RestoreIcon size={15} /> : <MaximizeIcon size={15} />}
              </button>
            )}
            <button
              type="button"
              className="cg-icon-btn"
              onClick={onClose}
              title={copy.close}
              aria-label={copy.close}
            >
              <CloseIcon size={16} />
            </button>
      </div>
    </header>
  );
};
