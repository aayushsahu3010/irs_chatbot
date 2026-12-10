'use strict';

// Real authenticated HTTP routes and persistent files; no model or database.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { once } = require('node:events');
const NODE = path.join(__dirname, '../core/05_webui/nodejs');
const express = require(path.join(NODE, 'node_modules/express'));
process.env.PIPELINE = 'fg2';
process.env.JWT_SECRET = 'history-tests-only';
const auth = require(path.join(NODE, 'gad/auth'));
const { createStore, createRouter } = require(path.join(NODE, 'chat-history'));
const evaluation = require(path.join(NODE, 'evaluation'));

async function main() {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'chat-history-'));
  let server;
  let base;
  const start = async () => {
    const app = express();
    const historyStore = createStore(root, 'fg2');
    app.use('/api/history', auth.requireGadAuth(), createRouter(historyStore, 'fg2'));
    app.use('/api/evaluation', auth.requireGadAuth(), evaluation.createRouter(evaluation.createStore(root, 'fg2', historyStore)));
    app.use('/finance/history', auth.requireGadAuth(), createRouter(createStore(root, 'fg'), 'fg'));
    server = app.listen(0, '127.0.0.1');
    await once(server, 'listening');
    base = `http://127.0.0.1:${server.address().port}`;
  };
  const request = async (method, suffix = '', body, owner = 'alice', prefix = '/api/history', role = 'user') => {
    const headers = { Accept: 'application/json', 'Content-Type': 'application/json' };
    if (owner) headers.Cookie = `${auth.COOKIE_NAME}=${auth.issueToken({ username: owner, role })}`;
    const response = await fetch(base + prefix + suffix, { method, headers,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
    return { status: response.status, data: await response.json(), response };
  };
  let count = 0;
  const check = (condition, label) => { assert.ok(condition, label); count++; console.log('PASS:', label); };
  try {
    await start();
    check((await request('GET', '', undefined, null)).status === 401, 'history requires a signed-in account');
    const initial = await request('GET');
    check(initial.status === 200 && initial.data.chats.length === 0
      && initial.response.headers.get('cache-control') === 'no-store', 'new account starts empty; responses are not cached');
    const messages = [{ role: 'user', text: 'GAD का पूरा नाम?' },
      { role: 'assistant', text: 'सामान्य प्रशासन विभाग [1]', success: true,
        results: [{ source: 'contact', text: 'Original passage' }], trace: [{ title: 'Searched documents' }] }];
    let result = await request('POST', '', { owner: 'bob', pipeline: 'fg', messages });
    const first = result.data.chat;
    check(result.status === 201 && first.messages[1].results[0].text === 'Original passage',
      'save a full Hindi conversation with sources and trace');
    check((await request('GET', '', undefined, 'bob')).data.chats.length === 0,
      'request body cannot select another account');
    for (const method of ['GET', 'PUT', 'PATCH', 'DELETE']) {
      const body = method === 'PUT' ? { messages } : method === 'PATCH' ? { pinned: true } : undefined;
      check((await request(method, '/' + first.id, body, 'bob')).status === 404,
        `another account cannot ${method} this chat`);
    }
    check((await request('GET', '', undefined, 'alice', '/finance/history')).data.chats.length === 0,
      'same username has separate chat history in another bot');
    const second = (await request('POST', '', { messages: [{ role: 'user', text: 'Second conversation' }] })).data.chat;
    await request('PATCH', '/' + first.id, { pinned: true });
    result = await request('GET');
    check(result.data.chats[0].id === first.id && result.data.chats[0].pinned
      && !('messages' in result.data.chats[0]), 'pinned chat sorts first; sidebar list does not download message bodies');
    const updated = [...messages, { role: 'user', text: 'And its contact?' }];
    await Promise.all([request('PATCH', '/' + first.id, { pinned: true }),
      request('PUT', '/' + first.id, { messages: updated })]);
    result = await request('GET', '/' + first.id);
    check(result.data.chat.pinned && result.data.chat.messages.length === 3,
      'concurrent automatic save preserves the independently stored pin');
    // Evaluation is for admins (84db7da); the same account name keeps its own chats.
    const reviewRequest = (method, suffix = '', body, owner = 'alice') => request(method, suffix, body, owner, '/api/evaluation', 'admin');
    check((await reviewRequest('GET', '', undefined, null)).status === 401, 'evaluation requires authentication');
    check((await request('GET', '', undefined, 'alice', '/api/evaluation', 'user')).status === 403,
      'an ordinary user account cannot open Evaluation');
    const saved = (await reviewRequest('POST', '', { chatId: first.id, messageIndex: 0,
      question: 'forged question', answer: 'forged answer' })).data.item;
    check(saved.question === messages[0].text && saved.answer === messages[1].text
      && saved.sources[0].text === 'Original passage' && saved.status === 'pending',
      'review snapshot takes the exact stored question, answer and sources, not request-supplied text');
    await Promise.all([reviewRequest('POST', '', { chatId: first.id, messageIndex: 0 }),
      reviewRequest('POST', '', { chatId: first.id, messageIndex: 0 })]);
    check((await reviewRequest('GET')).data.items.length === 1, 'repeated clicks/retries save one evaluation');
    check((await reviewRequest('POST', '', { chatId: first.id, messageIndex: 2 })).status === 400,
      'cannot save a question whose answer has not arrived');
    check((await reviewRequest('POST', '', { chatId: first.id, messageIndex: 1 })).status === 400,
      'cannot pair an assistant message with the next question');
    check((await reviewRequest('GET', '', undefined, 'bob')).data.items.length === 0
      && (await reviewRequest('GET', '/' + saved.id, undefined, 'bob')).status === 404,
      'another account cannot list or read saved evaluations');
    check((await reviewRequest('POST', '', { chatId: first.id, messageIndex: 0 }, 'bob')).status === 404
      && (await reviewRequest('PATCH', '/' + saved.id, { reviewed: true }, 'bob')).status === 404,
      'another account cannot flag or review someone else\'s chat');
    await reviewRequest('PATCH', '/' + saved.id, { reviewed: true });
    const duplicate = (await reviewRequest('POST', '', { chatId: first.id, messageIndex: 0 })).data.item;
    check(duplicate.status === 'reviewed' && duplicate.reviewedAt, 'duplicate saves preserve review status');
    const otherBot = evaluation.createStore(root, 'fg', createStore(root, 'fg'));
    check((await otherBot.list('alice')).length === 0, 'evaluation queues are separated between bots');
    await new Promise(resolve => server.close(resolve));
    await start();
    result = await request('GET', '/' + first.id);
    check(result.data.chat.messages[0].text === messages[0].text && result.data.chat.pinned,
      'conversation and pin survive a server/store restart');
    check((await reviewRequest('GET', '/' + saved.id)).data.item.status === 'reviewed',
      'evaluation snapshot and review status survive a server restart');
    await reviewRequest('PATCH', '/' + saved.id, { reviewed: false });
    check((await reviewRequest('GET')).data.items[0].status === 'pending', 'reviewed item can be returned to needs review');
    check((await request('PUT', '/' + first.id, { messages: [{ role: 'system', text: 'invalid' }] })).status === 400,
      'invalid message roles are rejected');
    check((await request('GET', '/not-a-chat-id')).status === 400, 'invalid file IDs are rejected');
    // The page sends a save as {b64: base64(JSON)}: the office firewall in front of the bot
    // answered 403 to bodies with tag-like text (an OCR table in a source, "<think>").
    const tagged = [{ role: 'user', text: 'अवकाश?' },
      { role: 'assistant', text: '<think>x</think>15 दिन [1]', success: true,
        results: [{ label: 'नियम', text: '<table><tr><td>Upto one week</td></tr></table>' }] }];
    const b64 = Buffer.from(JSON.stringify({ messages: tagged }), 'utf8').toString('base64');
    check(!/[<>]/.test(b64), 'an encoded save carries no tag-like text');
    result = await request('PUT', '/' + first.id, { b64 });
    check(result.status === 200 && result.data.chat.messages[1].results[0].text.includes('<td>Upto one week')
      && result.data.chat.messages[0].text === 'अवकाश?', 'an encoded save is decoded and stored as sent (Hindi, tables)');
    const made = await request('POST', '', { b64: Buffer.from(JSON.stringify({ messages: tagged })).toString('base64') });
    check(made.status === 201 && made.data.chat.messages.length === 2, 'an encoded new chat is created');
    await request('DELETE', '/' + made.data.chat.id);
    check((await request('PUT', '/' + first.id, { b64: '%%%not base64%%%' })).status === 400,
      'a broken encoded save is refused');
    await request('PATCH', '/' + first.id, { pinned: false });
    check(!(await request('GET', '/' + first.id)).data.chat.pinned, 'unpin persists');
    await request('DELETE', '/' + second.id);
    check((await request('GET', '/' + second.id)).status === 404, 'delete removes the saved chat');
    check((await request('PUT', '/' + second.id, { messages })).status === 404,
      'late automatic saves cannot recreate a deleted chat');
    check((await request('GET')).data.chats.length === 1, 'deleting one chat preserves the others');
    await request('DELETE', '/' + first.id);
    check((await reviewRequest('GET', '/' + saved.id)).data.item.answer === messages[1].text,
      'evaluation retains the answer snapshot after the original chat is deleted');
    await testFrontend({ base: () => base, check, NODE, auth });
    console.log(`\nALL ${count} CHAT-HISTORY CHECKS PASSED`);
  } finally {
    if (server) await new Promise(resolve => server.close(resolve));
    assert.equal(path.dirname(path.resolve(root)), path.resolve(os.tmpdir()));
    await fs.rm(root, { recursive: true, force: true });
  }
}

// A small DOM harness exercises the real frontend history/save/send handlers
// against the real HTTP store, including a fresh browser context on reload.
async function testFrontend({ base, check, NODE, auth }) {
  const vm = require('node:vm');
  class Element {
    constructor() {
      this.children = []; this.listeners = {}; this.style = {}; this.dataset = {};
      this.value = ''; this.textContent = ''; this.innerHTML = ''; this.disabled = false;
      const classes = new Set();
      this.classList = { add: x => classes.add(x), remove: x => classes.delete(x),
        toggle: (x, on) => on ? classes.add(x) : classes.delete(x) };
    }
    appendChild(el) { this.children.push(el); el.parent = this; return el; }
    prepend(el) { this.children.unshift(el); }
    replaceChildren(...els) { this.children = els; }
    addEventListener(event, fn) { this.listeners[event] = fn; }
    setAttribute() {}
    querySelector() { return null; }
    querySelectorAll() { return []; }
    scrollIntoView() {}
    focus() {}
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); }
  }
  const storage = new Map();
  // index.html loads the shared chat UI (window.ChatUI) before app.js; so does this.
  // app.js takes renderAnswer from ChatUI as a constant, so the stub goes in before it.
  const source = (await fs.readFile(path.join(NODE, 'public/chat-ui.js'), 'utf8')) + '\n' +
    'window.ChatUI.renderAnswer = text => text;\n' +
    (await fs.readFile(path.join(NODE, 'public/app.js'), 'utf8'))
    .replace(/initTheme\(\);\s*boot\(\);\s*$/, '');
  const load = () => {
    const elements = new Map();
    const document = { getElementById(id) {
      if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id);
    }, createElement: () => new Element(), body: new Element() };
    const context = vm.createContext({ document, window: {}, console, confirm: () => true,
      localStorage: { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) },
      fetch: (url, options = {}) => fetch(base() + url, { ...options, headers: { ...options.headers,
        Cookie: `${auth.COOKIE_NAME}=${auth.issueToken({ username: 'frontend', role: 'admin' })}` } }),
      setTimeout: () => 0, clearTimeout() {}, requestAnimationFrame: () => 0, cancelAnimationFrame() {},
      setInterval: () => 0, clearInterval() {}, TextEncoder, btoa,   // browser globals app.js uses
    });
    vm.runInContext(source + `
      toast = () => {};
      closeDrawer = closePdfPanel = () => {};
      buildQueryDebug = () => document.createElement('div');   // query-debug.js (admins), not loaded here
      appendMessage = (role, text) => { const el = document.createElement('div'); el.textContent = text; ui.chatMessages.appendChild(el); return el; };
      appendStreamingMessage = () => ({ msg: document.createElement('div'), bodyEl: document.createElement('div'), statusEl: document.createElement('div'), textEl: document.createElement('div') });
      streamQuery = async (text, thinking, handlers) => handlers.onDone({ success: true, answer: 'Saved answer', results: [] });
      globalThis.client = { state, ui, loadChats, saveCurrentChat, clearCurrentChat, openChat, chatAction, sendQuery,
        makeReviewButton, saveForReview, refreshReviewButtons };
    `, context);
    context.client.state.initialized = true;
    context.client.state.isAdmin = true;             // review buttons are admin-only
    return context.client;
  };
  let client = load();
  await client.loadChats();
  client.ui.queryInput.value = 'First conversation';
  await client.sendQuery();
  const firstId = client.state.chatId;
  check(firstId && client.state.messages.length === 2, 'frontend saves a whole exchange under one conversation title');
  client.ui.queryInput.value = 'Follow-up';
  await client.sendQuery();
  check(client.state.chats.length === 1 && client.state.messages.length === 4,
    'follow-up questions stay in the same recent chat');
  const reviewButton = client.makeReviewButton(2);
  client.refreshReviewButtons();
  check(!reviewButton.disabled && reviewButton.title.includes('review'),
    'completed question has an accessible review button');
  await client.saveForReview(2, reviewButton);
  check(reviewButton.disabled && reviewButton.title.includes('Saved for review'),
    'clicking review saves the selected exchange and marks its button saved');
  const frontendReviews = await fetch(base() + '/api/evaluation', { headers: {
    Cookie: `${auth.COOKIE_NAME}=${auth.issueToken({ username: 'frontend', role: 'admin' })}` } }).then(r => r.json());
  check(frontendReviews.items.length === 1 && frontendReviews.items[0].question === 'Follow-up'
    && frontendReviews.items[0].answer === 'Saved answer', 'review button saves its own question and matching answer');
  client = load();
  await client.loadChats();
  check(client.state.chatId === firstId && client.state.messages.length === 4 && client.state.turns.length === 2,
    'page reload restores messages and follow-up context from the server');
  check(client.state.evaluationIndexes.has(2), 'saved review indicator is restored when a chat is reopened');
  await client.chatAction(client.state.chats[0], 'pin');
  check(client.state.chats[0].pinned && client.ui.chatList.children[0].children.some(e => e.textContent === 'Pinned'),
    'pin action updates persistent data and sidebar badge');
  client.clearCurrentChat();
  client.ui.queryInput.value = 'Second conversation';
  await client.sendQuery();
  check(client.state.chats.length === 2 && client.state.turns.length === 1, 'new chat keeps previous history and isolates follow-up context');
  await client.openChat(firstId);
  check(client.state.messages.length === 4 && client.state.turns.length === 2, 'clicking an older chat reopens its own conversation');
  const row = client.ui.chatList.children[0];
  const details = row.children.find(e => e.className === 'chat-options');
  check(details && details.children[0].textContent === '⋯'
    && details.children[1].children.map(e => e.textContent).join(',') === 'Unpin,Delete',
    'each conversation exposes a three-dot menu with pin/unpin and delete');
  await client.chatAction(client.state.chats.find(c => c.id === firstId), 'delete');
  check(client.state.chatId === null && client.state.messages.length === 0 && client.state.chats.length === 1,
    'deleting the open chat clears its messages and preserves the other chat');
  const html = await fs.readFile(path.join(NODE, 'public/index.html'), 'utf8');
  check(html.includes('Recent chats') && !html.includes('model-panel') && !html.includes('Recent questions'),
    'sidebar shows recent chats and removes the answer-model and recent-question sections');
  check(html.includes('href="evaluation.html"') && html.includes('Evaluation'), 'Evaluation is linked from the left panel');

  const elements = new Map();
  // The page starts on DOMContentLoaded (component evaluation, tabs); this test drives
  // the review queue directly, so page start-up is not run.
  const document = { getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id);
  }, createElement: () => new Element(), addEventListener() {} };
  document.getElementById('filter').value = 'pending';
  // The page also mounts the verified-corrections editor (corrections-ui.js, its own
  // feature); a stand-in here, as this test is about the review queue.
  const evaluationContext = vm.createContext({ document, console,
    window: { VerifiedCorrections: { mount: () => ({ load() {} }) }, addEventListener() {}, location: { hash: '' } },
    fetch: (url, options = {}) => fetch(base() + url, { ...options, headers: { ...options.headers,
      Cookie: `${auth.COOKIE_NAME}=${auth.issueToken({ username: 'frontend', role: 'admin' })}` } }),
  });
  const evaluationSource = (await fs.readFile(path.join(NODE, 'public/evaluation.js'), 'utf8'))
    .replace(/load\(\);\s*$/, '');
  // The review queue: loadCorrectionsQueue / renderQueue (evaluation.js, 2d305ee).
  vm.runInContext(evaluationSource + '\nglobalThis.reviewPage = { load: loadCorrectionsQueue, render: renderQueue };',
    evaluationContext);
  await evaluationContext.reviewPage.load();
  const evaluationList = document.getElementById('evaluation-list');
  check(evaluationList.children.length === 1 && evaluationList.children[0].children[2].textContent === 'Follow-up'
    && evaluationList.children[0].children[4].textContent === 'Saved answer',
    'Evaluation page displays the exact question and answer, even after chat deletion');
  // The footer holds "Correct answer" (verified corrections) and the review toggle.
  const footerButton = (label) => evaluationList.children[0].children[5].children.find(e => e.textContent === label);
  const reviewAction = footerButton('Mark reviewed');
  check(reviewAction && footerButton('Correct answer'), 'pending evaluation has a review action (and Correct answer)');
  await reviewAction.listeners.click();
  check(evaluationList.children.length === 0 && document.getElementById('counts').textContent.includes('1 reviewed'),
    'marking reviewed removes an item from the pending view and updates counts');
  document.getElementById('filter').value = 'reviewed';
  evaluationContext.reviewPage.render();
  check(evaluationList.children.length === 1 && !!footerButton('Needs review'),
    'reviewed filter retains the saved answer and offers return to needs review');
}

main().catch(err => { console.error(err); process.exitCode = 1; });
