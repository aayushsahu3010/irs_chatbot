# Conversational response review

## Root causes

- A question that named a hazard could still search the entire collection when the topic chip was empty. The baseline Hinglish lightning question cited a flood passage. Explicit hazard wording now scopes retrieval, including the existing Thunderstorm catalog mapping for Lightning.
- Evidence review sometimes discarded an otherwise usable response because another proposed quote failed verification. The backend now drops the invalid quote and still requires evidence from each selected document in a comparison.
- Table evidence forced extractive output. Tables with figures still preserve their exact wording and quantities. Other table evidence can be rewritten and reviewed. The structured-answer parser accepts validated inline markers as well as citation arrays and keeps only the cited sources in the final response.
- The widget chose follow-ups from the display language and topic chip. It now uses the response language and the topic backed by the cited documents. It suppresses unrelated suggestions on unsupported, live and emergency replies.

## Before and after

The same questions were sent through the local chat API before and after the changes on 16 December 2026. Timings are single end-to-end observations and include retrieval and model calls.

| Question | Before | After |
|---|---|---|
| Bijli girne par documents mein kya guidance hai? | English flood excerpt with a Hinglish heading, 1.52 s | Reviewed Roman-script Hinglish answer with six Lightning citations, 2.59 s |
| लू से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं? | Insufficient evidence, 2.30 s | Hindi source excerpts with six Heat Wave citations, 1.51 s |
| What is a heat wave? | Insufficient evidence, 1.33 s | Reviewed English definition with one citation, 1.60 s |
| What is the capital of France? | Insufficient evidence, 1.02 s | Insufficient evidence, 0.71 s |
| I am trapped | Emergency routing, 0.02 s | Emergency routing, 0.01 s |

All citations shown in the after checks opened with HTTP 200. A question asking whether there was a heat-wave warning in Raipur today required an authorized live source and returned zero document citations. A live Chrome run clicked the Roman-script Hinglish outdoor lightning follow-up chip in the same conversation. The initial answer and the clicked follow-up both returned reviewed Hinglish answers scoped to Lightning.

## Implementation

- `disaster_app/answers.py` applies topic scope, filters evidence, reviews localized answers, validates citations and logs the response mode, phase durations and fallback reason without recording document or query text in those diagnostic events.
- `disaster_app/language.py` preserves the latest topic’s language for short neutral follow-ups in Auto mode.
- `frontend/src/categories.ts`, `frontend/src/components/MessageBubble.tsx`, `frontend/src/i18n.ts`, `frontend/src/api.ts` and `frontend/src/types.ts` display topic-specific follow-up chips and identify source excerpts in their original language.
- `tests/test_disaster.py` covers structured citations, ordered replies and approved-source validation. The existing browser suite covers embedded, responsive and Markdown rendering behavior.

## Remaining limitations

The app still uses RackRoom for answer generation and local Ollama for BGE-M3 embeddings. The tested English and Hinglish answers passed summary review, while the Hindi example used the supported original-language fallback. Reviewed summaries still require an evidence-selection call and a separate review call, with reranking when enabled. Follow-up suggestions use the existing department-specific prompt catalog, and generalization beyond this evaluation requires a larger multilingual test set. Live alerts still require an authorized live data source.
