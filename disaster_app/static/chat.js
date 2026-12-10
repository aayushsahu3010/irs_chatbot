const form = document.querySelector("#chat");
const question = document.querySelector("#question");
const status = document.querySelector("#status");
const conversation = document.querySelector("#conversation");
const regenerate = document.querySelector("#regenerate");
const documentList = document.querySelector("#documents");
let lastRequest;
let previous = "";

async function ask(payload) {
  lastRequest = payload;
  status.textContent = "Searching approved documents…";
  document.querySelector("#send").disabled = true;
  regenerate.disabled = true;
  document.querySelector("#new").disabled = true;
  try {
    const response = await fetch("/api/chat", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
    if (!response.ok) throw new Error("Answer service is unavailable or the request is invalid.");
    const result = await response.json();
    const card = document.createElement("article");
    const title = document.createElement("h3");
    title.textContent = payload.question;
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
    previous = payload.question;
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    document.querySelector("#send").disabled = false;
    regenerate.disabled = false;
    document.querySelector("#new").disabled = false;
  }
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
  ask({question: question.value, previous_question: previous, language: fields.get("language"),
       hazard: fields.get("hazard") || null, document_ids: ids});
};
regenerate.onclick = () => { if (lastRequest) ask(lastRequest); };
document.querySelector("#new").onclick = () => {
  lastRequest = undefined;
  previous = "";
  conversation.replaceChildren();
  form.reset();
  status.textContent = "";
  regenerate.disabled = true;
  question.focus();
};
for (const button of document.querySelectorAll("[data-question]")) {
  button.onclick = () => { question.value = button.dataset.question; question.focus(); };
}
fetch("/api/documents").then(response => response.ok ? response.json() : [])
  .then(rows => rows.forEach(row => documentList.add(new Option(row.title, row.document_id))))
  .catch(() => {});
