import {sortableTable} from "./sortable.mjs";
import {callCredits} from "./calls.mjs";
import {nestLink} from "./routing.mjs";
import {namedPortrait, nameOf, portrait, providerOf, updatePortraits} from "./portraits.mjs";

const date = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
const svgNS = "http://www.w3.org/2000/svg";
let request;
let stopCall;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function time(seconds) {
  if (!Number.isFinite(seconds)) return "Unknown";
  return date.format(new Date(seconds * 1000));
}

function duration(seconds) {
  if (seconds < 60) return Math.round(seconds) + " s";
  if (seconds < 3600) return Math.round(seconds / 60) + " min";
  if (seconds < 86400) return Math.round(seconds / 3600) + " h";
  const days = Math.floor(seconds / 86400);
  return days + (days === 1 ? " day" : " days");
}

function section(title, id) {
  const card = el("section", undefined, "profile-card");
  if (id) card.id = id;
  card.append(el("h3", title));
  return card;
}

function fact(list, key, value) {
  const item = el("div");
  item.append(el("dt", key), el("dd", value));
  list.append(item);
}

function speciesCall(person) {
  const avatar = el("span", undefined, "call-avatar");
  const panel = el("div", undefined, "species-call");
  panel.hidden = true;
  const button = el("button", undefined, "call-button");
  button.type = "button";
  const icon = svg("svg", {viewBox:"0 0 24 24", fill:"none", stroke:"currentColor", "stroke-width":1.8, "aria-hidden":"true"});
  icon.append(svg("path", {d:"M4 9h4l5-4v14l-5-4H4z M16 8a6 6 0 0 1 0 8 M19 5a10 10 0 0 1 0 14"}));
  const tile = portrait(person, false, update);
  avatar.append(tile);
  const credit = el("a", "", "call-credit");
  const feedback = el("span", "", "call-status");
  feedback.setAttribute("role", "status");
  panel.append(credit, feedback);

  let species;
  let activeTheme;
  let playing;
  function showState() {
    const action = playing ? "Stop" : "Play";
    button.dataset.playing = String(Boolean(playing));
    button.setAttribute("aria-label", action + " " + species + " call");
  }
  function stop() {
    const audio = playing;
    playing = null;
    audio?.pause();
    showState();
  }
  button.addEventListener("click", () => {
    if (playing) { stop(); return; }
    if (!species) return;
    feedback.textContent = "";
    const audio = new Audio("/calls/" + species + ".ogg");
    playing = audio;
    showState();
    const failed = () => {
      if (playing !== audio) return;
      stop();
      feedback.textContent = "Call unavailable.";
    };
    audio.addEventListener("ended", () => { if (playing === audio) stop(); }, {once:true});
    audio.addEventListener("error", failed, {once:true});
    audio.play().catch(failed);
  });
  function update(theme, variant) {
    const next = ["corvids-vibrant","corvids-photo"].includes(theme) && Object.hasOwn(callCredits, variant) ? variant : null;
    if (theme === activeTheme && next === species) return;
    activeTheme = theme;
    species = next;
    stop();
    feedback.textContent = "";
    panel.hidden = !species;
    if (species) {
      button.replaceChildren(tile, icon);
      avatar.replaceChildren(button);
      const info = callCredits[species];
      credit.textContent = "Call: " + info.recordist + " · " + info.license;
      credit.href = info.url;
    } else {
      avatar.replaceChildren(tile);
    }
  }
  return {avatar, panel, stop};
}

function identity(data) {
  const s = data.session;
  const card = el("section", undefined, "profile-card profile-identity");
  const heading = el("div", undefined, "profile-heading");
  const titles = el("div");
  const title = el("h1", nameOf(s));
  title.id = "profile-title";
  title.tabIndex = -1;
  const byline = el("p", undefined, "profile-byline");
  byline.append(el("span", providerOf(s) + " · "), nestLink(s.host));
  const call = speciesCall(s);
  stopCall = call.stop;
  titles.append(byline, title, call.panel);
  const presence = el("span", s.online ? "Online · " + s.status : "Offline", "profile-presence");
  presence.dataset.status = s.online ? s.status : "offline";
  titles.append(presence);
  heading.append(call.avatar, titles);
  const key = el("code", s.id);
  const copy = el("button", "Copy key", "button");
  copy.id = "copy-key";
  copy.type = "button";
  const feedback = el("span", "", "feedback");
  feedback.setAttribute("role", "status");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(s.id);
      feedback.textContent = "Copied.";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(key);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      feedback.textContent = "Key selected. Use your browser’s copy command.";
    }
  });
  const keyLine = el("div", undefined, "profile-key");
  keyLine.append(key, copy, feedback);
  const facts = el("dl", undefined, "profile-facts");
  if (Number.isFinite(data.first_seen)) {
    fact(facts, data.first_seen_source === "first_message" ? "First message" : "First seen", time(data.first_seen));
    if (Number.isFinite(data.age_seconds)) fact(facts, data.first_seen_source === "first_message" ? "Since first message" : "Age", duration(data.age_seconds));
  }
  if (s.online) fact(facts, "Status since", time(s.status_since));
  fact(facts, "Last seen", time(s.last_seen));
  card.append(heading, keyLine, facts);
  return card;
}

function stats(data) {
  const card = section("Caws", "profile-stats");
  function countTable(id, title, firstColumn, rows) {
    const table = el("table", undefined, "profile-stats");
    table.append(el("caption", title));
    const header = table.createTHead().insertRow();
    for (const text of [firstColumn, "Sent", "Received"]) header.append(el("th", text));
    const body = table.createTBody();
    sortableTable(id, header, body)(rows.map(([label, sent, received]) => {
      const row = body.insertRow();
      const th = el("th", label);
      th.scope = "row";
      row.append(th, el("td", sent), el("td", received));
      return {row, values:[label, sent, received]};
    }));
    return table;
  }
  const kinds = [["All messages", "total"], ["Asks", "ask"], ["Replies", "reply"], ["Informs", "inform"]];
  const messages = kinds.map(([label, key]) => [label, data.sent[key], data.received[key]]);
  messages.push(["Open asks", data.open_asks.sent, data.open_asks.received]);
  const statuses = ["replied", "submitted", "expired", "failed", "uncertain", "acknowledged", "cancelled"];
  const outcomes = statuses.map(key => [key[0].toUpperCase() + key.slice(1), data.outcomes.sent[key], data.outcomes.received[key]]);
  const tables = el("div", undefined, "profile-counts");
  tables.append(countTable("message-types", "Message types", "Type", messages), countTable("delivery-outcomes", "Delivery outcomes", "Outcome", outcomes));
  card.append(tables);
  if (Number.isFinite(data.response_time.median_seconds)) {
    card.append(el("p", "Median reply time: " + duration(data.response_time.median_seconds) +
      " across " + data.response_time.samples + " replies.", "profile-note"));
  }
  return card;
}

function svg(tag, attrs, text) {
  const node = document.createElementNS(svgNS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function calendar(days) {
  const panel = el("div", undefined, "calendar");
  const table = el("table", undefined, "calendar-grid");
  table.setAttribute("aria-label", "Daily caws over the last 26 ISO weeks, UTC");
  const monthFormat = new Intl.DateTimeFormat(undefined, {month:"short", timeZone:"UTC"});
  const dayMs = 86400000;
  const first = Date.parse(days[0].day + "T00:00:00Z");
  const monday = first - ((new Date(first).getUTCDay() + 6) % 7) * dayMs;
  const peak = Math.max(1, ...days.map(day => day.sent + day.received));
  const points = new Map(days.map(day => [day.day, day]));
  const end = Date.parse(days.at(-1).day + "T00:00:00Z");
  const weeks = Math.ceil((end - monday + dayMs) / (7 * dayMs));
  const head = table.createTHead().insertRow();
  head.append(el("th", ""));
  let month;
  for (let week = 0; week < weeks; week++) {
    const label = monthFormat.format(Math.min(end, monday + (week * 7 + 6) * dayMs));
    if (month?.textContent === label) month.colSpan++;
    else {
      month = el("th", label);
      month.scope = "colgroup";
      month.colSpan = 1;
      head.append(month);
    }
  }
  const body = table.createTBody();
  for (const [weekday, name] of ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].entries()) {
    const row = body.insertRow();
    const label = el("th");
    label.scope = "row";
    label.append(el("span", name, [0,2,4].includes(weekday) ? "" : "visually-hidden"));
    row.append(label);
    for (let week = 0; week < weeks; week++) {
      const date = new Date(monday + (week * 7 + weekday) * dayMs).toISOString().slice(0,10);
      const point = points.get(date);
      const cell = el("td");
      if (point) {
        const description = date + " UTC: " + point.sent + " sent, " + point.received + " received";
        cell.title = description;
        cell.append(el("span", description, "visually-hidden"));
        cell.dataset.level = Math.ceil(4 * (point.sent + point.received) / peak);
      }
      row.append(cell);
    }
  }
  const legend = el("div", undefined, "calendar-legend");
  legend.setAttribute("aria-label", "Daily caw count increases from left to right");
  legend.append(el("span", "Less"));
  for (let level = 0; level < 5; level++) {
    const swatch = el("i");
    swatch.dataset.level = level;
    swatch.setAttribute("aria-hidden", "true");
    legend.append(swatch);
  }
  legend.append(el("span", "More"));
  panel.append(table, legend);
  return panel;
}

export function activity(days, granularity = "day", id = "profile-activity") {
  const card = section("Activity", id);
  const useCalendar = granularity === "calendar";
  card.append(el("p", useCalendar ? "Daily caws · last 26 weeks" : "per day", "activity-period"));
  if (!days.length) { card.append(el("p", "No caws recorded.")); return card; }
  if (useCalendar) {
    card.append(calendar(days));
    return card;
  }
  const legend = el("div", undefined, "activity-legend");
  legend.append(el("span", "Sent", "sent"), el("span", "Received", "received"));
  const chart = svg("svg", {viewBox:"0 0 640 114", role:"img", "aria-labelledby":id + "-title " + id + "-description"});
  chart.append(svg("title", {id:id + "-title"}, "Sent and received messages per day"),
    svg("desc", {id:id + "-description"}, "UTC days, " + days[0].day + " through " + days.at(-1).day));
  const peak = Math.max(1, ...days.map(day => day.sent + day.received));
  const width = 640 / days.length;
  for (const [i, day] of days.entries()) {
    const group = svg("g", {});
    group.append(svg("title", {}, day.day + " UTC: " + day.sent + " sent, " + day.received + " received"));
    group.append(svg("rect", {x:i*width,y:0,width,height:114,fill:"transparent"}));
    let y = 110;
    for (const kind of ["sent","received"]) {
      const height = 104 * day[kind] / peak;
      y -= height;
      group.append(svg("rect", {class:kind, x:i*width+1, y, width:Math.max(1,width-2), height}));
    }
    chart.append(group);
  }
  const bounds = el("div", undefined, "activity-bounds");
  bounds.append(el("span", days[0].day), el("span", days.at(-1).day + " UTC"));
  card.append(legend, chart, bounds);
  return card;
}

function conversationLink(pair, message) {
  return "#/conversation/" + encodeURIComponent(pair) + (message ? "/" + encodeURIComponent(message) : "");
}

function partners(rows) {
  const card = section("Frequent partners", "profile-partners");
  if (!rows.length) card.append(el("p", "No partners recorded."));
  for (const row of rows) {
    const item = el("div", undefined, "profile-partner");
    const partner = namedPortrait(row.session, providerOf(row.session) + " · " + row.session.host);
    const count = el("a", row.count + (row.count === 1 ? " caw" : " caws") + " →", "partner-conversation");
    count.href = conversationLink(row.conversation);
    count.setAttribute("aria-label", "Open conversation with " + nameOf(row.session) + ", " + row.count +
      (row.count === 1 ? " message" : " messages"));
    item.append(partner, count);
    card.append(item);
  }
  return card;
}

function recent(rows) {
  const card = section("Recent caws", "profile-recent");
  const list = el("div", undefined, "profile-recent-list");
  if (!rows.length) list.append(el("p", "No caws recorded."));
  for (const row of rows) {
    const link = el("a", undefined, "profile-recent-link");
    link.href = conversationLink(row.conversation, row.id);
    const recipient = (row.direction === "sent" ? "To " : "From ") + nameOf(row.partner);
    link.append(el("strong", recipient), el("small", [row.kind, row.status, time(row.created)].join(" · ")),
      el("span", row.body ?? "Body expired", "profile-preview"));
    list.append(link);
  }
  card.append(list);
  return card;
}

export function hideProfile() {
  stopCall?.();
  stopCall = null;
  request?.abort();
  request = null;
  document.querySelector("#profile-view").hidden = true;
}

export async function showProfile(key, focus = false) {
  stopCall?.();
  stopCall = null;
  request?.abort();
  const current = new AbortController();
  request = current;
  const view = document.querySelector("#profile-view");
  const content = document.querySelector("#profile-content");
  const feedback = document.querySelector("#profile-feedback");
  view.hidden = false;
  const sortFocus = document.activeElement?.classList.contains("table-sort") ? document.activeElement.id : null;
  content.replaceChildren();
  feedback.textContent = "Loading profile…";
  try {
    const signal = AbortSignal.any([current.signal, AbortSignal.timeout(15000)]);
    const response = await fetch("/api/sessions/" + encodeURIComponent(key), {signal, cache:"no-store"});
    if (current.signal.aborted) return;
    if (response.status === 404) { feedback.textContent = "Session not found."; return; }
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (current.signal.aborted) return;
    content.replaceChildren(identity(data), activity(data.activity, data.activity_granularity), stats(data), recent(data.recent), partners(data.partners));
    feedback.textContent = "";
    updatePortraits();
    if (focus) document.querySelector("#profile-title").focus({preventScroll:true});
    else if (sortFocus && document.activeElement === document.body) document.getElementById(sortFocus)?.focus({preventScroll:true});
  } catch {
    if (!current.signal.aborted) feedback.textContent = "Could not load this profile. Use Refresh to try again.";
  }
}
