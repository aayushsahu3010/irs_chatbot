# Admin query processing details

Sign in as an admin and ask a question. Under the answer, expand **Query
processing details · Admin**. The dropdown works for normal and thinking mode,
including failed requests and greeting shortcuts. Expand an individual step to
inspect its output; expand a retrieved chunk to read the full stored text and
metadata. **Download JSON** saves the complete captured trace for comparison.

## Captured stages

- Original question, requested mode, received chat history and cleaned history.
- Follow-up rewrite: exact model request, raw output, accepted search question
  and any fallback to the original question.
- Bilingual query variations, BGE-M3 dense/sparse query embeddings and dense
  search results for each variation.
- Merged candidates, sparse scores, hybrid scores, all reranker scores before
  filtering, retained reranker results and metadata-adjusted ranking.
- Lexical candidates, selected chunks and added neighboring chunks.
- Optional table-count/catalogue evidence and any skipped or failed steps.
- Evidence packing: included passage text after cleaning/trimming, numbered
  documents, excluded chunk references and the evidence token budget.
- Exact LLM JSON request, including system/user messages, model ID, thinking
  flags, assistant prefill, sampling settings, context window used and output
  limit. Authorization headers and API keys are not captured.
- Raw model response before answer cleanup. For streaming, content and reasoning
  deltas are accumulated separately with finish reason, returned usage and errors.
  Usage is unavailable if the model server does not send it.
- Thinking-mode planning, coverage decisions, search rounds and document timeline.
- Number checks, citation selection and the final response delivered to the chat.

Step times are elapsed seconds since the question was received, not the duration
of each individual step. LLM responses include their own duration. Prompt token
counts are those used by the existing client; it can fall back to estimates or
cached counts. Returned server usage provides a separate comparison when present.

## Compare Sarvam and Qwen

1. Start a new chat for each model, use the same question and keep thinking mode
   the same. Wait until the model switch has finished before asking.
2. Download each answer's trace. Compare the accepted search question, returned
   chunks, ranking and final included passages first.
3. Compare the actual requested model, context window, output limit, prompt,
   prefill/thinking settings, raw response and finish reason.

This records the existing execution; it does not add model calls or alter search,
prompts, generation settings or answer selection.

## Storage and access

Traces are stored under the active pipeline's data directory:
`query_debug/<sha256(username)>/<trace-id>.json`. Only references are kept in chat
history and Evaluation snapshots, so reopening a saved chat can load its original
trace. Deleting the chat does not delete its diagnostic file.

Capture is enabled by the authenticated admin role inserted by the Node proxy.
The details API also requires admin access and reads only that account's traces
within that pipeline. Normal user and service requests do not capture diagnostics.

Older answers have no trace and must be asked again. Each trace has a 32 MiB output
budget; any omitted step is explicitly marked and a notice appears in the viewer.
Files stay in pipeline data and are not committed to Git.
