import type {
  ApiHazard,
  ChatApiResponse,
  ConversationMessageRow,
  ConversationSummary,
  DocumentCatalogItem,
  LanguageCode,
  ServiceHealth,
} from "./types";

const REQUEST_HEADERS: Record<string, string> = {
  "Content-Type": "application/json",
  "X-Disaster-Request": "1",
};

export class ApiError extends Error {
  status: number;
  code: string;
  retryAfter?: number;

  constructor(message: string, status: number, code = "api_error", retryAfter?: number) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

export async function checkServiceHealth(signal?: AbortSignal): Promise<ServiceHealth> {
  try {
    const response = await fetch("/health/ready", {
      method: "GET",
      cache: "no-store",
      signal,
    });
    return response.ok ? "online" : "offline";
  } catch {
    return "offline";
  }
}

export async function fetchApprovedDocuments(signal?: AbortSignal): Promise<DocumentCatalogItem[]> {
  try {
    const response = await fetch("/api/documents", {
      method: "GET",
      cache: "no-store",
      signal,
    });
    if (!response.ok) return [];
    const data = await response.json();
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

export async function listConversations(): Promise<ConversationSummary[] | null> {
  try {
    const response = await fetch("/api/conversations", {
      method: "GET",
      cache: "no-store",
    });
    if (!response.ok) return null;
    const data = await response.json();
    return Array.isArray(data) ? data : [];
  } catch {
    return null;
  }
}

export async function createConversation(): Promise<{ id: string; persistent: boolean }> {
  const response = await fetch("/api/conversations", {
    method: "POST",
    headers: REQUEST_HEADERS,
  });
  if (!response.ok) {
    throw new ApiError("Could not start conversation", response.status);
  }
  const payload = await response.json();
  const id = String(payload.id || "");
  // Verify cookie-scoped session persistence (cross-origin iframes may block 3rd-party cookies).
  try {
    const probe = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {
      method: "GET",
      cache: "no-store",
    });
    return { id, persistent: probe.ok };
  } catch {
    return { id, persistent: false };
  }
}

export async function fetchConversationHistory(id: string): Promise<ConversationMessageRow[]> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {
    method: "GET",
    cache: "no-store",
  });
  if (!response.ok) {
    throw new ApiError("Could not load conversation", response.status);
  }
  const data = await response.json();
  return Array.isArray(data) ? data : [];
}

export async function deleteConversationById(id: string): Promise<void> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: REQUEST_HEADERS,
  });
  if (!response.ok) {
    throw new ApiError("Could not delete conversation", response.status);
  }
}

export interface SendChatParams {
  question: string;
  language: LanguageCode;
  hazard: ApiHazard | null;
  conversationId?: string | null;
  previousQuestion?: string;
  signal?: AbortSignal;
}

export async function sendChatQuery(params: SendChatParams): Promise<ChatApiResponse> {
  const body: Record<string, unknown> = {
    question: params.question,
    language: params.language,
    hazard: params.hazard,
    document_ids: [],
  };
  if (params.conversationId) {
    body.conversation_id = params.conversationId;
  } else if (params.previousQuestion) {
    body.previous_question = params.previousQuestion.slice(0, 1500);
  }

  const response = await fetch("/api/chat", {
    method: "POST",
    headers: REQUEST_HEADERS,
    body: JSON.stringify(body),
    signal: params.signal,
  });

  let data: Partial<ChatApiResponse> = {};
  try {
    data = await response.json();
  } catch {
    data = {};
  }

  if (!response.ok) {
    const code =
      response.status === 429
        ? "rate_limited"
        : response.status === 409
          ? "source_unavailable"
          : response.status === 504
            ? "timeout"
            : response.status === 503
              ? "service_unavailable"
              : response.status === 404
                ? "conversation_missing"
                : "api_error";
    const retryAfter =
      typeof data.retry_after === "number"
        ? data.retry_after
        : Number(response.headers.get("Retry-After")) || undefined;
    throw new ApiError(
      data.error || "Request failed",
      response.status,
      code,
      retryAfter
    );
  }

  return {
    status: data.status || "answered",
    language: data.language || "en",
    answer: data.answer || "",
    sources: Array.isArray(data.sources) ? data.sources : [],
    emergency_contacts: Array.isArray(data.emergency_contacts) ? data.emergency_contacts : undefined,
    emergency_followup: data.emergency_followup,
    answer_mode: data.answer_mode,
    topic: data.topic,
    chart: data.chart,
  };
}

export async function submitFeedback(rating: 1 | -1): Promise<void> {
  const response = await fetch("/api/feedback", {
    method: "POST",
    headers: REQUEST_HEADERS,
    body: JSON.stringify({ rating }),
  });
  if (!response.ok) {
    throw new ApiError("Feedback failed", response.status);
  }
}
