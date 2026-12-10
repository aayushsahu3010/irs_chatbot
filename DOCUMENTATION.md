# CHiPS-RAG End-to-End System & Component Architecture Manual

This document provides the definitive architectural specification for the **CHiPS-RAG** platform. It traces every pipeline stage from raw document ingestion through multi-arm retrieval and neural reranking, up to real-time Server-Sent Events (SSE) streaming and DOM rendering in the web browser.

---

## 1. Master Pipeline Architecture & Browser Output Flow

The diagram below illustrates the end-to-end data lifecycle: how government gazettes, orders, and portal pages are transformed into vector and lexical indexes, and how citizen queries are processed, verified, and rendered on the client.

```mermaid
flowchart TD
    %% INGESTION PHASE
    subgraph Phase1["1. Ingestion, OCR & Text-Quality Gating"]
        RAW["Incoming Documents<br>(PDFs, Images, Scraped HTML)"] --> GATE{"text_gate.py<br>Quality & Mojibake Check"}
        GATE -->|"Clean Digital Layer"| FITZ["Direct Extract<br>(PyMuPDF / fitz)"]
        GATE -->|"Scanned / Broken Fonts"| VLM["VLM OCR (300 DPI)<br>(Qwen3-VL-32B via vLLM)"]
        RAW -->|"Web Pages (.html)"| BOILER["web_boilerplate.py<br>Strip Navigation/DOM"]
        FITZ --> STAGE2["Stage 2 Structured Output<br>(structured.md + tables.json)"]
        VLM --> STAGE2
        BOILER --> STAGE2
    end

    %% CHUNKING & INDEXING
    subgraph Phase2["2. Structure-Preserving Chunking & Storage"]
        STAGE2 --> CHUNKER["chunker.py / chunk_builder.py<br>Preserve Tables & Headings"]
        CHUNKER --> META["Metadata Extraction<br>(Order No, Dates, Supersedes)"]
        META --> JSONL["Output Artifacts<br>(chunks.jsonl, doc_cards.jsonl)"]
        JSONL --> QDRANT_STORE["qdrant_store.py<br>BGE-M3 Dense (1024d) + Sparse + 9 Payload Indexes"]
    end

    %% QUERY PROCESSING & RETRIEVAL
    subgraph Phase3["3. Query Preprocessing & Multi-Arm Retrieval"]
        USER["Browser Chat Input<br>(Citizen / Official Query)"] --> EXPR["Express.js Proxy (:3003)<br>(server.js: Auth & Security)"]
        EXPR --> FLASK["Flask Backend (:5002)<br>(app.py /api/query/stream)"]
        FLASK --> CONDENSE["standalone_question()<br>Rewrite Follow-up with History"]
        CONDENSE --> INTENT{"Intent Routing"}
        INTENT -->|"Count Query"| TBL_Q["table_query.py<br>Dynamic SQL on tables.json"]
        INTENT -->|"Catalogue Query"| CAT_Q["catalogue.py<br>Document Order Timeline"]
        INTENT -->|"Standard QA"| RETRIEVE["retrieve_context()<br>rag_pipeline.py"]
        
        RETRIEVE --> ARM1["Arm 1: Dense Semantic (Cosine)"]
        RETRIEVE --> ARM2["Arm 2: Sparse Lexical (BM25)"]
        RETRIEVE --> ARM3["Arm 3: Exact Code / Order No"]
        RETRIEVE --> ARM4["Arm 4: Re3 Verified Memory (PostgreSQL)"]
        
        ARM1 & ARM2 & ARM3 & ARM4 --> RRF["Reciprocal Rank Fusion (RRF)<br>k=60 + Max 3 Chunks/Doc Cap"]
    end

    %% RERANKING & PACKING
    subgraph Phase4["4. Neural Reranking & Context Packing"]
        RRF --> RERANK["CrossEncoderReranker<br>(bge-reranker-v2-m3 on GPU)"]
        RERANK --> EXPAND["Neighbour Expansion<br>(Adjacent Paragraph Continuity)"]
        EXPAND --> BUDGET["Context Budgeter<br>(10k Token Cap, Selective Trimming)"]
        TBL_Q & CAT_Q --> BUDGET
    end

    %% GENERATION & GUARDRAILS
    subgraph Phase5["5. Prompt Synthesis, Generation & Guardrails"]
        BUDGET --> PROMPT["answer_prompt.py<br>Numbered Passages [1], [2] (Clean Text)"]
        PROMPT --> LLM["Qwen3-32B-Instruct (:8000)<br>Streaming Token Generation"]
        LLM --> GUARD["Grounding Guardrail<br>(unsupported_numbers & strip_model_source_refs)"]
        GUARD --> RESOLV["finish_answer()<br>Map [1] -> Official Title & Live URL"]
    end

    %% WEB BROWSER PRESENTATION
    subgraph Phase6["6. Browser Client Presentation"]
        RESOLV --> SSE["Server-Sent Events (SSE)<br>(data: token / status / done)"]
        SSE --> CHAT_UI["Browser Chat Interface (app.js)<br>• Live Streaming Text & KaTeX Math<br>• Collapsible Thinking Process Accordion<br>• Interactive Citation Pills [1], [2]"]
        CHAT_UI --> DRAWER["Sources Drawer<br>• Highlighted Keyword Excerpts<br>• 'Open Source' (Live Official URL)<br>• 'Open Document' (In-App PDF Viewer)"]
        DRAWER --> PDF_MODAL["PDF Modal Viewer<br>(Streamed via /api/documents/<id>/pdf)"]
    end
```

---

## 2. Component 1: Ingestion, OCR & Text-Quality Gating

### Purpose & Architecture
Government documents arrive in varied physical conditions: crisp digital notifications, scanned low-resolution gazettes, photocopied administrative orders, and scraped HTML portals. Component 1 guarantees that **no compute is wasted running OCR on clean digital text**, while ensuring corrupted text layers (e.g. legacy Krutidev fonts) are visually reconstructed with high fidelity.

### Key Implementation Files
- [ocr_scanned.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/01_preprocessing/ocr_scanned.py): Batch OCR dispatch and image preprocessing.
- [text_gate.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/02_optimization/text_gate.py): Unicode heuristic inspector detecting broken fonts and mojibake.
- [vlm_ocr.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/01_preprocessing/vlm_ocr.py): Vision-Language Model interface calling Qwen3-VL-32B / Qwen2.5-VL via vLLM on port `8000`.
- [web_boilerplate.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/web_boilerplate.py): Scrapes and strips administrative portal headers, navigation menus, and footers.

### Processing Matrix by Document Type

| Data Format | Does it get OCR? | Engine | Why? |
| :--- | :---: | :--- | :--- |
| **Scanned PDFs / Gazettes** | **YES (VLM OCR)** | `vlm_ocr.py` via vLLM | Scanned images contain no text streams. The VLM reconstructs Devanagari text, administrative headings, and 2D tables at 300 DPI. |
| **Legacy Font PDFs (Krutidev)** | **YES (Routed to OCR)** | `text_gate.py` $\to$ `vlm_ocr.py` | Legacy Indian Government fonts map ASCII keystrokes to Devanagari shapes. Their raw text layer is mojibake (`'kklu fnukad`). The text gate detects this and triggers OCR. |
| **Clean Digital PDFs** | **NO (Direct Extract)** | `pymupdf` (`fitz`) | Direct extraction is 100x faster ($<10\text{ ms}$ vs $1,500\text{ ms}$ per page) with zero character drift. |
| **Portal Web Pages (HTML)** | **NO OCR** | `web_boilerplate.py` | Native HTML DOM is parsed directly. Navigation chrome is stripped, leaving only the official order text. |

### Manifestation in Web Browser Output
1. **Document Verification Workspace (`/documents.html`)**: Admins can inspect the structured Markdown alongside the original scanned PDF in a side-by-side split screen.
2. **Quality Badges**: Documents display `OCR Verified` or `Direct Extracted` tags with date and order number confidence indicators.

---

## 3. Component 2: Structure-Preserving Chunking & Metadata Extraction

### Purpose & Architecture
Flattening government documents into arbitrary fixed-size token slices destroys tables and dissociates legal clauses from their document titles. Component 2 chunks documents along semantic heading boundaries while extracting administrative provenance (order numbers, issue dates, issuing departments, and supersession links).

### Key Implementation Files
- [chunker.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/03_chunking/chunker.py): Core chunking logic, table boundary detection, and context-line rendering.
- [models.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/03_chunking/models.py): Pydantic schemas defining `ChunkMetadata`, `TableChunkInfo`, and `DocumentCard`.
- [run_pipeline.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/run_pipeline.py): CLI runner orchestrating batch chunking and index creation.

### Internal Mechanics & Metadata Schema
1. **Header Context Injection**: Every chunk receives an administrative breadcrumb prepended to its text:
   ```text
   Document: सामान्य प्रशासन विभाग परिपत्र | Order: 123/2024 | Date: 2024-08-14 | Section: अवकाश नियम
   ```
2. **2D Table Preservation**: Markdown tables are treated as atomic units. If a table exceeds token limits, its header row (`| Column 1 | Column 2 |`) is duplicated onto continuation chunks.
3. **Date Zone Extraction**: `extract_doc_date()` classifies dates into zones: `header`, `signature`, `web`, or `file_metadata`, assigning confidence scores (`high`, `medium`, `low`).
4. **Supersedes Linkage**: Automatically extracts referenced prior orders (e.g. *"क्रमांक 45/2022 को अधिक्रमित करते हुए"*) to construct the active-versus-superseded state graph.

### Manifestation in Web Browser Output
- **Document Explorer Inspector**: Shows structured chunk previews with page boundaries, headings hierarchy, and extracted metadata cards.
- **Needs Review Alerts**: Documents with unresolved supersession or conflicting dates surface in the admin dashboard (`needs_review.csv`).

---

## 4. Component 3: Hybrid Embedding, Payload Indexing & Vector Storage

### Purpose & Architecture
To enable high-recall semantic discovery alongside exact administrative code matching, Component 3 builds a dual-vector index inside **Qdrant** with strict payload filtering schemas.

### Key Implementation Files
- [qdrant_store.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/qdrant_store.py): Thread-safe singleton client managing Qdrant connections and local storage locks.
- [models.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/03_chunking/models.py): Schema definitions for indexed payload fields.

### Vector & Index Specifications
- **Dense Vector**: `BAAI/bge-m3` (1024 dimensions, Cosine distance). Captures semantic and cross-lingual meaning across Hindi, English, and Hinglish.
- **Sparse Lexical Index**: Token-level keyword vectors supporting exact lexical retrieval.
- **9 Indexed Qdrant Payload Fields**:
  ```python
  INDEXED_FIELDS = [
      "doc_id",       # Document folder hash
      "order_no",     # Administrative order code (e.g. F-4-1/2023)
      "doc_type",     # circular, order, gazette, notification
      "department",   # GAD, Finance, Revenue, etc.
      "status",       # current vs superseded vs expired
      "doc_date",     # ISO date string (YYYY-MM-DD)
      "valid_until",  # Expiration date for temporary orders
      "chunk_type",   # text vs table vs card
      "topic_key",    # department:doc_type:normalized_subject
  ]
  ```

### Manifestation in Web Browser Output
- **Admin System Status Badge**: Displays live collection point counts, vector dimensions, and memory status in `/gad-admin.html` and CLI `--status`.
- **Filtering Capabilities**: Enables filtering by department and document type in admin batch tests.

---

## 5. Component 4: Query Preprocessing, Intent Routing & Bilingual Expansion

### Purpose & Architecture
Real citizen and official queries are often conversational ("और 2024 में इसकी क्या सीमा है?"), code-heavy ("F-12/2021"), or bilingual. Component 4 normalizes the user query, rewrites multi-turn chat history into a standalone search question, and routes to specialized execution paths.

### Key Implementation Files
- [rag_pipeline.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/rag_pipeline.py): Query normalization, language detection, and context condensation.
- [table_query.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/table_query.py): SQL generator and executor over structured markdown tables.
- [catalogue.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/catalogue.py): Chronological document catalogue lookup.

### Internal Mechanics
1. **Chat Context Condensation (`standalone_question()`)**: Uses previous turns to resolve pronouns:
   - *Previous*: *"Who is eligible for Child Care Leave?"*
   - *User*: *"What is the maximum limit?"*
   - *Rewritten*: *"What is the maximum limit for Child Care Leave in Chhattisgarh GAD?"*
2. **Bilingual Glossary Expansion**: Bridges Hindi and English administrative terminology (e.g. "कनिष्ठ प्रशासनिक वेतनमान" $\leftrightarrow$ "Junior Administrative Scale").
3. **Intent Classification & Routing**:
   - **Count Intent** $\to$ Transferred to `table_query.py` to run exact SQL `SELECT COUNT(*)` over `tables.json`.
   - **Catalogue Intent** $\to$ Transferred to `catalogue.py` to construct a chronological order timeline.
   - **Standard QA** $\to$ Routed to the Multi-Arm Hybrid Retriever.

### Manifestation in Web Browser Output
- **Follow-up Subtitle**: In the chat UI, follow-up queries display a subtle tag: *"Searching for: [Standalone Question]"*, keeping the user informed of search context.
- **Language Alignment**: The system automatically answers in the language/script requested by the user.

---

## 6. Component 5: Multi-Arm Hybrid Retrieval & Reciprocal Rank Fusion (RRF)

### Purpose & Architecture
No single retrieval method is sufficient for government document search: dense vectors excel at semantic concepts but miss exact 10-digit circular codes; BM25 keyword matching finds exact codes but misses conceptual rephrasings. Component 5 executes **four independent retrieval arms** in parallel and fuses them mathematically using Reciprocal Rank Fusion.

```mermaid
flowchart LR
    Q["Search Query"] --> A1["Arm 1: Dense Semantic (BGE-M3 1024d)"]
    Q --> A2["Arm 2: Sparse Lexical (Keyword Inverted Index)"]
    Q --> A3["Arm 3: Exact Code / Order Identifier Match"]
    Q --> A4["Arm 4: Re3 Verified Memory (PostgreSQL / pgvector)"]
    
    A1 --> RRF["Reciprocal Rank Fusion (k=60)"]
    A2 --> RRF
    A3 --> RRF
    A4 --> RRF
    
    RRF --> DIVERSE["Per-Document Cap<br>(MAX_CHUNKS_PER_SOURCE = 3)"]
    DIVERSE --> OUT["Top 100 Ranked Candidates"]
```

### Key Implementation Files
- [rag_pipeline.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/rag_pipeline.py#L1148-L1250): Multi-arm query execution and fusion logic.

### Mathematical Formulation
The RRF score for candidate document $d$ across all retrieval arms $M$ is defined as:
$$RRF\_Score(d) = \sum_{m \in M} \frac{1}{60 + rank_m(d)}$$

Where:
- $k = 60$ ensures lower-ranked documents contribute without overshadowing top hits.
- **Per-Document Cap (`MAX_CHUNKS_PER_SOURCE = 3`)**: Prevents a single 50-page circular from monopolizing all top retrieval slots, guaranteeing diverse administrative evidence.

### Manifestation in Web Browser Output
- The web client receives the fused candidate pool for reranking; in debug mode, admins can inspect the individual scores and ranks of all 4 arms.

---

## 7. Component 6: Cross-Encoder Reranking & Context Continuity

### Purpose & Architecture
Bi-encoders (like BGE-M3 dense embeddings) evaluate queries and passages independently. Component 6 runs a full cross-attention **neural reranker** on the GPU that evaluates the query and passage simultaneously, computing rich cross-lingual token interactions.

### Key Implementation Files
- [rag_pipeline.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/rag_pipeline.py#L147-L165): `CrossEncoderReranker` class.

### Operational Mechanics
1. **Model**: `BAAI/bge-reranker-v2-m3` running in FP16 on the GPU VM.
2. **Input Structure**: `[CLS] question [SEP][SEP] candidate_passage [SEP]`.
3. **Filtering Rules**:
   - `RERANK_CANDIDATES = 100`: Reads top 100 hybrid candidates.
   - `RERANK_MIN_SCORE = 0.01`: Drops completely unrelated chunks.
   - `RERANK_MIN_K = 8`: Guarantees at least 8 passages survive even on difficult cross-lingual Hindi $\leftrightarrow$ English queries.
4. **Neighbour Expansion**: Once top chunks are identified, adjacent chunks (`prev_id` and `next_id`) are pulled in to maintain sentence continuity across chunk splits.

### Manifestation in Web Browser Output
- The top-ranked reranked passages dictate which document excerpts appear first in the **Sources Drawer** in the web UI.

---

## 8. Component 7: Dynamic Context Budgeting, Table SQL & Evidence Packing

### Purpose & Architecture
Standard RAG architectures often overflow the LLM's context window or starve it of space needed for reasoning. Component 7 packs evidence into a strict **10,000-token evidence budget** for Qwen3-32B's 32k window, trimming over-long passages while preserving tables.

### Key Implementation Files
- [answer_prompt.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/answer_prompt.py#L181-L230): `build_evidence()` and `trim_passage()`.
- [rag_pipeline.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/rag_pipeline.py#L1756-L1798): `build_answer_messages()`.

### Packing Rules
1. **Passage Trimming (`trim_passage()`)**: If an individual passage exceeds 1,400 tokens, lines not containing question terms are excised with an ellipsis (`…`).
2. **Table Header Rule**: When a row in a markdown table is preserved, its header row (`| Head 1 | Head 2 |`) is automatically anchored to prevent column ambiguity.
3. **Document Grouping**: Chunks originating from the same order are grouped under a single document header:
   ```text
   Passages:
   [1] सामान्य प्रशासन विभाग परिपत्र · क्र. 123/2024 · 14.08.2024 · p. 2
   › अवकाश नियम
   पूर्ण वेतन अवकाश की अधिकतम सीमा...

   [2] वित्त विभाग अधिसूचना · 05.01.2023 · p. 1
   › संशोधित दरें
   महंगाई भत्ते में 4% की वृद्धि...
   ```
4. **URLs Strictly Omitted from Prompt**: As detailed in Section 10, URLs and internal hashes are withheld from the prompt text to avoid hallucinated links.

### Manifestation in Web Browser Output
- Eliminates truncated answers or token rejection errors, ensuring predictable $<2\text{s}$ generation times.

---

## 9. Component 8: Generation, Prompt Synthesis & Reasoning Engine

### Purpose & Architecture
Component 8 synthesizes the final factual response. It operates under a strict **12-rule administrative system prompt** enforced on Qwen3-32B running via vLLM on port `8000`.

### Key Implementation Files
- [answer_prompt.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/answer_prompt.py#L61-L82): 12 strict administrative answer rules.
- [llm_client.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/llm_client.py): Unified vLLM/OpenAI-compatible client with token counting and streaming.

### The 12 Administrative System Rules (Summary)
1. **Brevity First**: Direct 1-2 sentence answer containing the key figure/fact. No unrequested background filler.
2. **Mandatory Passage Citations**: Every number, date, and fact must be followed by `[n]`.
3. **Strict Units**: Figures must state their official units (`करोड़`, `लाख`, `₹`, `%`).
4. **Recency Precedence**: The most recent dated passage governs. Replaced orders are flagged as `REPLACED`.
5. **No Hallucination / General Knowledge**: General knowledge is forbidden for facts; facts must derive exclusively from passages.
6. **Refusal on Missing Evidence**: If no passage answers, state: *"I could not find this in the available documents."*
7. **No Self-Written Sources List**: The LLM is forbidden from writing a sources list; it is compiled by the pipeline.

### Generation Modes
- **Streaming Mode**: Tokens stream over HTTP using chunked transfer encoding and SSE.
- **Thinking Mode**: Captures the model's `<think>...</think>` internal reasoning chain to display intermediate deduction steps.

### Manifestation in Web Browser Output
1. **Real-Time Streaming**: Tokens appear incrementally in the chat bubble with zero perceptual delay.
2. **Collapsible Thinking Accordion**: The user can expand a `"Thinking Process"` drop-down to audit how the model reasoned about conflicting dates or amendments.
3. **KaTeX Math Rendering**: Financial formulas and tax calculations render in KaTeX math typography.

---

## 10. Component 9: Grounding Guardrails & Citation Resolution

### Purpose & Architecture
Component 9 acts as the safety gate between the raw model output and the user. It audits numerical claims against cited passages, strips hallucinated hashes, and attaches verified URLs and document titles.

```mermaid
flowchart TD
    RAW_ANS["Raw Model Output<br>prose citing [1], [2]"] --> STRIP["strip_model_source_refs()<br>Remove leaked hashes & fake source lists"]
    STRIP --> NUM_CHK["check_answer()<br>Audit numbers against cited passages"]
    NUM_CHK --> GROUND{"answer_is_ungrounded()"}
    GROUND -->|"Ungrounded ('Not Found')"| NO_SRC["Suppress Sources Block<br>(Prevent Confusing Citations)"]
    GROUND -->|"Valid Facts Cited"| RESOLVE["finish_answer()<br>Lookup [n] in documents.json"]
    
    RESOLVE --> CIT_BLOCK["Append Verified Markdown Sources<br>[1] [Title · Date](Official URL)"]
    CIT_BLOCK --> FORMAT["_format_results()<br>Package Excerpts & File Paths for Web UI"]
```

### Key Implementation Files
- [rag_pipeline.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/rag_pipeline.py#L1800-L1920): `finish_answer()`, `strip_model_source_refs()`, and `check_answer()`.
- [answer_prompt.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/04_embeddings_and_kg/scripts/answer_prompt.py#L17): `unsupported_numbers()` verification function.

### Guardrail Mechanics
1. **Unsupported Number Detection**: Extracts all numbers from the answer prose and confirms each appears in the cited passage text. Any ungrounded number triggers a logged audit alert.
2. **Hash & Leaked URL Purging**: Regex filters strip internal hash leaks (e.g. `c7f9a1b2.pdf`) and deletes self-written source lists.
3. **Deterministic Citation Mapping**: Converts citation tokens (`[1]`) into verified links using `documents.json`:
   ```markdown
   **Sources:**
   [1] [सामान्य प्रशासन विभाग परिपत्र · क्र. 123/2024 · 14.08.2024](https://gad.cg.gov.in/rules/leave_rules_2024.pdf)
   ```

### Manifestation in Web Browser Output
- Numbered citation tags render as **interactive blue badges** `[1]`, `[2]` inside the chat prose. Clicking a badge opens the corresponding document card in the Sources Drawer.

---

## 11. Component 10: Web UI Delivery & Browser Presentation Layer

### Purpose & Architecture
The presentation layer delivers a secure, accessible, and responsive user experience. It consists of an **Express.js security reverse proxy** (Node.js) paired with a **Flask API backend** (Python).

### Key Implementation Files
- [server.js](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/05_webui/nodejs/server.js): Reverse proxy on port `3003` handling session authentication, rate-limiting, and admin routing.
- [app.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/05_webui/app.py): Flask application on port `5002` serving `/api/query`, `/api/query/stream`, and document PDF endpoints.
- [app.js](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/05_webui/nodejs/public/app.js): Client-side event loop, DOM manipulation, SSE consumption, and drawer handling.
- [index.html](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/05_webui/nodejs/public/index.html): Primary citizen and official chat interface.

### Server-Sent Events (SSE) Protocol Contract
When querying `/api/query/stream`, Flask streams events as `text/event-stream`:

| Event Type | Payload Schema | Frontend Action in `app.js` |
| :--- | :--- | :--- |
| `{"type":"status"}` | `{"stage": "retrieving" \| "answering"}` | Updates loading pill ("Retrieving documents...", "Synthesizing answer..."). |
| `{"type":"step"}` | `{"step": {...}}` | Appends a thinking step to the multi-hop reasoning timeline. |
| `{"type":"token"}` | `{"text": "..."}` | Appends token to the live message element; triggers incremental markdown parsing. |
| `{"type":"done"}` | `{"answer": "...", "results": [...]}` | Finalizes bubble, attaches the `"View sources"` button, and binds click handlers. |
| `{"type":"error"}` | `{"error": "..."}` | Replaces loader with user-friendly error banner and retry option. |

### Browser DOM Components
1. **Interactive Chat Message (`.chat-message`)**:
   - Houses the synthesized answer prose.
   - Contains a collapsible header for `<think>` reasoning traces.
   - Houses the `"N View sources"` interactive button.
2. **The Sources Drawer (`#sourceDrawer`)**:
   - Opens from the right side of the screen when clicking citations or `"View sources"`.
   - Renders each cited document as a card displaying its official title, date, and relevance score.
   - Shows highlighted keyword excerpts showing where the answer was found.
   - **Action Buttons**:
     - **"Open source"**: Opens the live government URL (`source_url`) in a new browser tab.
     - **"Open document"**: Opens the internal PDF viewer modal for documents with local copies.
3. **Built-in Modal PDF Viewer (`openPdfPanel()`)**:
   - Streams the physical PDF directly from `data/<pipeline>/input_pdfs/<source>.pdf` via `GET /api/documents/<doc_id>/pdf`.
   - Provides page navigation, zooming, and text search inside an embedded sandbox iframe.
4. **Admin Debug Inspector Widget (`buildQueryDebug()`)**:
   - Visible exclusively to signed-in administrators.
   - Allows one-click inspection of query condensation, exact token consumption, Qdrant payload filters, and reranker logit scores.

---

## 12. Supporting Subsystems & Operational Portals

### 12.1. VLM & LLM Model Serving on GPU VM (`deploy/gpu-vm.sh`)
The system manages local model serving via `vLLM` on port `8000`:
- **`bash deploy/gpu-vm.sh ocr-32b`**: Hosts `Qwen/Qwen3-VL-32B-Instruct-FP8` (~33 GB VRAM, 75% GPU util, 64k context / 65,536 tokens). Provides unified high-precision OCR and chatbot reasoning.
- **`bash deploy/gpu-vm.sh ocr-8b`**: Hosts `Qwen/Qwen3-VL-8B-Instruct` (~17 GB VRAM, 16k context) for lightweight development.
- **`bash deploy/gpu-vm.sh bot <name>`**: Fast-tracks and serves a single department bot (`chips`, `fg`, or `fg2`) on its matching port (**3001**, **3002**, or **3003**) with its dedicated Qdrant vector collection (`<bot>__db3`).
- **Automatic Function & Tool Calling**: Enabled by default via `--enable-auto-tool-choice --tool-call-parser hermes`. Allows agents, workflow scripts, and external clients to invoke native tool schemas via the OpenAI-compatible `/v1/chat/completions` endpoint and receive structured `tool_calls`.
- Automatically handles port audits, process de-allocation, and app re-binding.

#### 12.1.1. Using and Verifying Automatic Tool Calling
1. **Starting the Model with Tool Calling**:
   ```bash
   bash deploy/gpu-vm.sh ocr-32b
   ```
   *vLLM starts with `--enable-auto-tool-choice --tool-call-parser hermes`. If an existing instance without tool calling is already active on `:8000`, the startup script automatically detects the changed spec and safely restarts it.*

2. **Automated Verification Test**:
   Run the included verification script to confirm whether tool calling is active:
   ```bash
   python scripts/test_tool_calling.py
   ```
   - **Success Output**:
     ```text
     SUCCESS: Model returned tool_calls! Automatic tool calling is fully working.
       -> Function: get_weather({"city": "Raipur"})
     ```
   - **Failure Output**:
     ```text
     WARNING: Model responded without tool_calls. Check model support for function calling.
     ```

3. **Direct HTTP / cURL Verification**:
   ```bash
   curl -s http://127.0.0.1:8000/v1/chat/completions \
     -H "Content-Type: application/json" \
     -d '{
       "model": "ocr-32b",
       "messages": [{"role": "user", "content": "What is the weather in Raipur?"}],
       "tools": [{
         "type": "function",
         "function": {
           "name": "get_weather",
           "description": "Get current weather for a city",
           "parameters": {
             "type": "object",
             "properties": {"city": {"type": "string"}},
             "required": ["city"]
           }
         }
       }],
       "tool_choice": "auto"
     }' | jq .choices[0].message
   ```
   Expected response contains `"tool_calls": [{"id": "...", "type": "function", "function": {"name": "get_weather", "arguments": "{\"city\":\"Raipur\"}"}}]`.

### 12.2. Website URL Hierarchy File Organizer & Document Explorer
Located at `/documents.html` and powered by `core/site_organizer.py`:
- Mirrors the flat hash directory into a human-navigable folder tree matching `gad.cg.gov.in` (e.g. `gad.cg.gov.in/circulars/2024/`).
- Uses relative filesystem symlinks (zero disk bloat).
- The web explorer provides category dropdowns, section filtering, and breadcrumb navigation.

### 12.3. IndiaAI GPU Capacity Demonstration & Synthetic Workload Architecture (Yotta)
Located at `/gpu.html` and powered by [gpu_benchmark.py](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/05_webui/gpu_benchmark.py):
- One-click start/stop admin tool to demonstrate GPU throughput during compute audits.
- Dispatches parallel worker streams of multimodal document image tasks and dense reasoning queries against port `8000`.
- Polling `nvidia-smi` every 1,000ms, it renders a real-time 60-second rolling canvas spline chart tracking GPU utilization %, VRAM, thermals, and power draw.

### 12.4. RAG Evaluation Framework & Verified Corrections (Re3)
Located at `/evaluation.html` and backed by `core/eval/`:
- **Verified Corrections Queue (Re3)**: Admins review flagged chatbot questions, write authoritative answers with official source citations, and publish dated memory embeddings to PostgreSQL (`pgvector`), overriding outdated facts without retraining.
- **8-Component Evaluation Suite**: Upload test batches (`.csv`, `.xlsx`, `.json`) to evaluate Recall@K, MRR, nDCG@10, exact code match rate, and RRF lift across dense vs. sparse vs. reranked configurations.
- **Curated Test Datasets for Manual UI Verification**:
  - [dummy_eval_hybrid_retrieval.xlsx](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/eval/samples/dummy_eval_hybrid_retrieval.xlsx): Ready-to-upload 15-query Excel dataset covering Hindi, English, Hinglish, exact order codes (`is_exact_match_query`), and cross-lingual test slices with verified schema formatting.
  - [dummy_eval_hybrid_retrieval.csv](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/eval/samples/dummy_eval_hybrid_retrieval.csv): UTF-8 with BOM CSV equivalent.
  - [CHiPS_RAG_MultiComponent_Eval.xlsx](file:///c:/Users/hp/OneDrive/Desktop/chips-rag/core/eval/samples/CHiPS_RAG_MultiComponent_Eval.xlsx): Multi-sheet master workbook containing test sheets for `hybrid_retrieval`, `query_preprocessing`, `generation`, and `grounding_guardrail`.
  - Browser Direct Download: Hosted statically in `core/05_webui/nodejs/public/samples/` and accessible via `http://<ip>:3003/samples/dummy_eval_hybrid_retrieval.xlsx`.