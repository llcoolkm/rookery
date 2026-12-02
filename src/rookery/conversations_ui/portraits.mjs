import "./themes/themes.js";

export const themeBase = "/themes";
export const providers = {claude: "Claude", codex: "Codex", agy: "AGY"};
const avatarAssignments = {slots: new Map(), online: new Set()};
let nestSlots = new Map();
const variantListeners = new WeakMap();
let onlineIds;
let theme = "corvids-vibrant";

export function hasPortraitRoster() { return onlineIds !== undefined; }

function sessionKey(session) { return session.node + "/" + session.provider + ":" + session.id; }

export function sessionPerson(session) {
  return {...session, id: sessionKey(session), host: session.node};
}

export function setPortraitTheme(selected) {
  theme = selected;
  updateNestImages();
  updatePortraits();
}

// Rank the complete roster, before display sorting or filtering. Legacy
// nodes with no recorded first heartbeat follow dated nodes in name order.
export function assignNestSlots(nodes) {
  const count = window.ROOKERY_THEMES["corvids-photo"].nests.length;
  const first = n => Number.isFinite(n.first_heartbeat) ? n.first_heartbeat : Infinity;
  const ordered = [...nodes].sort((a, b) => first(a) - first(b) ||
    (a.node < b.node ? -1 : a.node > b.node ? 1 : 0));
  return new Map(ordered.map((n, i) => [n.node, i % count]));
}

function updateNestImage(img) {
  const slot = nestSlots.get(img.dataset.nest);
  if (slot === undefined) {
    img.hidden = true;
    return;
  }
  const set = window.ROOKERY_THEMES[theme].nests ? theme : "corvids-photo";
  const variant = window.ROOKERY_THEMES[set].nests[slot];
  const base = themeBase + "/" + set + "/";
  const file = "/nest-" + variant + ".webp";
  const size = img.getAttribute("width");
  const url = base + size + file;
  if (img.getAttribute("src") !== url) {
    if (size === "64") img.srcset = url + " 1x, " + base + "128" + file + " 2x";
    img.src = url;
  }
  img.hidden = false;
}

function updateNestImages() {
  for (const img of document.querySelectorAll("img[data-nest]")) updateNestImage(img);
}

export function setNestRoster(nodes) {
  nestSlots = assignNestSlots(nodes);
  updateNestImages();
}

export function nestPortrait(name, size = 64) {
  const icon = document.createElement("span");
  icon.className = "nest-icon";
  icon.setAttribute("aria-hidden", "true");
  const img = document.createElement("img");
  img.alt = "";
  img.dataset.nest = name;
  img.width = img.height = size;
  icon.append(img);
  updateNestImage(img);
  return icon;
}

function profileTarget(person) {
  const hasProfile = person.id && !person.system && person.id !== "hub";
  const target = document.createElement(hasProfile ? "a" : "span");
  if (hasProfile) {
    target.href = "#/session/" + encodeURIComponent(person.id);
    target.setAttribute("aria-label", "View profile for " + description(person));
  }
  return target;
}

// A paired portrait and name share one keyboard target, even on rows with a
// separate conversation action.
export function namedPortrait(person, detail = "") {
  const link = profileTarget(person);
  link.className = "profile-link";
  link.title = description(person);
  const caption = document.createElement("span");
  caption.className = "profile-caption";
  const name = document.createElement("span");
  name.className = "profile-name";
  name.textContent = nameOf(person);
  caption.append(name);
  if (detail) {
    const secondary = document.createElement("small");
    secondary.textContent = detail;
    caption.append(secondary);
  }
  link.append(portrait(person, false), caption);
  return link;
}

export function portrait(person, link = true, onVariant) {
  const tile = link ? profileTarget(person) : document.createElement("span");
  tile.className = "av";
  if (onVariant) variantListeners.set(tile, onVariant);
  tile.dataset.id = person.id || "";
  if (person.system || person.id === "hub") tile.dataset.system = "true";
  const picture = document.createElement("img");
  picture.className = "a";
  picture.alt = "";
  tile.append(picture);
  if (!tile.dataset.system) {
    const badge = document.createElement("img");
    badge.className = "b";
    badge.alt = "";
    badge.src = themeBase + "/badges/" + (Object.hasOwn(providers, person.provider) ? person.provider : "unknown") + ".svg";
    tile.append(badge);
  }
  tile.title = description(person);
  return tile;
}

export function updatePortraits(roster) {
  if (roster) onlineIds = roster.filter(session => session.online).map(sessionKey);
  const tiles = [...document.querySelectorAll(".av")];
  const ids = tiles.filter(tile => !tile.dataset.system && tile.dataset.id).map(tile => tile.dataset.id);
  window.rookeryAssign(onlineIds, ids, window.ROOKERY_THEMES[theme].variants.length, avatarAssignments);
  for (const tile of tiles) {
    tile.classList.toggle("sq", window.ROOKERY_THEMES[theme].shape === "square");
    const person = tile.dataset.system || avatarAssignments.slots.has(tile.dataset.id) ? tile.dataset : {};
    const small = window.rookeryAvatar(themeBase, theme, person, avatarAssignments.slots, 64);
    const large = window.rookeryAvatar(themeBase, theme, person, avatarAssignments.slots, 128);
    const image = tile.querySelector(".a");
    if (image.getAttribute("src") !== small) {
      image.srcset = small + " 1x, " + large + " 2x";
      image.src = small;
      variantListeners.get(tile)?.(theme, window.rookeryAvatarName(theme, person, avatarAssignments.slots));
    }
  }
  const logo = document.querySelector("#logo");
  const path = window.rookeryAvatar(themeBase, theme, {system: true}, null, 64);
  if (logo.getAttribute("src") !== path) logo.src = path;
}

export function nameOf(person) { return person.name || person.id || "Unknown"; }
export function providerOf(person) { return providers[person.provider] || "Unknown"; }
function description(person) { return [nameOf(person), providerOf(person), person.host].filter(Boolean).join(" · "); }
