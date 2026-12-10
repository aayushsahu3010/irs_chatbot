const status = document.querySelector("#status");
const list = document.querySelector("#versions");
const token = document.querySelector("#token");

async function api(path, options = {}) {
  const response = await fetch(path, {...options, headers: {...options.headers, Authorization: "Bearer " + token.value}});
  if (!response.ok) throw new Error("Request failed (" + response.status + ").");
  return response;
}

async function refresh() {
  const rows = await (await api("/api/admin/documents")).json();
  list.replaceChildren();
  for (const row of rows) {
    const card = document.createElement("article");
    const title = document.createElement("h3");
    title.textContent = row.title;
    const summary = document.createElement("p");
    summary.textContent = [row.state, row.job_state, row.error_code, row.language, row.authority, row.document_id].filter(Boolean).join(" · ");
    card.append(title, summary);
    const actions = document.createElement("div");
    actions.className = "bar";
    const commands = {pending_review: ["approve", "reject"], approved: ["reindex", "withdraw"], failed: ["retry"]};
    for (const command of commands[row.state] || []) {
      const button = document.createElement("button");
      button.textContent = command;
      button.onclick = () => run(async () => {
        await api(`/api/admin/documents/${row.id}/${command}`, {method: "POST"});
        await refresh();
      });
      actions.append(button);
    }
    const preview = document.createElement("button");
    preview.textContent = "Download source";
    preview.onclick = () => run(async () => {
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
    review.textContent = "Review indexed text";
    review.onclick = () => run(async () => {
      const passages = await (await api(`/api/admin/documents/${row.id}/review`)).json();
      const text = document.createElement("pre");
      text.textContent = passages.map(passage =>
        [passage.page ? "Page " + passage.page : passage.section, passage.original_text].filter(Boolean).join("\n")
      ).join("\n\n");
      card.append(text);
      review.disabled = true;
    });
    actions.append(review);
    card.append(actions);
    if (["draft", "pending_review", "failed"].includes(row.state)) {
      const metadata = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "Edit metadata";
      const editor = document.createElement("form");
      for (const [name, value, caption] of [
        ["title", row.title, "Title"], ["hazard", row.hazard, "Hazard code"],
        ["authority", row.authority, "Authority"], ["notes", row.review_notes || "", "Review notes"],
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
      save.textContent = "Save metadata";
      editor.append(save);
      editor.onsubmit = event => {
        event.preventDefault();
        run(async () => {
          await api("/api/admin/documents/" + row.id, {method: "PATCH",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(Object.fromEntries(new FormData(editor)))});
          await refresh();
        });
      };
      metadata.append(summary, editor);
      card.append(metadata);
    }
    list.append(card);
  }
}

async function run(action) {
  status.textContent = "Working…";
  try { await action(); status.textContent = "Done."; }
  catch (error) { status.textContent = error.message; }
}

document.querySelector("#refresh").onclick = () => run(refresh);
document.querySelector("#metrics").onclick = () => run(async () => {
  document.querySelector("#analytics").textContent = JSON.stringify(
    await (await api("/api/admin/analytics")).json(), null, 2);
});
document.querySelector("#upload").onsubmit = event => {
  event.preventDefault();
  const data = new FormData(event.currentTarget);
  const files = data.getAll("files");
  data.delete("files");
  run(async () => {
    for (const file of files) {
      data.set("file", file);
      await api("/api/admin/documents", {method: "POST", body: data});
    }
    await refresh();
  });
};
