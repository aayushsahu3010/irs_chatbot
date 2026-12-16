# Disaster chatbot inference validation

## Request path

```mermaid
flowchart LR
    A[Question and conversation context] --> B{Safety routing}
    B -->|Emergency or live information| C[Reviewed guidance or abstention]
    B -->|Document question| D[BGE-M3 embeddings]
    D --> E[PostgreSQL retrieval]
    E --> F[Ollama or RackRoom evidence selection]
    F --> G[Verify evidence and source visibility]
    G --> H[Return excerpts with citations]
```

1. Resolve the question and follow-up context. Emergency and live-information rules run before retrieval.
2. Embed the query variants in one BGE-M3 request. Retrieve with PostgreSQL cosine similarity, lexical and identifier searches, then fuse the rankings within the approved document scope.
3. Use one model call to select evidence. Verify copied text against retrieved passages, require coverage of explicitly selected documents, and render citations using stored source metadata.
4. If inference fails, the app can return labeled related excerpts when a sufficiently specific phrase is shared with the request. Otherwise it returns a timeout or service error. If the model returns unusable evidence, the app abstains.

The previous pipeline performed evidence selection, free-text synthesis and semantic review sequentially. The current path shows the original evidence in full, with a heading in the selected language. Source text stays in its original language. The timeout covers the answer worker and limits its concurrent capacity, and upstream calls use the remaining budget where supported. Source checks and conversation persistence run after evidence selection.

The React widget shows a pending state and allows the user to cancel the fetch. Browser cancellation leaves any in-flight server work to its timeout. The widget displays the validated response as a whole, and upstream token streaming is available only in the RackRoom adapter.

## RackRoom

The service dashboard advertises the OpenAI-compatible base URL `http://103.51.8.88/v1`, Bearer API-key authentication, model discovery, chat completions with SSE, and embeddings. The advertised models are `qwen3-vl-32b-instruct` with a 64k context on an NVIDIA H100 and `bge-m3` with 1,024 dense dimensions and up to 8k tokens. [RackRoom dashboard](http://103.51.8.88/v1/ui/)

The latest HTTP dashboard probe returned 200. The strict HTTPS probe against the same IP failed certificate-name verification. A verified hostname with its certificate chain or an approved encrypted tunnel is required to benchmark RackRoom for this implementation. Remote token usage, cold-start behavior, language quality and latency are unmeasured in this run. The app can optionally receive RackRoom SSE internally and record first-token latency while buffering the evidence until validation.

## Local tests

`provider-check` confirmed that `qwen2.5:7b` responded and BGE-M3 produced a 1,024-dimensional vector. The full-path tests sent requests through Flask against the actual local Ollama and PostgreSQL services with the vector backend used at the time. The local model was observed running on CPU.

In a six-request synthetic inference-only test with identical retrieved context, Ollama was already loaded. The first pass generated first tokens in 1.85–2.62 seconds. Repeating the same prompts produced first tokens in 0.14–0.17 seconds. Median total inference latency was 2.73 seconds and nearest-rank p95 was 4.98 seconds. Prompts used 89–93 tokens and responses generated 11–23 tokens at 9.7–10.2 tokens per second. English and Hinglish returned the correct exact citation on both attempts. Hindi failed the exact-citation check on both attempts. No cold model unload was performed.

| Live RAG question | Embedding | Retrieval | Inference | Result |
|---|---:|---:|---:|---|
| English, cold-wave precautions | 0.210 s | 0.378 s | 30.010 s | 30.62 s, model timeout with a related excerpt and an accessible citation |
| Hinglish, cold-wave precautions | 5.218 s | 0.783 s | 24.699 s | 30.74 s, original source excerpt and an accessible citation |
| Hindi, cold-wave precautions | 0.182 s | 0.024 s | Timing outlier | Timeout, no answer or citation |

The Hindi run reported roughly 88 minutes of elapsed time during the upstream wait. This anomalous value makes a three-sample full-path p95 unsuitable as a performance estimate. A bounded server-side wait was added after that run and is exercised by a regression test. A live Hindi retry returned `insufficient_evidence` in 1.96 seconds with no citation. The Hinglish generation used 667 prompt tokens and 30 output tokens at approximately 8.7 tokens per second. Citation URLs returned HTTP 200. Validation rounded to 0 ms on the two responses with excerpts. These results do not establish the 5–15 second target or production multilingual quality.

## Deployment

Keep the existing embedding configuration to reuse the vector index. Configure the model and timeouts via `.env.disaster`, using `.env.disaster.example` as a reference. Start with the synthetic provider check before enabling remote chat. Retain the selected knowledge base and document scope per department. Confirm authorization, data residency and retention before sending government or citizen data to a remote provider. [Deployment instructions](../DEPLOYMENT.md)

## Implementation files

- Provider settings and checks live in `disaster_app/config.py`, `disaster_app/inference.py`, `disaster_app/__main__.py` and `rackroom_integration/rackroom.py`.
- Evidence selection, timeouts and retrieval integration live in `disaster_app/answers.py`, `disaster_app/budget.py`, `disaster_app/storage.py`, `disaster_app/vector_store.py` and `disaster_app/web.py`.
- Localized timeout handling lives in `frontend/src/api.ts`, `frontend/src/App.tsx` and `frontend/src/i18n.ts`.
- Regression and fixture changes are in `tests/test_disaster.py`, `tests/test_inference.py`, `tests/test_native_services.py` and `frontend/tests/mock_backend.py`. Environment and launch settings are documented in `.env.disaster.example` and `DEPLOYMENT.md`.
