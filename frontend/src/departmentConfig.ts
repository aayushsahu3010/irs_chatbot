import type { UiCopy } from "./i18n";
import type { ApiHazard, CategoryId, LanguageCode, ResolvedLanguage, WidgetFeature } from "./types";

export interface DepartmentConfig {
  title: string;
  subtitle: string;
  logo: string;
  theme: string;
  languages: LanguageCode[];
  features: WidgetFeature[];
  topics?: CategoryId[];
  suggestions?: Partial<Record<LanguageCode, Array<{ text: string; hazard: ApiHazard | null }>>>;
  copy?: Partial<Record<ResolvedLanguage, Partial<UiCopy>>>;
}

export const DEPARTMENT_CONFIG: DepartmentConfig = {
  title: "CG Disaster Sahayak",
  subtitle: "Chhattisgarh Disaster Management",
  logo: "",
  theme: "#174C90",
  languages: ["auto", "en", "hi", "hinglish"],
  features: ["tts", "feedback", "citations", "categories", "history"],
};
