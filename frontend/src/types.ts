export type LanguageCode = "auto" | "en" | "hi" | "hinglish";
export type ResolvedLanguage = "en" | "hi" | "hinglish";

export type CategoryId =
  | "flood"
  | "drought"
  | "heat-wave"
  | "cold-wave"
  | "thunderstorm"
  | "lightning"
  | "snakebite"
  | "safety-guidelines"
  | "incident-info";

export type ApiHazard =
  | "flood"
  | "drought"
  | "heat-wave"
  | "cold-wave"
  | "thunderstorm"
  | "lightning"
  | "snakebite";

export interface SourceCitation {
  number: number;
  title: string;
  authority: string;
  document_id?: string;
  version_id?: string;
  excerpt: string;
  page?: number | null;
  section?: string | null;
  published_on?: string | null;
  effective_on?: string | null;
  url: string;
}

export interface ChartPayload {
  title: string;
  unit?: string;
  items: Array<{ label: string; value: number }>;
}

export interface ChatApiResponse {
  status:
    | "answered"
    | "conversational"
    | "domain_redirect"
    | "insufficient_evidence"
    | "approved_live_source_required"
    | "emergency_guidance"
    | "source_unavailable"
    | "service_unavailable"
    | "rate_limited";
  language: ResolvedLanguage;
  answer: string;
  sources: SourceCitation[];
  emergency_contacts?: Array<{ number: string; label: string; source_url: string }>;
  emergency_followup?: string;
  answer_mode?: "refined" | "validated_summary" | "verbatim" | "related_excerpts";
  topic?: ApiHazard | null;
  chart?: ChartPayload;
  error?: string;
  retry_after?: number;
}

export interface ChatTurn {
  id: string;
  question: string;
  hazard: ApiHazard | null;
  status: "pending" | "done" | "error" | "cancelled";
  response?: ChatApiResponse;
  errorMessage?: string;
  feedback?: 1 | -1 | null;
  createdAt: number;
}

export interface DocumentCatalogItem {
  document_id: string;
  title: string;
  hazard: string;
  authority: string;
  id: string;
  state: string;
  filename: string;
  language: string;
}

export interface ConversationSummary {
  id: string;
  title: string | null;
  updated_at: string;
}

export interface ConversationMessageRow {
  question: string;
  response: ChatApiResponse;
}

export type ServiceHealth = "checking" | "online" | "degraded" | "offline";

export type WidgetFeature =
  | "voice"
  | "tts"
  | "feedback"
  | "citations"
  | "categories"
  | "history";

export interface WidgetConfig {
  title: string;
  subtitle: string;
  logo: string;
  theme: string;
  language: LanguageCode;
  tenant: string;
  features: WidgetFeature[];
  maximized: boolean;
  open: boolean;
  isMobile?: boolean;
  expandable?: boolean;
  welcome?: { welcomeHeading?: string; welcomeSubtext?: string };
  suggestions?: Array<{ text: string; hazard: null }>;
}
