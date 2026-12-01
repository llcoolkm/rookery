import "/themes/themes.js";
import {byRecentChange, orderedPair} from "/ordering.mjs";
import {refreshSessions, showSessions} from "/sessions.js";

const $ = selector => document.querySelector(selector);
const workspace = $(".workspace");
const search = $("#search");
const filters = $("#filters");
const list = $("#thread-list");
const loadOlder = $("#load-older");
const transcript = $("#messages");
const back = $("#back");
const gear = $("#gear");
const popover = $("#pop");
const themeBase = "/themes";
const providers = {claude: "Claude", codex: "Codex", agy: "AGY"};
const fullDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
const dayFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "full"});
const clock = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
const dark = matchMedia("(prefers-color-scheme: dark)");
const activeFilters = new URLSearchParams();
const threads = new Map();
const avatarAssignments = {slots: new Map(), online: new Set()};
let onlineIds;
let sessions = [];
let selectedId = null;
let nextBefore = null;
let listRequest;
let transcriptRequest;
let railRequest;
let railTimer;
let filterTimer;
let railSignature;
let haveThreads = false;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function readSetting(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function saveSetting(key, value) {
  try { localStorage.setItem(key, value); } catch { /* Storage is optional. */ }
}

const themes = window.ROOKERY_THEMES;
let theme = readSetting("rookery.avatarTheme");
if (!Object.hasOwn(themes, theme)) theme = "corvids-vibrant";
let mode = readSetting("rookery.mode");
if (!["light", "dark", "system"].includes(mode)) mode = "system";

function portrait(person) {
  const tile = el("span", "av");
  tile.dataset.id = person.id || "";
  if (person.system || person.id === "hub") tile.dataset.system = "true";
  const picture = el("img", "a");
  picture.alt = "";
  tile.append(picture);
  if (!tile.dataset.system) {
    const badge = el("img", "b");
    badge.alt = "";
    badge.src = themeBase + "/badges/" + (Object.hasOwn(providers, person.provider) ? person.provider : "unknown") + ".svg";
    tile.append(badge);
  }
  tile.title = description(person);
  return tile;
}

function updatePortraits() {
  const tiles = [...workspace.querySelectorAll(".av")];
  const ids = tiles.filter(tile => !tile.dataset.system && tile.dataset.id).map(tile => tile.dataset.id);
  window.rookeryAssign(onlineIds, ids, themes[theme].variants.length, avatarAssignments);
  for (const tile of tiles) {
    tile.classList.toggle("sq", themes[theme].shape === "square");
    const person = tile.dataset.system || avatarAssignments.slots.has(tile.dataset.id) ? tile.dataset : {};
    const small = window.rookeryAvatar(themeBase, theme, person, avatarAssignments.slots, 64);
    const large = window.rookeryAvatar(themeBase, theme, person, avatarAssignments.slots, 128);
    const image = tile.querySelector(".a");
    if (image.getAttribute("src") !== small) {
      image.srcset = small + " 1x, " + large + " 2x";
      image.src = small;
    }
  }
  const logo = $("#logo");
  const path = window.rookeryAvatar(themeBase, theme, {system: true}, null, 64);
  if (logo.getAttribute("src") !== path) logo.src = path;
}

function nameOf(person) { return person.name || person.id || "Unknown"; }
function providerOf(person) { return providers[person.provider] || "Unknown"; }
function description(person) { return [nameOf(person), providerOf(person), person.host].filter(Boolean).join(" · "); }

function relative(seconds) {
  if (seconds < 60) return "now";
  if (seconds < 3600) return Math.floor(seconds / 60) + "m";
  if (seconds < 86400) return Math.floor(seconds / 3600) + "h";
  return Math.floor(seconds / 86400) + "d";
}

function timeLabel(seconds, format) {
  const date = new Date(seconds * 1000);
  const label = el("time", "", format ? format.format(date) : relative(Date.now() / 1000 - seconds));
  label.dateTime = date.toISOString();
  label.title = fullDate.format(date);
  if (!format) label.dataset.relative = seconds;
  return label;
}

function announce(selector, message = "", error = false) {
  const target = $(selector);
  target.textContent = message;
  target.dataset.error = error;
}

const deliveryIcons = {
  replied: "M1 8l3 3 6-7m-3 7 1 1 7-8", submitted: "M2 8l4 4 8-9",
  pending: "M8 2a6 6 0 1 0 .01 0M8 4v4l3 2", expired: "M8 2a6 6 0 1 0 .01 0M6 6l4 4m0-4-4 4"
};

function delivery(status, expires) {
  const label = el("span", "state");
  label.dataset.status = status;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", deliveryIcons[status] || "M8 2a6 6 0 1 0 .01 0M8 7v4m0-6v1");
  svg.append(path);
  label.append(svg, status.slice(0, 1).toUpperCase() + status.slice(1));
  if (status === "pending" && Number.isFinite(expires)) {
    const remaining = el("span");
    remaining.dataset.expires = expires;
    remaining.title = fullDate.format(new Date(expires * 1000));
    label.append(remaining);
  }
  return label;
}

function updateTimes() {
  const now = Date.now() / 1000;
  for (const t of workspace.querySelectorAll("[data-relative]")) t.textContent = relative(now - t.dataset.relative);
  for (const t of workspace.querySelectorAll("[data-expires]")) {
    const minutes = Math.ceil((t.dataset.expires - now) / 60);
    t.textContent = minutes > 0 ? " · expires in " + minutes + " min" : " · expiry reached";
  }
}

async function getJSON(path, request) {
  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(15000)]);
  const response = await fetch(path, {signal, cache: "no-store"});
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function chip(key, value, text) {
  const b = el("button", "chip");
  b.type = "button";
  b.dataset.filter = key;
  b.dataset.value = value;
  if (key === "provider") {
    const image = el("img");
    image.src = themeBase + "/badges/" + value + ".svg";
    image.alt = "";
    b.append(image);
  }
  b.append(text);
  b.setAttribute("aria-pressed", activeFilters.get(key) === value);
  return b;
}

function renderFilters() {
  const nodes = new Set(sessions.map(s => s.node));
  for (const t of threads.values()) { nodes.add(t.sender.host); nodes.add(t.recipient.host); }
  if (activeFilters.has("node")) nodes.add(activeFilters.get("node"));
  const focus = filters.contains(document.activeElement) ? document.activeElement.dataset : null;
  filters.replaceChildren(...Object.entries(providers).map(([id, name]) => chip("provider", id, name)),
    ...[...nodes].filter(Boolean).sort().map(node => chip("node", node, node)), chip("open_asks", "1", "Open asks"));
  if (focus) [...filters.children].find(b => b.dataset.filter === focus.filter && b.dataset.value === focus.value)?.focus({preventScroll: true});
}

function renderRail() {
  const rail = $("#rail");
  const visible = sessions.filter(session => session.online).sort(byRecentChange);
  const people = visible.map(s => ({...s, id: s.node + "/" + s.provider + ":" + s.id, host: s.node}));
  onlineIds = people.map(person => person.id);
  const tiles = people.map(person => {
    const tile = portrait(person);
    const dot = el("i", "dot");
    dot.dataset.status = person.status;
    tile.append(dot);
    tile.setAttribute("role", "img");
    tile.title = description(person) + " · " + person.status + " · " + person.id.split(":").at(-1).slice(0, 8);
    tile.setAttribute("aria-label", tile.title);
    return tile;
  });
  rail.replaceChildren(...tiles);
  if (!tiles.length) rail.append(el("span", "feedback", "None online"));
  updatePortraits();
}

async function loadRail() {
  if (railRequest) return;
  const request = new AbortController();
  railRequest = request;
  try {
    const data = await getJSON("/sessions", request);
    if (request.signal.aborted) return;
    const signature = JSON.stringify(data.sessions);
    if (signature !== railSignature) {
      sessions = data.sessions;
      renderFilters();
      renderRail();
      railSignature = signature;
    }
  } catch {
    if (!request.signal.aborted) {
      $("#rail").replaceChildren(el("span", "feedback", "Unavailable"));
      railSignature = undefined;
    }
  } finally { if (railRequest === request) railRequest = null; }
}

function threadItem(thread) {
  const item = el("li");
  const button = el("button", "thread");
  button.type = "button";
  button.dataset.thread = thread.id;
  button.setAttribute("aria-pressed", selectedId === thread.id);
  const pair = el("span", "pair");
  const [first, second] = orderedPair(thread);
  pair.append(portrait(first), portrait(second));
  const content = el("span", "thread-copy");
  content.append(el("span", "t-names", nameOf(first) + " ⇄ " + nameOf(second)),
    el("span", "t-snip", thread.preview == null ? "Body expired" : nameOf(thread.sender) + ": " + thread.preview));
  const side = el("span", "t-side");
  side.append(timeLabel(thread.created));
  if (thread.unread > 0) {
    const count = el("span", "count", thread.unread);
    count.setAttribute("aria-label", thread.unread + " unread");
    side.append(count);
    button.classList.add("unread");
  } else side.append(delivery(thread.status));
  button.append(pair, content, side);
  button.addEventListener("click", () => selectThread(thread.id, true));
  item.append(button);
  return item;
}

async function loadThreads(append = false) {
  listRequest?.abort();
  const request = new AbortController();
  listRequest = request;
  const query = new URLSearchParams(activeFilters);
  if (append) query.set("before", nextBefore);
  loadOlder.disabled = true;
  announce("#list-feedback", append ? "" : "Loading conversations…");
  try {
    const data = await getJSON("/api/conversations" + (query.size ? "?" + query : ""), request);
    if (request.signal.aborted) return;
    if (!append) { threads.clear(); list.replaceChildren(); }
    for (const thread of data.threads) {
      if (threads.has(thread.id)) continue;
      threads.set(thread.id, thread);
      list.append(threadItem(thread));
    }
    haveThreads = true;
    nextBefore = data.next_before;
    loadOlder.hidden = nextBefore == null;
    announce("#list-feedback", threads.size ? "" : activeFilters.size ? "No conversations match these filters." : "No conversations yet.");
    renderFilters();
    if (!append) {
      const next = threads.has(selectedId) ? selectedId : data.threads[0]?.id;
      if (next !== selectedId) workspace.classList.remove("thread-open");
      selectThread(next);
    }
    updatePortraits();
  } catch {
    if (!request.signal.aborted) announce("#list-feedback", "Could not load conversations. Use Refresh to try again.", true);
  } finally {
    if (listRequest === request) { listRequest = null; loadOlder.disabled = false; }
  }
}

function renderMessages(messages, firstParticipantId) {
  const byId = new Map(messages.map(m => [m.id, m]));
  const items = new Map();
  const fragment = document.createDocumentFragment();
  let previousDay;
  for (const m of messages) {
    const day = dayFormat.format(new Date(m.created * 1000));
    if (day !== previousDay) { fragment.append(el("li", "day", day)); previousDay = day; }
    const row = el("li", "msg");
    row.classList.toggle("me", m.sender.id === firstParticipantId);
    row.tabIndex = -1;
    const bubble = el("div", "bubble");
    const who = el("div", "who");
    who.append(el("b", "", nameOf(m.sender)), el("span", "", [providerOf(m.sender), m.sender.host].filter(Boolean).join(" · ")),
      el("span", "kind", m.kind));
    bubble.append(who);
    const parent = byId.get(m.in_reply_to);
    if (parent) {
      const quote = el("button", "quote", nameOf(parent.sender) + ": " + (parent.body ?? "Body expired"));
      quote.type = "button";
      quote.addEventListener("click", () => {
        items.get(parent.id).scrollIntoView({block: "nearest"});
        items.get(parent.id).focus({preventScroll: true});
      });
      bubble.append(quote);
    }
    bubble.append(el("p", m.body == null ? "body expired" : "body", m.body ?? "Body expired"));
    const foot = el("div", "foot");
    foot.append(timeLabel(m.created, clock), delivery(m.status, m.expires));
    bubble.append(foot);
    row.append(portrait(m.sender), bubble);
    items.set(m.id, row);
    fragment.append(row);
  }
  transcript.replaceChildren(fragment);
  updatePortraits();
  updateTimes();
}

async function selectThread(id, open = false) {
  transcriptRequest?.abort();
  const previous = selectedId;
  selectedId = id;
  for (const b of list.querySelectorAll("[data-thread]")) b.setAttribute("aria-pressed", b.dataset.thread === id);
  if (open) workspace.classList.add("thread-open");
  const t = threads.get(id);
  const title = $("#transcript-title");
  const meta = $("#participants");
  const pair = $("#chat-pair");
  pair.replaceChildren();
  if (!t) {
    title.textContent = "Transcript";
    meta.hidden = true;
    transcript.replaceChildren();
    announce("#transcript-feedback", "Select a conversation to read its messages.");
    return;
  }
  const [first, second] = orderedPair(t);
  pair.append(portrait(first), portrait(second));
  title.textContent = nameOf(first) + " ⇄ " + nameOf(second);
  meta.textContent = providerOf(first) + " · " + first.host + " ⇄ " + providerOf(second) + " · " + second.host +
    " · " + t.count + (t.count === 1 ? " message" : " messages");
  meta.hidden = false;
  if (open && getComputedStyle(back).display !== "none") title.focus({preventScroll: true});
  if (previous !== id) { transcript.replaceChildren(); $("#transcript-scroll").scrollTop = 0; }
  updatePortraits();
  announce("#transcript-feedback", transcript.childElementCount ? "" : "Loading messages…");
  const request = new AbortController();
  transcriptRequest = request;
  try {
    const data = await getJSON("/api/conversations/" + encodeURIComponent(id), request);
    if (request.signal.aborted) return;
    renderMessages(data.messages, first.id);
    announce("#transcript-feedback", data.messages.length ? "" : "There are no messages in this conversation.");
  } catch {
    if (!request.signal.aborted) announce("#transcript-feedback", "Could not load this transcript. Use Refresh to try again.", true);
  }
}

function renderSettings() {
  document.documentElement.dataset.theme = mode === "system" ? (dark.matches ? "dark" : "light") : mode;
  for (const b of popover.querySelectorAll("[data-k], [data-m]")) {
    const selected = b.dataset.k ? b.dataset.k === theme : b.dataset.m === mode;
    b.setAttribute("aria-checked", selected);
    b.tabIndex = selected ? 0 : -1;
  }
  updatePortraits();
}

for (const [key, spec] of Object.entries(themes)) {
  const choice = el("button", "opt");
  choice.type = "button";
  choice.dataset.k = key;
  choice.setAttribute("role", "radio");
  const icon = el("img", spec.shape === "square" ? "sq" : "");
  icon.src = themeBase + "/" + key + "/64/" + spec.variants[0] + "." + spec.ext;
  icon.alt = "";
  choice.append(icon, spec.label);
  $("#themes").append(choice);
}

function toggleSettings(open) {
  popover.hidden = !open;
  gear.setAttribute("aria-expanded", open);
  if (open) popover.querySelector('[aria-checked="true"]')?.focus();
}

gear.addEventListener("click", () => toggleSettings(popover.hidden));
popover.addEventListener("click", event => {
  const b = event.target.closest("button");
  if (b?.dataset.k) { theme = b.dataset.k; saveSetting("rookery.avatarTheme", theme); }
  else if (b?.dataset.m) { mode = b.dataset.m; saveSetting("rookery.mode", mode); }
  renderSettings();
});
popover.addEventListener("keydown", event => {
  const radio = event.target.closest('[role="radio"]');
  if (!radio || !["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const group = [...radio.parentElement.querySelectorAll('[role="radio"]')];
  let index = group.indexOf(radio) + (["ArrowDown", "ArrowRight"].includes(event.key) ? 1 : -1);
  if (event.key === "Home") index = 0;
  if (event.key === "End") index = group.length - 1;
  const next = group[(index + group.length) % group.length];
  next.click();
  next.focus();
});
document.addEventListener("click", event => {
  if (!popover.hidden && !popover.contains(event.target) && !gear.contains(event.target)) toggleSettings(false);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !popover.hidden) { toggleSettings(false); gear.focus(); }
  if (event.key === "/" && !workspace.hidden && !event.ctrlKey && !event.altKey && !event.metaKey &&
      !event.target.closest('input,textarea,select,[contenteditable="true"]')) {
    event.preventDefault(); search.focus();
  }
});
dark.addEventListener("change", renderSettings);

filters.addEventListener("click", event => {
  const b = event.target.closest("[data-filter]");
  if (!b) return;
  const {filter, value} = b.dataset;
  if (activeFilters.get(filter) === value) activeFilters.delete(filter);
  else activeFilters.set(filter, value);
  clearTimeout(filterTimer);
  renderFilters();
  loadThreads();
});
search.addEventListener("input", () => {
  const q = search.value.trim();
  if (q) activeFilters.set("q", q); else activeFilters.delete("q");
  clearTimeout(filterTimer);
  listRequest?.abort();
  loadOlder.disabled = true;
  filterTimer = setTimeout(() => loadThreads(), 150);
});
$("#refresh").addEventListener("click", () => {
  if (workspace.hidden) refreshSessions();
  else { loadThreads(); loadRail(); }
});
loadOlder.addEventListener("click", () => loadThreads(true));
back.addEventListener("click", () => {
  workspace.classList.remove("thread-open");
  list.querySelector('[aria-pressed="true"]')?.focus();
});

function showPage() {
  const isSessions = location.hash === "#sessions";
  workspace.hidden = isSessions;
  search.closest(".search")?.toggleAttribute("hidden", isSessions);
  $("#dashboard-title").textContent = isSessions ? "Sessions" : "Conversations";
  document.title = $("#dashboard-title").textContent + " · Rookery";
  $(isSessions ? "#conversations-link" : "#sessions-link").removeAttribute("aria-current");
  $(isSessions ? "#sessions-link" : "#conversations-link").setAttribute("aria-current", "page");
  showSessions(isSessions);
  window.clearInterval(railTimer);
  if (isSessions) { railRequest?.abort(); railRequest = null; }
  else {
    loadRail();
    railTimer = window.setInterval(() => { loadRail(); updateTimes(); }, 15000);
    if (!haveThreads && !listRequest) loadThreads();
  }
}

window.addEventListener("hashchange", showPage);
renderFilters();
renderSettings();
showPage();
