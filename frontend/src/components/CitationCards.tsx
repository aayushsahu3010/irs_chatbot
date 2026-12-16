import React, { useState } from "react";
import type { UiCopy } from "../i18n";
import type { SourceCitation } from "../types";
import { ChevronDownIcon, ExternalLinkIcon, FileTextIcon } from "./Icons";

interface CitationCardsProps {
  sources: SourceCitation[];
  copy: UiCopy;
  highlightedNumber?: number | null;
}

export const CitationCards: React.FC<CitationCardsProps> = ({
  sources,
  copy,
  highlightedNumber,
}) => {
  const [groupExpanded, setGroupExpanded] = useState(false);
  const [expandedItems, setExpandedItems] = useState<Record<number, boolean>>({});

  if (!sources.length) return null;

  const toggleItem = (num: number) => {
    setExpandedItems((prev) => ({ ...prev, [num]: !prev[num] }));
  };

  return (
    <div className="cg-citations">
      <button
        type="button"
        className="cg-citations-toggle"
        aria-expanded={groupExpanded || Boolean(highlightedNumber)}
        onClick={() => setGroupExpanded((v) => !v)}
      >
        <span className="cg-citations-toggle-left">
          <FileTextIcon size={14} />
          <span>
            {copy.sourcesLabel} ({sources.length})
          </span>
        </span>
        <span
          className={`cg-chevron ${groupExpanded || highlightedNumber ? "cg-chevron--open" : ""}`}
        >
          <ChevronDownIcon size={14} />
        </span>
      </button>

      {(groupExpanded || highlightedNumber != null) && (
        <div className="cg-citations-list">
          {sources.map((src) => {
            const isItemOpen =
              Boolean(expandedItems[src.number]) || highlightedNumber === src.number;
            const metaParts = [
              src.authority,
              src.page ? `${copy.pageLabel} ${src.page}` : src.section || null,
              src.effective_on ? `${copy.effectiveLabel}: ${src.effective_on}` : null,
            ].filter(Boolean);

            return (
              <div
                key={`${src.number}-${src.title}`}
                className={`cg-citation-card ${
                  highlightedNumber === src.number ? "cg-citation-card--highlight" : ""
                }`}
              >
                <div className="cg-citation-head">
                  <button
                    type="button"
                    className="cg-citation-summary-btn"
                    aria-expanded={isItemOpen}
                    onClick={() => toggleItem(src.number)}
                  >
                    <span className="cg-citation-num">[{src.number}]</span>
                    <span className="cg-citation-info">
                      <span className="cg-citation-title">{src.title}</span>
                      {metaParts.length > 0 && (
                        <span className="cg-citation-meta">{metaParts.join(" · ")}</span>
                      )}
                    </span>
                    <span className={`cg-chevron ${isItemOpen ? "cg-chevron--open" : ""}`}>
                      <ChevronDownIcon size={13} />
                    </span>
                  </button>
                </div>

                {isItemOpen && (
                  <div className="cg-citation-body">
                    {src.excerpt && (
                      <blockquote className="cg-citation-excerpt" aria-label={copy.supportingExcerpt}>
                        {src.excerpt}
                      </blockquote>
                    )}
                    {src.url && (
                      <div className="cg-citation-footer">
                        <a
                          href={src.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="cg-citation-link"
                        >
                          <span>{copy.viewSource}</span>
                          <ExternalLinkIcon size={12} />
                        </a>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
