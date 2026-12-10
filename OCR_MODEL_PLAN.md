# Training an in-house Devanagari OCR model

Scoping document. What "Sarvam-level accuracy for Devanagari" actually requires, what it costs,
and the order to do it in. Written against this repo's Stage 1/Stage 2 pipeline as it stands today.

---

## Verdict first

**Do not train an OCR model from scratch.** The realistic version of this project is:

> Distil Sarvam's output into a fine-tuned open recognizer, on in-domain data you already own,
> so that Sarvam goes from handling ~47% of your pages to ~5%.

Replacing Sarvam entirely is a 6–12 month, multi-person effort with a real chance of landing worse
than where you started. Cutting your Sarvam call volume by 10× is a 2–3 month, one-person effort
with a high chance of success, and it solves the actual problem that prompted this
(credits ran out; ingestion is blocked; EasyOCR's fallback text poisons retrieval).

Everything below is structured so that you can stop after Phase 1 if the benchmark says you should.

---

## Part 0 — What "Sarvam-level" actually means

Sarvam Document Intelligence is not an OCR engine. Reading the `sarvam_json` blocks this pipeline
already stores in `data/*/stage2/*/structured.json`, it is doing **four** distinct jobs:

| # | Capability | Evidence in your stored output | Does retrieval need it? |
|---|---|---|---|
| 1 | **Layout detection** | `coordinates: {x1,y1,x2,y2}`, `layout_tag: header / section-title / image` | Indirectly — drives chunking quality |
| 2 | **Reading order** | `reading_order: 1, 2, 3…` | **Yes** — multi-column docs are garbage without it |
| 3 | **Text recognition** | `text` field, multi-line per block | **Yes — this is the one that's broken** |
| 4 | **Image captioning (VLM)** | A photo block whose `text` is a Hindi *description*: "छवि में एक नीले रंग की बस दिखाई दे रही है…" | Nice-to-have |

That fourth one is the tell: **Sarvam is a vision-language model**, not a text recognizer. It writes
prose about a photograph. No CRNN you train will ever do that, and you don't need it to.

### What Sarvam has actually published

There is **no whitepaper and no arXiv paper** — only a launch blog post
([sarvam.ai/blogs/sarvam-vision](https://www.sarvam.ai/blogs/sarvam-vision), 5 Feb 2026). It is
tagged "Research" but it is a product announcement: benchmark tables, no ablations, no data volumes,
no hyperparameters, nothing reproducible.

What it *does* disclose is architecturally useful, because it confirms the decomposition above:

> "our document intelligence architecture comprises the sovereign VLM and two harness modules —
> (a) semantic layout parser and (b) reading order network"

So Sarvam is not one model either. It is a **3B state-space VLM plus a separate layout parser plus a
separate reading-order network** — trained by continual pretraining on their sovereign 3B base, then
SFT, then RL with verifiable rewards. Training data was synthetic + real document image-text pairs
across scientific literature, financial documents, government bulletins, historical manuscripts,
textbooks, magazines and newspapers.

**Two consequences for this plan:**

1. The three-component design in Track A (detector → recognizer → reading-order sort) is the same
   shape as Sarvam's. You are not inventing an architecture; you are building a cheaper version of a
   known one.
2. **Sarvam Vision's weights are not released.** Sarvam open-sourced their 30B and 105B *language*
   models under Apache-2.0, but the vision model is API-only. Self-hosting it to escape the credits
   problem is not an option — which is precisely why this document exists.

**Scope decision:** target #3 (and #2 cheaply). Treat #1 as a bonus and #4 as out of scope.
If you scope this as "replace Sarvam," you will fail. If you scope it as "replace the *recognizer*,"
you will succeed.

---

## Part 1 — The real failure mode is not accuracy, it's *structure*

The instinct is "EasyOCR is 92% accurate, Sarvam is 98%, close the gap." That framing is wrong and
will send you optimizing the wrong metric.

Your own gate in [`core/01_preprocessing/ocr_scanned.py`](core/01_preprocessing/ocr_scanned.py) already documents what actually goes
wrong — and it's not random character noise:

- **Dropped conjuncts** → orphan matras. `छत्तीसगढ़` becomes `छ ीसगढ़`. A dependent vowel sign is a
  *combining* mark; it cannot legally begin a token. `_orphan_matra_ratio()` at
  [`ocr_scanned.py:97`](core/01_preprocessing/ocr_scanned.py:97) exists precisely because this happens at scale.
- **Control-char conjunct mapping** → `छ\x02ीसगढ़`. Caught at [`ocr_scanned.py:187`](core/01_preprocessing/ocr_scanned.py:187).
- The comment at [`ocr_scanned.py:180`](core/01_preprocessing/ocr_scanned.py:180) states the consequence exactly:
  a user asking for `अनंतिम पदक्रम सूची` never matches the stored `अनंितम पदम सूची`, so the answer
  becomes "not mentioned in the documents" for a fact that *is* in the corpus.

**Why Devanagari specifically breaks OCR engines built for Latin:**

1. **Matra reordering.** The vowel sign `ि` is drawn to the *left* of its consonant but encoded
   *after* it. A model decoding strictly left-to-right in visual order emits `ि` before the
   consonant — that is exactly your orphan-matra artifact. This is the single biggest source of
   Devanagari OCR damage, and it is a *sequence modelling* failure, not a resolution failure.
   Scanning at 600 DPI will not fix it.
2. **Shirorekha.** The head line joins every character in a word into one connected component.
   Segmentation-first pipelines (classic Tesseract-style) have nothing to segment on.
3. **Conjuncts.** `क्ष`, `त्र`, `ज्ञ`, `द्ध`, `ट्ट`, `श्र`… hundreds of ligature glyphs, each a single
   visual unit mapping to 2–4 codepoints. Treating OCR as glyph classification cannot work; you must
   decode to a *codepoint sequence*.
4. **Half-forms and virama.** `्` changes the shape of the preceding consonant rather than rendering
   itself. Its presence or absence is often 3–4 pixels of difference at 200 DPI.

**Consequence for your metric design:** character error rate (CER) is a poor proxy here. A 3% CER
made entirely of dropped matras destroys retrieval; a 6% CER made of confused punctuation is
harmless. Measure what retrieval actually consumes (Part 2, step 3).

---

## Part 2 — You already own the training data (and you're deleting the images)

This is the most important finding in this document.

**Every page Sarvam has ever processed is a labelled training example**, and the labels are richer
than any public Devanagari dataset:

```
sarvam_json.blocks[] = {
  coordinates:  {x1, y1, x2, y2}   → detection target
  text:         "…"                → recognition target
  layout_tag:   "header" | …       → layout target
  reading_order: 1..n              → sequencing target
  confidence:   0.0–1.0            → sample weighting
}
sarvam_json.image_width / image_height → the coordinate frame
```

Locally there are **57 Sarvam-sourced pages out of 121**. On the VM corpus it is far more. That is a
distillation set that is *perfectly in-domain*: CG government circulars, the same fonts, the same
scanners, the same stamps, the same vocabulary.

### What's preserved vs. what's thrown away

| Artefact | Status | Where |
|---|---|---|
| Block text + coords + tags | ✅ Preserved | `structured.json` → `pages[].sarvam_json` |
| Per-page Sarvam `.md`/`.json` | ❌ Deleted after merge | [`stage2_ocr/pipeline.py:282`](core/01_preprocessing/stage2_ocr/pipeline.py:282) |
| **Page images (the OCR input!)** | ❌ Deleted after Stage 2 | [`run_stage2.py:107`](core/01_preprocessing/run_stage2.py:107) → `_cleanup_stage1_dir()` |
| Source PDFs | ✅ Moved, not deleted | `data/*/used_files/` |

You have labels without images. **A supervised dataset with the inputs deleted is not a dataset.**

### The good news: it's recoverable, not lost

Stage 1 is deterministic. Re-running it over `data/*/used_files/` regenerates the page images.
Two caveats to handle in the rebuild script:

- Stage 1 applies deskew/denoise, and `_run_sarvam_fallback()` further downscales to fit the 5 MB
  API limit ([`pipeline.py:418`](core/01_preprocessing/stage2_ocr/pipeline.py:418)). The image Sarvam
  saw is therefore *not* byte-identical to what Stage 1 emits.
- This is fine, because `sarvam_json` records `image_width`/`image_height`. Rescale all coordinates
  by `regenerated_dim / recorded_dim`. Verify on a sample by cropping boxes and eyeballing.

### Action items (do these this week, before anything else)

1. **Stop the bleed.** Default `--keep-stage1` to on, or add a `--archive-pages` flag that copies
   page PNGs to `data/<pipeline>/ocr_corpus/images/` before cleanup. Cost: disk. Value: the entire
   project below.
2. **Stop deleting per-page Sarvam files**, or at minimum stop deleting them when an
   `OCR_CORPUS_COLLECT=1` env is set.
3. **Write `tools/build_ocr_corpus.py`**: walk `used_files/` → re-run Stage 1 → join to
   `structured.json` by doc hash + page number → emit a manifest of
   `(image_path, page_w, page_h, blocks[])`.
4. Back it up off the VM. This corpus is the asset; the model is disposable.

---

## Part 3 — Phase 1: measure before you build (2–3 weeks)

Do not skip this. It is what tells you whether Parts 4–5 are needed at all.

### 3.1 Build a gold evaluation set

**Target:** 300–500 pages, human-verified, stratified across the failure space:

| Stratum | ~Share | Why |
|---|---|---|
| Clean digital-born Hindi | 15% | Regression guard |
| Good scans (300 DPI, flat) | 25% | The easy majority |
| Photocopies / low contrast | 25% | Where EasyOCR dies |
| Tables & multi-column | 15% | Reading-order stress |
| Stamps/signatures over text | 10% | CG circulars are full of these |
| Mixed Hindi–English | 10% | Script-switching stress |

**Cost, stated honestly — this is the real hidden line item.** Transcribing Hindi government scans
from scratch runs 10–20 min/page (≈50–160 person-hours for 300 pages). **Correcting Sarvam output**
instead runs 3–5 min/page (≈15–40 person-hours). Do the latter. Budget one person for one week, or
two people for three days.

This is non-negotiable. Without a gold set you cannot distinguish "my model is better" from
"my model is differently wrong," and you will burn months finding out.

**Free eval assets that reduce this cost:**

- **[Can OCR-VLMs Read Devanagari?](https://arxiv.org/abs/2606.29213)** (arXiv 2606.29213) — a
  Devanagari stress-test benchmark using the *exact* error taxonomy this document argues for:
  **structural** errors (conjuncts, matras, nukta) separated from **surface** errors (numerals,
  punctuation). Four synthetic degradation conditions + 300 real printed scans, ten systems
  evaluated. Benchmark, code and models are released. **Use it as your baseline harness** and spend
  your human-labelling budget only on CG-specific material it doesn't cover (stamps, circular
  layouts, departmental vocabulary).
- **[`sarvamai/olmOCR-Bench-English`](https://huggingface.co/datasets/sarvamai/olmOCR-Bench-English)**
  + [`sarvamai/olmOCR-bench-sarvam-api`](https://github.com/sarvamai/olmOCR-bench-sarvam-api) — the
  English-filtered harness Sarvam used. Useful for English-side regression only.
- Sarvam's own **Indic OCR Bench** (20,267 block-level samples, 22 languages, documents from 1800
  onward) is *described* in the blog but **not published** on their HF org. Their Indic numbers are
  therefore not independently reproducible — read them as vendor claims.

Two findings from the Devanagari paper worth internalising before you plan around them:

- **EasyOCR collapses on real scans: 93.6 → 58.3.** Your production experience is not bad luck; it is
  the documented behaviour of this engine on degraded Devanagari.
- **A ByT5 post-corrector bought only +1.2–1.5 chrF++ and did not transfer between OCR systems.**
  This kills the cheapest imaginable alternative — "keep EasyOCR, bolt on a Hindi spell-fixer."
  Don't spend a sprint rediscovering that.

### 3.2 Freeze the metrics

Report all five, every run:

| Metric | Definition | Why |
|---|---|---|
| **CER / WER** | Standard, on NFC-normalised text | Comparability with literature |
| **Orphan-matra rate** | Reuse `_orphan_matra_ratio()` verbatim | Direct proxy for the artifact that kills retrieval |
| **Critical-field exact match** | Reuse `extract_critical_fields()` — dates, `रु` amounts, `क्रमांक` refs | These are what users actually query |
| **Term-survival rate** | % of gold content words retrievable exactly from the OCR text | The true retrieval-relevant metric |
| **End-to-end recall@5** | Fixed question set → does the right chunk come back | The only metric that matters to the user |

Wire the last one into [`tests/test_retrieval.py`](tests/test_retrieval.py), which already exists.

### 3.3 Benchmark off-the-shelf engines against the gold set

| Engine | Notes |
|---|---|
| **EasyOCR (current)** | Baseline to beat |
| **Surya** | 650M params, best-in-class sub-3B on olmOCR-bench (~83%), broad script coverage, strong layout + reading order |
| **PaddleOCR-VL** | 109 languages incl. Devanagari, ~2 pages/s |
| **dots.ocr** | Comparable tier |
| **Tesseract 5 + `hin.traineddata`** | Weak alone; useful floor |
| **Google Cloud Vision / Azure DI** | Not a deployment candidate — run it to establish the **accuracy ceiling** so you know what's achievable |
| **Sarvam** | Your reference target |

### 3.4 What Sarvam's own numbers predict

Sarvam's blog publishes per-language word accuracy (`100 × (1 − WER)`) on their Indic OCR Bench.
The Hindi column:

| Model | Hindi word accuracy |
|---|---|
| **Sarvam Vision** | **95.91** |
| Gemini 3 Pro | 95.12 |
| Claude Opus 4.5 | 93.08 |
| Google Cloud Vision | 90.94 |
| Gemma3-27B | 85.57 |
| GPT-5.2 | 84.86 |
| **Surya** | **81.85** |

This is a vendor-run benchmark on a vendor-held dataset — discount it accordingly. But the gap is
**14 points**, not 2, and it is directionally consistent with the independent Devanagari stress-test
paper. **Plan on the swap-only gate *not* firing.**

Two useful corollaries:

- **Google Cloud Vision at 90.94 is your realistic ceiling reference** — and it is an API you can
  buy today. If Sarvam credits are the blocker, GCV is the drop-in stopgap while you build, not a
  research project.
- **Surya at 81.85 is still ~14 points above where EasyOCR sits on degraded scans.** Even as a
  non-final answer, swapping EasyOCR → Surya is worth doing in week 4 regardless, because it raises
  the floor for every page that never reaches the fallback.

### 3.5 Decision gate

- **If Surya or PaddleOCR-VL lands within ~2 points of Sarvam on term-survival** → *stop.* Swap the
  engine in `stage2_ocr/config.py`, keep Sarvam as the low-confidence fallback, ship it. You just
  saved three months. Per §3.4 this is now the *unlikely* branch — but measure on your own corpus
  before believing a vendor table.
- **If they beat EasyOCR but trail Sarvam badly on your hard strata** → proceed to **Track A**
  (fine-tune the best one). This is the expected outcome.
- **If none of them handle CG scans at all** → **Track B**.

---

## Part 4 — Track A: fine-tune a specialist Devanagari recognizer *(recommended)*

### Architecture

Two stages, standard and well-understood:

```
page image
   → text detector      (DBNet++ or CRAFT, pretrained, light fine-tune)
       → line crops
   → line recognizer    (PARSeq or CRNN+CTC, Devanagari charset)  ← the part you actually train
       → codepoint sequence
   → reading-order sort (geometric: column detect → top-to-bottom)
```

Size: ~20–60M params total. Runs on CPU. This matters — see serving costs in Part 6.

### The critical design decision: label representation

Get this wrong and nothing else saves you.

- **Normalise every label to NFC** before training. `क़` has two encodings (precomposed vs.
  `क` + nukta). If your labels mix them, the model learns a contradictory target.
- **The exact same normalisation must be applied at index time and query time.** A model that emits
  NFC into an index built from NFD text will fail silently and look like an OCR problem for weeks.
  Add an assertion in the chunking stage.
- **Decode to codepoints, not glyphs.** Charset ≈ 128 Devanagari codepoints + digits + Latin +
  punctuation ≈ 200 classes. Do *not* build a per-ligature class set (thousands of classes, terrible
  tail coverage).
- **Let the model learn logical order directly.** Train targets in Unicode logical order, so the
  network learns the `ि`-reordering as part of the sequence task. This is precisely why a
  CTC/attention sequence model beats a segmentation pipeline on Devanagari.

### Data recipe

**(a) Synthetic pretraining — 2–5M line images.** Cheap, generated on CPU overnight.

- **Fonts:** 80–120 Devanagari Unicode fonts. Noto Sans/Serif Devanagari, Lohit, Samyak, Mangal,
  Kokila, Aparajita, Utsaah, Sanskrit Text, plus CDAC/ISM families common in Indian government docs.
- **Text corpus — this is your edge:** render lines from **your own scraped + OCR'd corpus**, not
  from Wikipedia. That gives the model the exact vocabulary that matters: scheme names, CG place
  names, officer designations, `क्रमांक` formats, department names. Retrieval accuracy on
  in-domain proper nouns is where generic models lose.
- **Degradations, tuned to match your actual scans:** photocopy contrast crush, bleed-through from
  the reverse side, JPEG blocking, 150–300 DPI resampling, ±2° skew, gaussian + salt-pepper noise,
  ink bleed/erosion, and **synthetic stamp overlays** (CG circulars are covered in them).

Calibrate degradations by comparing histograms against real page crops. Synthetic data that looks
too clean is the classic way this fails.

**(b) Real fine-tuning — 50k–200k line pairs, distilled from Sarvam.**

The engineering work here is **block→line alignment**, since Sarvam gives block-level text:

1. For each block, crop by `coordinates` (rescaled per Part 2).
2. Run a line detector inside the crop → *N* line boxes, sorted top-to-bottom.
3. Split `block.text` on `\n` → *M* text lines.
4. **Keep only blocks where N == M.** Discard the rest. You will lose 20–40% of blocks and that is
   fine — you are trading recall for label purity, which is the right trade at this stage.
5. Filter on `block.confidence` (drop < 0.5) and skip `layout_tag: image` blocks entirely — those
   contain VLM captions, not transcriptions. **Training on those would teach your model to
   hallucinate prose.**

Point 5 is a genuine trap. A caption like "छवि में एक नीले रंग की बस…" as a recognition target for a
photograph is actively poisonous.

**(c) Human-corrected hard cases — 2–5k lines.** Pull from the pages where Sarvam confidence is
lowest. Highest value per unit of labelling effort.

### Training

| | |
|---|---|
| Hardware | 1× RTX 4090 / A6000 / rented A100 |
| Synthetic pretrain | 40–100 GPU-hours |
| Real fine-tune | 10–30 GPU-hours |
| Iterations (assume 4–6 rounds) | ×3 total |
| **Total** | **~150–400 GPU-hours ≈ $150–800 rented** |
| Wall-clock | 6–8 weeks to first credible model; +4 to harden |

### What Track A gives you

✅ Fixes conjuncts/matras — the artifacts that break retrieval
✅ CPU-servable; fits your existing 16 GB box
✅ Small, debuggable, retrainable in a day once the pipeline exists
❌ No layout tags, no image captions
⚠️ Reading order from geometry only — weaker than Sarvam on complex multi-column pages

---

## Part 5 — Track B: distil a small VLM

Fine-tune a 2–3B vision-language model on `page image → structured markdown`, using your Sarvam
pairs directly as targets. This is the olmOCR recipe (itself a Qwen2-VL-7B fine-tune, trained on
8×H100).

**Data:** 20k–100k page→markdown pairs. You likely have thousands, not tens of thousands — so plan
on Sarvam credits being spent *deliberately, as a data-generation budget* rather than as
per-document runtime cost. That reframing is useful on its own: money spent on Sarvam now buys a
permanent asset instead of one document's text.

**Training:** LoRA on 2–3B ≈ 50–150 GPU-hours on A100/H100 ≈ $300–1,500. Full fine-tune, several ×.

**The blocker is serving, not training.** A 3B VLM at fp16 needs ~16 GB VRAM *permanently*, at
roughly 0.5–2 pages/sec. Your deployment is a Rocky Linux VM that, as far as this repo shows, has no
GPU. Track B implies buying or renting a GPU box forever. Track A does not.

✅ Matches Sarvam's *behaviour*: layout, reading order, tables, even captions
✅ One model, no detector/recognizer/sorter plumbing
❌ Needs a permanent GPU
❌ Hallucinates — a VLM will confidently invent a plausible `क्रमांक`. A CTC recognizer produces
   garbage you can *detect*; a VLM produces fiction you cannot. For a government records system
   this is a serious correctness risk and needs its own guardrails.

---

## Part 6 — Comparison

| | Swap engine | **Track A** | Track B | From scratch |
|---|---|---|---|---|
| Wall-clock | 1–2 weeks | 8–12 weeks | 12–16 weeks | 6–12 months |
| People | 1 | 1 | 1–2 | 3–4 |
| GPU cost (train) | $0 | $150–800 | $300–1,500 | $10k+ |
| Serving | CPU | CPU | **GPU forever** | GPU |
| Fixes conjuncts | Probably | **Yes** | Yes | Yes |
| Gives layout | Yes (Surya) | No | Yes | Yes |
| Hallucination risk | Low | **None** | **Real** | Real |
| Chance of success | High | **High** | Medium | Low |

---

## Part 7 — Recommended sequence

```
Week 0     Preserve the corpus. Stop deleting page images. ← do this first, it's cheap
Week 1–3   Gold set (300–500 pages) + metrics wired into tests/
Week 3–4   Benchmark Surya / PaddleOCR-VL / dots.ocr / Google Vision ceiling
           ┌─ GATE ─┐
           │ Within 2 pts of Sarvam? → ship the swap, STOP.       │
           └────────┘
Week 4–6   Build ocr_corpus: block→line alignment, purity filters
Week 5–7   Synthetic generator (fonts × your vocab × degradations)
Week 7–11  Train Track A. Iterate against the gold set.
Week 11–13 Integrate as primary; Sarvam threshold drops to catch the residue
Week 13+   Only if Track A plateaus below target → evaluate Track B
```

**Kill criteria — write these down now, while you're unbiased:**

- If off-the-shelf closes the gap → stop at week 4.
- If after two full training iterations Track A isn't beating EasyOCR on **term-survival** by 10+
  points → the data pipeline is the problem, not the model. Fix data, don't tune hyperparameters.
- If Track A can't reach ~80% of Sarvam's term-survival by week 13 → keep it as a *first-pass filter*
  and route the remainder to Sarvam. That is still a large win. Don't let it become a sunk-cost march.

---

## Part 8 — Things that will bite you

1. **Normalisation mismatch (highest risk).** Model emits NFC, index holds NFD, queries are NFKC →
   silent, total retrieval failure that looks exactly like an OCR bug. Assert one normalisation form
   at every boundary: OCR output, chunking, embedding, query. Do it on day one.
2. **Legacy non-Unicode fonts.** Older CG PDFs use Kruti Dev / Chanakya / DevLys — 8-bit encodings
   where the *text layer* is ASCII garbage that renders as Hindi. Your control-char gate at
   [`ocr_scanned.py:187`](core/01_preprocessing/ocr_scanned.py:187) already routes these to OCR, which is correct. But
   if you ever train on extracted text layers, these will silently poison the labels. Filter by font
   name via PyMuPDF before trusting any text layer.
3. **Digit normalisation is lossy and already active.** `normalize_numerals()` maps `०→0` globally
   ([`postprocess.py:19`](core/01_preprocessing/stage2_ocr/postprocess.py:19)). Fine for retrieval,
   but it means your OCR labels and your stored text differ. Train on **pre-normalisation** text and
   apply normalisation after, or you'll teach the model that `०` renders as `0`.
4. **Tables.** Detector + recognizer gives you cells with no structure. If tabular data matters for
   retrieval, that's separate work (table-structure model) — scope it explicitly or accept it.
5. **Stamps and signatures over text.** Common in CG circulars, near-absent from public training
   data. Your synthetic stamp augmentation is what buys robustness here.
6. **Don't train on `layout_tag: image` blocks.** Restating Part 4(b)(5) because it is the single
   easiest way to silently ruin the model.
7. **Sarvam's labels have errors too.** You are distilling a teacher, so you inherit its ceiling and
   its mistakes. Confidence-filter, and keep the human-corrected gold set strictly separate from any
   Sarvam-derived data.

---

## The reframing that makes this worth doing

Locally, **57 of 121 pages (47%)** were routed to Sarvam. That is the number to attack.

You do not need Sarvam-level accuracy. You need a primary recognizer good enough that the
`SARVAM_OCR_THRESHOLD` gate in [`stage2_ocr/config.py:42`](core/01_preprocessing/stage2_ocr/config.py:42)
fires on **5%** of pages instead of 47%.

That is a **10× cut in API spend and a 10× cut in credit-exhaustion risk** — the thing that is
blocking ingestion right now — and it is a far more achievable target than parity. The architecture
already in this repo (fast primary + confident fallback) is exactly right. It just has the wrong
primary.

---

## References

- [Sarvam Vision launch post](https://www.sarvam.ai/blogs/sarvam-vision) — the only thing Sarvam has
  published on their OCR stack; architecture sketch + benchmark tables, no paper
- [Can OCR-VLMs Read Devanagari? A Stress-Test Benchmark and Post-Correction Study](https://arxiv.org/abs/2606.29213)
  — the single most useful external resource for this project
- [Designing Production-Scale OCR for India: Multilingual and Domain-Specific Systems](https://arxiv.org/html/2602.16430v1)
- [`sarvamai/olmOCR-Bench-English`](https://huggingface.co/datasets/sarvamai/olmOCR-Bench-English) ·
  [`sarvamai/olmOCR-bench-sarvam-api`](https://github.com/sarvamai/olmOCR-bench-sarvam-api)
- [Surya OCR — olmOCR-bench results](https://www.codesota.com/ocr)
- [Open-source OCR model comparison, 2026](https://www.aimadetools.com/blog/best-open-source-ocr-models-2026/)
- [olmOCR: Unlocking Trillions of Tokens in PDFs with VLMs (training recipe)](https://arxiv.org/pdf/2502.18443)
- [IndicSTR12: A Dataset for Indic Scene Text Recognition](https://arxiv.org/html/2403.08007v1)
- [iiit-indic-hw-words: 1M+ Indic handwritten word images](https://www.semanticscholar.org/paper/iiit-indic-hw-words:-A-Dataset-for-Indic-Text-Gongidi-Jawahar/bb1bc5945bef8b12e16a2bee608ab79925a7ccea)
- [OCR Synthetic Benchmark Dataset for Indic Languages (synthesis methodology)](https://arxiv.org/pdf/2205.02543)
- [Benchmarking Scene Text Recognition in Devanagari, Telugu, Malayalam](https://arxiv.org/pdf/2104.04437)
