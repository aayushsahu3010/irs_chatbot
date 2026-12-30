import React from "react";
import {
  DEFAULT_SUGGESTIONS,
  type CategoryDefinition,
} from "../categories";
import { resolveUiLanguage, type UiCopy } from "../i18n";
import type { ApiHazard, CategoryId, LanguageCode } from "../types";
import { CategoryIcon } from "./Icons";

interface WelcomeScreenProps {
  language: LanguageCode;
  copy: UiCopy;
  selectedCategory: CategoryId | null;
  showCategories: boolean;
  topics: CategoryDefinition[];
  configuredSuggestions?: Array<{ text: string; hazard: ApiHazard | null }>;
  onSelectCategory: (category: CategoryId | null) => void;
  onAskQuestion: (question: string, hazard: ApiHazard | null) => void;
}

export const WelcomeScreen: React.FC<WelcomeScreenProps> = ({
  language,
  copy,
  selectedCategory,
  showCategories,
  topics,
  configuredSuggestions,
  onSelectCategory,
  onAskQuestion,
}) => {
  const uiLang = resolveUiLanguage(language);
  const activeCat = topics.find((topic) => topic.id === selectedCategory);

  const suggestions = activeCat
    ? activeCat.prompts[uiLang].map((text) => ({
        text,
        hazard: activeCat.apiHazard,
      }))
    : [...(configuredSuggestions ?? []), ...DEFAULT_SUGGESTIONS[language]]
        .filter((item, index, items) => items.findIndex((candidate) => candidate.text === item.text) === index)
        .filter((item) => item.hazard === null || topics.some((topic) => topic.apiHazard === item.hazard))
        .slice(0, language === "auto" ? 6 : 4);

  return (
    <section className="cg-welcome" aria-label={copy.welcomeHeading}>
      <div className="cg-welcome-intro">
        <div className="cg-welcome-text">
          <h2 className="cg-welcome-heading">{copy.welcomeHeading}</h2>
          <p className="cg-welcome-sub">{copy.welcomeSubtext}</p>
          <p className="cg-welcome-note">{copy.capabilitiesNote}</p>
        </div>
      </div>

      {showCategories && topics.length > 0 && (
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
            {topics.map((cat) => {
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
        </div>
      )}

      {suggestions.length > 0 && <div className="cg-welcome-section">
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
      </div>}
    </section>
  );
};
