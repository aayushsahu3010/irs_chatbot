const form = document.querySelector("#chat");
const question = document.querySelector("#question");
const status = document.querySelector("#status");
const conversation = document.querySelector("#conversation");
const regenerate = document.querySelector("#regenerate");
const documentList = document.querySelector("#documents");
const historyList = document.querySelector("#history");
const deleteButton = document.querySelector("#delete");
const requestHeaders = {"Content-Type": "application/json", "X-Disaster-Request": "1"};
let lastRequest;
let conversationId = "";

async function updateHistory() {
  const response = await fetch("/api/conversations");
  if (!response.ok) return;
  const rows = await response.json();
  historyList.replaceChildren(new Option("New conversation", ""));
  for (const row of rows) {
    historyList.add(new Option(row.title || "Untitled conversation", row.id));
  }
  historyList.value = conversationId;
  deleteButton.disabled = !conversationId;
}

async function ensureConversation() {
  if (conversationId) return;
  const response = await fetch("/api/conversations", {method: "POST", headers: requestHeaders});
  if (!response.ok) throw new Error("Could not start a conversation.");
  conversationId = (await response.json()).id;
}

async function ask(payload) {
  lastRequest = payload;
  status.textContent = "Searching approved documents…";
  document.querySelector("#send").disabled = true;
  regenerate.disabled = true;
  document.querySelector("#new").disabled = true;
  historyList.disabled = true;
  deleteButton.disabled = true;
  try {
    await ensureConversation();
    const response = await fetch("/api/chat", {method: "POST", headers: requestHeaders,
      body: JSON.stringify({...payload, conversation_id: conversationId})});
    if (!response.ok) throw new Error("Answer service is unavailable or the request is invalid.");
    render(payload.question, await response.json());
    status.textContent = "";
    await updateHistory().catch(() => {});
  } catch (error) {
    status.textContent = error.message;
  } finally {
    document.querySelector("#send").disabled = false;
    regenerate.disabled = false;
    document.querySelector("#new").disabled = false;
    historyList.disabled = false;
    deleteButton.disabled = !conversationId;
  }
}

function render(asked, result) {
    const card = document.createElement("article");
    const title = document.createElement("h3");
    title.textContent = asked;
    const text = document.createElement("p");
    text.className = "message";
    text.lang = result.language === "hi" ? "hi" : result.language === "hinglish" ? "hi-Latn" : "en";
    text.textContent = result.answer;
    card.append(title, text);
    for (const source of result.sources) {
      const link = document.createElement("a");
      link.href = source.url;
      link.textContent = `[${source.number}] ${source.title}${source.page ? " · page " + source.page : source.section ? " · " + source.section : ""}`;
      const line = document.createElement("p");
      line.append(link);
      card.append(line);
      if (source.excerpt) {
        const details = document.createElement("details");
        const label = document.createElement("summary");
        label.textContent = "Supporting excerpt";
        const quote = document.createElement("blockquote");
        quote.textContent = source.excerpt;
        details.append(label, quote);
        card.append(details);
      }
    }
    const actions = document.createElement("div");
    actions.className = "bar";
    for (const [label, action] of [
      ["Copy response", () => navigator.clipboard.writeText(result.answer)],
      ["Helpful", () => rate(1)], ["Not helpful", () => rate(-1)],
    ]) {
      const button = document.createElement("button");
      button.textContent = label;
      button.onclick = async () => {
        try { await action(); status.textContent = label === "Copy response" ? "Copied." : "Feedback saved."; }
        catch { status.textContent = "Action could not be completed."; }
      };
      actions.append(button);
    }
    card.append(actions);
    conversation.prepend(card);
}

async function rate(rating) {
  const result = await fetch("/api/feedback", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({rating})});
  if (!result.ok) throw new Error("Feedback unavailable");
}

form.onsubmit = event => {
  event.preventDefault();
  const fields = new FormData(form);
  const ids = Array.from(documentList.selectedOptions, option => option.value);
  if (ids.length > 3) { status.textContent = "Select up to three documents."; return; }
  ask({question: question.value, language: fields.get("language"),
       hazard: fields.get("hazard") || null, document_ids: ids});
};
regenerate.onclick = () => { if (lastRequest) ask(lastRequest); };
document.querySelector("#new").onclick = () => {
  lastRequest = undefined;
  conversationId = "";
  historyList.value = "";
  deleteButton.disabled = true;
  conversation.replaceChildren();
  form.reset();
  status.textContent = "";
  regenerate.disabled = true;
  question.focus();
};
historyList.onchange = async () => {
  const id = historyList.value;
  if (!id) { document.querySelector("#new").click(); return; }
  historyList.disabled = true;
  deleteButton.disabled = true;
  document.querySelector("#send").disabled = true;
  document.querySelector("#new").disabled = true;
  try {
    const response = await fetch("/api/conversations/" + id);
    if (!response.ok) throw new Error("Conversation could not be loaded.");
    const rows = await response.json();
    conversationId = id;
    conversation.replaceChildren();
    lastRequest = undefined;
    regenerate.disabled = true;
    for (const row of rows) render(row.question, row.response);
    status.textContent = "";
  } catch (error) {
    historyList.value = conversationId;
    status.textContent = error.message;
  } finally {
    historyList.disabled = false;
    deleteButton.disabled = !conversationId;
    document.querySelector("#send").disabled = false;
    document.querySelector("#new").disabled = false;
  }
};
deleteButton.onclick = async () => {
  if (!conversationId || !window.confirm("Delete this conversation?")) return;
  const response = await fetch("/api/conversations/" + conversationId, {method: "DELETE", headers: requestHeaders});
  if (!response.ok) { status.textContent = "Conversation could not be deleted."; return; }
  document.querySelector("#new").click();
  await updateHistory().catch(() => {});
};
updateHistory().catch(() => {});
for (const button of document.querySelectorAll("[data-question]")) {
  button.onclick = () => { question.value = button.dataset.question; question.focus(); };
}
fetch("/api/documents").then(response => response.ok ? response.json() : [])
  .then(rows => rows.forEach(row => documentList.add(new Option(row.title, row.document_id))))
  .catch(() => {});
