import {namedPortrait, sessionPerson, updatePortraits} from "/portraits.mjs";
import {nestView} from "/ordering.mjs";

const view = document.querySelector("#session-view");
const showOffline = document.querySelector("#show-offline");
const counts = document.querySelector("#node-counts");
const clearNests = document.querySelector("#clear-nests");
const selectedNests = new Set();
const table = document.querySelector("#session-table-scroll");
const rows = document.querySelector("#session-rows");
const feedback = document.querySelector("#session-feedback");

const statuses = new Map([
  ["waiting", "Waiting"], ["busy", "Busy"], ["idle", "Idle"],
  ["unknown", "Unknown"], ["offline", "Offline"],
]);
const providers = new Map([["claude", "Claude"], ["codex", "Codex"], ["agy", "Antigravity"]]);
const names = new Intl.Collator(undefined, {numeric: true});
const dateTime = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});

let sessions = [];
let signature = null;
let request;
let poller;
let refreshFailed = false;

function label(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function announce(message, error = false) {
  if (feedback.textContent !== message) feedback.textContent = message;
  feedback.dataset.error = error;
}

function currentStatus(session) {
  if (!session.online) return "offline";
  return statuses.has(session.status) ? session.status : "unknown";
}

function updateElapsedTimes() {
  const now = Date.now() / 1000;
  for (const item of rows.querySelectorAll("time[data-since]")) {
    const seconds = Math.max(0, Math.floor(now - Number(item.dataset.since)));
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor(seconds / 3600) % 24;
    const minutes = Math.floor(seconds / 60) % 60;
    if (days) item.textContent = days + "d " + hours + "h";
    else if (hours) item.textContent = hours + "h " + minutes + "m";
    else if (minutes) item.textContent = minutes + "m " + (seconds % 60) + "s";
    else item.textContent = seconds + "s";
  }
}

function renderCounts(nodes) {
  const focused = counts.contains(document.activeElement) ? document.activeElement.dataset.node : null;
  const items = [];
  for (const [node, count] of [...nodes].sort(([left], [right]) => names.compare(left, right))) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip";
    button.dataset.node = node;
    button.setAttribute("aria-pressed", selectedNests.has(node));
    button.append(label("strong", node), label("span", count.online + "/" + count.total + " online"));
    item.append(button);
    items.push(item);
  }
  counts.replaceChildren(...items);
  if (focused) [...counts.querySelectorAll("button")].find(b => b.dataset.node === focused)?.focus({preventScroll:true});
}

function renderRow(session) {
  const current = currentStatus(session);
  const row = document.createElement("tr");
  row.dataset.status = current;

  const name = document.createElement("th");
  name.className = "session-name-cell";
  name.append(namedPortrait(sessionPerson(session)));
  name.scope = "row";
  name.title = session.id;
  const status = label("span", statuses.get(current));
  status.className = "status";
  status.dataset.status = current;
  const state = document.createElement("td");
  state.append(status);

  const elapsed = label("td", "—");
  if (Number.isFinite(session.status_since)) {
    const start = new Date(session.status_since * 1000);
    const time = document.createElement("time");
    time.dataset.since = session.status_since;
    time.dateTime = start.toISOString();
    time.title = dateTime.format(start);
    elapsed.replaceChildren(time);
  }

  const tmux = label("td", session.tmux ? session.node + " " + session.tmux : "—");
  const cwd = label("td", session.cwd || "—");
  tmux.className = "session-path";
  cwd.className = "session-path";
  row.append(label("td", session.node), label("td", providers.get(session.provider) || session.provider),
    name, state, label("td", current === "waiting" && session.waiting_for ? session.waiting_for : "—"), elapsed, tmux, cwd);
  return row;
}

function renderTable(roster) {
  const {visible, totals} = nestView(sessions, selectedNests, showOffline.checked);
  renderCounts(totals);
  clearNests.hidden = visible.length > 0 || !selectedNests.size;
  const fragment = document.createDocumentFragment();
  for (const session of visible) fragment.append(renderRow(session));
  rows.replaceChildren(fragment);
  table.hidden = visible.length === 0;
  updatePortraits(roster);
  updateElapsedTimes();
}

function renderFeedback() {
  if (refreshFailed) {
    announce(signature === null ? "Could not load sessions. Use Refresh to try again." :
      "Could not refresh sessions. Showing the last results.", true);
  } else if (signature === null) {
    announce("Loading sessions…");
  } else if (table.hidden && selectedNests.size) {
    announce("No sessions match these filters.");
  } else if (!sessions.length) {
    announce("No rooks yet.");
  } else {
    announce(table.hidden ? "No rooks are online. Select Show offline sessions to see past sessions." : "");
  }
}

export async function refreshSessions(force = false) {
  if (view.hidden || request) return;
  const pending = new AbortController();
  request = pending;
  updateElapsedTimes();

  try {
    const signal = AbortSignal.any([pending.signal, AbortSignal.timeout(10000)]);
    const response = await fetch("/sessions", {signal, cache: "no-store"});
    if (!response.ok) throw new Error(String(response.status));
    const data = await response.json();
    if (pending.signal.aborted) return;
    if (!Array.isArray(data.sessions)) throw new Error("Invalid sessions response");
    const nextSignature = JSON.stringify(data.sessions);
    if (force || signature !== nextSignature) {
      sessions = data.sessions;
      renderTable(sessions);
      signature = nextSignature;
    }
    refreshFailed = false;
    renderFeedback();
  } catch {
    if (!pending.signal.aborted) {
      refreshFailed = true;
      renderFeedback();
    }
  } finally {
    if (request === pending) request = null;
  }
}

export function showSessions(visible) {
  if (view.hidden === !visible) return;
  view.hidden = !visible;
  if (visible) {
    refreshSessions(true);
    poller = window.setInterval(refreshSessions, 5000);
  } else {
    window.clearInterval(poller);
    request?.abort();
    request = null;
  }
}

showOffline.addEventListener("change", () => {
  renderTable();
  renderFeedback();
});


counts.addEventListener("click", event => {
  const button = event.target.closest("button[data-node]");
  if (!button) return;
  const node = button.dataset.node;
  if (selectedNests.has(node)) selectedNests.delete(node);
  else selectedNests.add(node);
  renderTable();
  renderFeedback();
});

clearNests.addEventListener("click", () => {
  selectedNests.clear();
  renderTable();
  renderFeedback();
  (counts.querySelector("button") || showOffline).focus();
});
