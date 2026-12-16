import React, { useEffect, useRef } from "react";
import type { UiCopy } from "../i18n";
import type { ConversationSummary } from "../types";
import { CloseIcon, PlusIcon, TrashIcon } from "./Icons";

interface HistoryDrawerProps {
  open: boolean;
  conversations: ConversationSummary[];
  activeId: string | null;
  statelessMode: boolean;
  copy: UiCopy;
  onClose: () => void;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onNewChat: () => void;
}

export const HistoryDrawer: React.FC<HistoryDrawerProps> = ({
  open,
  conversations,
  activeId,
  statelessMode,
  copy,
  onClose,
  onSelect,
  onDelete,
  onNewChat,
}) => {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement;
    closeRef.current?.focus();
    return () => { if (previous instanceof HTMLElement && previous.isConnected) previous.focus(); };
  }, [open]);
  if (!open) return null;

  const panel = (
      <aside
        className="cg-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={copy.historyTitle}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            onClose();
          }
          if (event.key !== "Tab") return;
          const buttons = event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)");
          const first = buttons[0];
          const last = buttons[buttons.length - 1];
          if (event.shiftKey && event.target === first) {
            event.preventDefault();
            last?.focus();
          } else if (!event.shiftKey && event.target === last) {
            event.preventDefault();
            first?.focus();
          }
        }}
      >
        <div className="cg-drawer-header">
          <h2 className="cg-drawer-title">{copy.historyTitle}</h2>
          <button
            type="button"
            className="cg-drawer-close"
            ref={closeRef}
            onClick={onClose}
            aria-label={copy.close}
          >
            <CloseIcon size={16} />
          </button>
        </div>

        <div className="cg-drawer-body">
          <button
            type="button"
            className="cg-drawer-new-btn"
            onClick={() => {
              onNewChat();
              onClose();
            }}
          >
            <PlusIcon size={15} />
            <span>{copy.newChat}</span>
          </button>

          {statelessMode && <p className="cg-drawer-note">{copy.historyStatelessNote}</p>}

          {conversations.length === 0 ? (
            <p className="cg-drawer-empty">{copy.historyEmpty}</p>
          ) : (
            <ul className="cg-drawer-list">
              {conversations.map((item) => {
                const isActive = item.id === activeId;
                return (
                  <li
                    key={item.id}
                    className={`cg-drawer-item ${isActive ? "cg-drawer-item--active" : ""}`}
                  >
                    <button
                      type="button"
                      className="cg-drawer-item-btn"
                      onClick={() => {
                        onSelect(item.id);
                        onClose();
                      }}
                    >
                      <span className="cg-drawer-item-title">
                        {item.title || copy.newChat}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="cg-drawer-delete-btn"
                      aria-label={copy.deleteConversation}
                      title={copy.deleteConversation}
                      onClick={() => onDelete(item.id)}
                    >
                      <TrashIcon size={14} />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </aside>
  );
  return <div className="cg-drawer-backdrop" onClick={onClose}>{panel}</div>;
};
