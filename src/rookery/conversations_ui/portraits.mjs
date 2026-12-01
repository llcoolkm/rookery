import "./themes/themes.js";

export const themeBase = "/themes";
export const providers = {claude: "Claude", codex: "Codex", agy: "AGY"};
const avatarAssignments = {slots: new Map(), online: new Set()};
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
  updatePortraits();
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
