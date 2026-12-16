const statusEl = document.querySelector("#status");
const listEl = document.querySelector("#versions");
const tokenEl = document.querySelector("#token");
const healthGrid = document.querySelector("#health-grid");
const replaceSelect = document.querySelector("#replace-select");
const analyticsCard = document.querySelector("#analytics-card");
const analyticsPre = document.querySelector("#analytics");
const testOutput = document.querySelector("#test-output");

let allDocuments = [];
let activeFilter = "all";

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...options.headers, Authorization: "Bearer " + tokenEl.value },
  });
  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      if (data && data.error) detail = ": " + data.error;
    } catch {
      // ignore non-json
    }
    throw new Error("Request failed (" + response.status + ")" + detail);
  }
  return response;
}

function makeStatCard(label, value, tone = "") {
  const card = document.createElement("div");
  card.className = "stat-card" + (tone ? " stat-card--" + tone : "");
  const title = document.createElement("span");
  title.className = "stat-label";
  title.textContent = label;
  const num = document.createElement("strong");
  num.className = "stat-value";
  num.textContent = String(value);
  card.append(title, num);
  return card;
}

function renderHealth(jobSummary, docs, readyOk, models) {
  healthGrid.replaceChildren();
  const counts = { approved: 0, pending_review: 0, failed: 0, active: 0 };
  for (const doc of docs) {
    if (doc.state === "approved") counts.approved += 1;
    else if (doc.state === "pending_review") counts.pending_review += 1;
    else if (doc.state === "failed") counts.failed += 1;
    if (["queued", "running", "processing", "extracting", "needs_ocr", "chunking", "embedding"].includes(doc.job_state)) {
      counts.active += 1;
    }
  }
  healthGrid.append(
    makeStatCard("KB Readiness", readyOk ? "Ready" : "Unavailable", readyOk ? "ok" : "warn"),
    makeStatCard("Approved & Live", counts.approved, "ok"),
    makeStatCard("Pending Review", counts.pending_review, counts.pending_review > 0 ? "notice" : ""),
    makeStatCard("Active Jobs", counts.active),
    makeStatCard("Failed Jobs", counts.failed, counts.failed > 0 ? "warn" : ""),
    makeStatCard("Indexed Passages", jobSummary?.passages ?? 0),
    makeStatCard("Inference Models", models.length ? models.join(", ") : "Unavailable")
  );
}

function updateReplaceDropdown(docs) {
  const seen = new Map();
  for (const row of docs) {
    if (!seen.has(row.document_id)) {
      seen.set(row.document_id, `${row.title} (${row.hazard})`);
    }
  }
  replaceSelect.replaceChildren(new Option("Create new document", ""));
  for (const [docId, label] of seen.entries()) {
    replaceSelect.add(new Option(label, docId));
  }
}

function renderDocuments() {
  listEl.replaceChildren();
  const filtered = allDocuments.filter((row) => {
    if (activeFilter === "all") return true;
    if (activeFilter === "other") return ["superseded", "withdrawn", "draft"].includes(row.state);
    return row.state === activeFilter;
  });

  if (filtered.length === 0) {
    const empty = document.createElement("p");
    empty.className = "admin-hint";
    empty.textContent = "No document versions match the selected filter.";
    listEl.append(empty);
    return;
  }

  for (const row of filtered) {
    const card = document.createElement("article");
    card.className = "doc-card";

    const head = document.createElement("div");
    head.className = "doc-head";
    const title = document.createElement("h3");
    title.textContent = row.title;
    const badge = document.createElement("span");
    badge.className = "state-badge state-badge--" + row.state;
    badge.textContent = row.state.replace("_", " ");
    head.append(title, badge);

    const summary = document.createElement("p");
    summary.className = "doc-meta";
    summary.textContent = [
      "Hazard: " + row.hazard,
      "Authority: " + row.authority,
      "Lang: " + (row.language || "unknown"),
      "Passages: " + (row.passage_count ?? 0),
      row.ocr_used ? "OCR: Yes" : null,
      "Job: " + (row.job_state || "none") + (row.stage_detail ? " (" + row.stage_detail + ")" : ""),
      row.error_code ? "Error: " + row.error_code : null,
      row.source_path ? "Source: " + row.source_path : null,
    ].filter(Boolean).join(" · ");
    card.append(head, summary);

    const actions = document.createElement("div");
    actions.className = "bar";
    const commands = {
      pending_review: ["approve", "reject"],
      approved: ["reindex", "withdraw"],
      failed: ["retry"],
    };
    for (const command of commands[row.state] || []) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = command === "approve" ? "Approve & Publish" : command.charAt(0).toUpperCase() + command.slice(1);
      if (command === "approve") button.className = "btn-approve";
      if (command === "withdraw" || command === "reject") button.className = "btn-danger";
      button.onclick = () =>
        run(async () => {
          await api(`/api/admin/documents/${row.id}/${command}`, { method: "POST" });
          await refresh();
        });
      actions.append(button);
    }

    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "btn-secondary";
    preview.textContent = "Download Original";
    preview.onclick = () =>
      run(async () => {
        const result = await api("/sources/" + row.id);
        const url = URL.createObjectURL(await result.blob());
        const link = document.createElement("a");
        link.href = url;
        link.download = row.filename;
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      });
    actions.append(preview);

    const review = document.createElement("button");
    review.type = "button";
    review.className = "btn-secondary";
    review.textContent = "Inspect Passages";
    review.onclick = () =>
      run(async () => {
        const passages = await (await api(`/api/admin/documents/${row.id}/review`)).json();
        const text = document.createElement("pre");
        text.className = "admin-pre";
        text.textContent = passages.length
          ? passages
              .map((p, idx) =>
                [`#${idx + 1}`, p.page ? "Page " + p.page : p.section, p.kind, p.original_text]
                  .filter(Boolean)
                  .join(" · ")
              )
              .join("\n\n")
          : "No extracted passages stored for this version.";
        card.append(text);
        review.disabled = true;
      });
    actions.append(review);
    card.append(actions);

    if (["draft", "pending_review", "failed"].includes(row.state)) {
      const metadata = document.createElement("details");
      const labelSummary = document.createElement("summary");
      labelSummary.textContent = "Edit metadata & review notes";
      const editor = document.createElement("form");
      editor.className = "fields";
      for (const [name, value, caption] of [
        ["title", row.title, "Title"],
        ["hazard", row.hazard, "Hazard code"],
        ["authority", row.authority, "Authority"],
        ["notes", row.review_notes || "", "Review notes"],
      ]) {
        const label = document.createElement("label");
        label.textContent = caption;
        const input = document.createElement("input");
        input.name = name;
        input.value = value;
        label.append(input);
        editor.append(label);
      }
      const save = document.createElement("button");
      save.type = "submit";
      save.textContent = "Save metadata";
      editor.append(save);
      editor.onsubmit = (event) => {
        event.preventDefault();
        run(async () => {
          await api("/api/admin/documents/" + row.id, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(Object.fromEntries(new FormData(editor))),
          });
          await refresh();
        });
      };
      metadata.append(labelSummary, editor);
      card.append(metadata);
    }

    listEl.append(card);
  }
}

async function refresh() {
  const [docsRes, jobsRes, readyRes, providerRes] = await Promise.all([
    api("/api/admin/documents"),
    api("/api/admin/jobs").catch(() => null),
    fetch("/health/ready").catch(() => ({ ok: false })),
    api("/api/admin/provider").catch(() => null),
  ]);
  allDocuments = await docsRes.json();
  const jobSummary = jobsRes ? await jobsRes.json() : null;
  const providerData = providerRes ? await providerRes.json() : { models: [] };

  renderHealth(jobSummary, allDocuments, Boolean(readyRes.ok), providerData.models || []);
  updateReplaceDropdown(allDocuments);
  renderDocuments();
}

async function run(action) {
  statusEl.textContent = "Working…";
  try {
    const msg = await action();
    statusEl.textContent = typeof msg === "string" && msg ? msg : "Done.";
  } catch (error) {
    statusEl.textContent = error.message;
  }
}

document.querySelectorAll("#filter-tabs .tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#filter-tabs .tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    activeFilter = btn.dataset.filter || "all";
    renderDocuments();
  });
});

document.querySelector("#refresh").onclick = () => run(refresh);

document.querySelector("#reconcile").onclick = () =>
  run(async () => {
    const res = await (await api("/api/admin/reconcile", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).json();
    await refresh();
    return `Incoming scan: ${res.scanned} scanned, ${res.queued} queued, ${res.updated} updated, ${res.skipped} unchanged, ${res.quarantined} quarantined.`;
  });

document.querySelector("#retry-all").onclick = () =>
  run(async () => {
    const res = await (await api("/api/admin/jobs/retry-failed", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).json();
    await refresh();
    return `Requeued ${res.requeued} failed job(s).`;
  });

document.querySelector("#metrics").onclick = () =>
  run(async () => {
    analyticsCard.hidden = false;
    analyticsPre.textContent = JSON.stringify(await (await api("/api/admin/analytics")).json(), null, 2);
  });

document.querySelector("#upload").onsubmit = (event) => {
  event.preventDefault();
  const data = new FormData(event.currentTarget);
  const files = data.getAll("files");
  data.delete("files");
  if (!data.get("document_id")) data.delete("document_id");
  run(async () => {
    for (const file of files) {
      data.set("file", file);
      await api("/api/admin/documents", { method: "POST", body: data });
    }
    await refresh();
  });
};

document.querySelector("#reviewer-test").onsubmit = (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  run(async () => {
    testOutput.textContent = "Running reviewer query…";
    const res = await (
      await api("/api/admin/test-chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: data.get("question"),
          language: data.get("language"),
          include_pending: form.querySelector("[name=include_pending]").checked,
        }),
      })
    ).json();
    testOutput.textContent = JSON.stringify(res, null, 2);
  });
};
