import React from "react";
import {
  DEFAULT_SUGGESTIONS,
  DISASTER_CATEGORIES,
  getCategoryById,
} from "../categories";
import { resolveUiLanguage, type UiCopy } from "../i18n";
import type { ApiHazard, CategoryId, LanguageCode } from "../types";
import { CategoryIcon, EmblemIcon } from "./Icons";

interface WelcomeScreenProps {
  language: LanguageCode;
  copy: UiCopy;
  selectedCategory: CategoryId | null;
  showCategories: boolean;
  hasSnakebiteDocs: boolean;
  onSelectCategory: (category: CategoryId | null) => void;
  onAskQuestion: (question: string, hazard: ApiHazard | null) => void;
}

export const WelcomeScreen: React.FC<WelcomeScreenProps> = ({
  language,
  copy,
  selectedCategory,
  showCategories,
  hasSnakebiteDocs,
  onSelectCategory,
  onAskQuestion,
}) => {
  const uiLang = resolveUiLanguage(language);
  const activeCat = getCategoryById(selectedCategory);

  const suggestions = activeCat
    ? activeCat.prompts[uiLang].map((text) => ({
        text,
        hazard: activeCat.apiHazard,
      }))
    : DEFAULT_SUGGESTIONS[language];

  return (
    <section className="cg-welcome" aria-label={copy.welcomeHeading}>
      <div className="cg-welcome-intro">
        <div className="cg-welcome-badge" aria-hidden="true">
          <EmblemIcon size={20} />
        </div>
        <div className="cg-welcome-text">
          <h2 className="cg-welcome-heading">{copy.welcomeHeading}</h2>
          <p className="cg-welcome-sub">{copy.welcomeSubtext}</p>
          <p className="cg-welcome-note">{copy.capabilitiesNote}</p>
        </div>
      </div>

      {showCategories && (
        <div className="cg-welcome-section">
          <div className="cg-section-header">
            <span className="cg-section-label">{copy.categoriesHeading}</span>
            {selectedCategory && (
              <button
                type="button"
                className="cg-text-link"
                onClick={() => onSelectCategory(null)}
              >
                {copy.backToAllTopics}
              </button>
            )}
          </div>
          <div className="cg-category-grid" role="group" aria-label={copy.categoriesHeading}>
            {DISASTER_CATEGORIES.map((cat) => {
              const isSelected = selectedCategory === cat.id;
              return (
                <button
                  key={cat.id}
                  type="button"
                  className={`cg-category-chip ${isSelected ? "cg-category-chip--active" : ""}`}
                  aria-pressed={isSelected}
                  onClick={() => onSelectCategory(isSelected ? null : cat.id)}
                >
                  <CategoryIcon id={cat.id} size={14} />
                  <span>{cat.labels[uiLang]}</span>
                </button>
              );
            })}
          </div>
          {selectedCategory === "snakebite" && (
            <p className="cg-category-hint">
              {hasSnakebiteDocs ? copy.snakebiteAvailableNote : copy.snakebiteUnavailableNote}
            </p>
          )}
          {selectedCategory === "incident-info" && (
            <p className="cg-category-hint">{copy.incidentInfoNote}</p>
          )}
        </div>
      )}

      <div className="cg-welcome-section">
        <span className="cg-section-label">{copy.suggestedHeading}</span>
        <div className="cg-suggestions-list">
          {suggestions.map((item) => (
            <button
              key={item.text}
              type="button"
              className="cg-suggestion-btn"
              onClick={() => onAskQuestion(item.text, item.hazard)}
            >
              {item.text}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
};
