import "./themes/themes.js";

export const themeBase = "/themes";
export const providers = {claude: "Claude", codex: "Codex", agy: "AGY"};
const avatarAssignments = {slots: new Map(), online: new Set()};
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

export function portrait(person, link = true) {
  const hasProfile = link && person.id && !person.system && person.id !== "hub";
  const tile = document.createElement(hasProfile ? "a" : "span");
  if (hasProfile) {
    tile.href = "#/session/" + encodeURIComponent(person.id);
    tile.setAttribute("aria-label", "View profile for " + description(person));
  }
  tile.className = "av";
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
    }
  }
  const logo = document.querySelector("#logo");
  const path = window.rookeryAvatar(themeBase, theme, {system: true}, null, 64);
  if (logo.getAttribute("src") !== path) logo.src = path;
}

export function nameOf(person) { return person.name || person.id || "Unknown"; }
export function providerOf(person) { return providers[person.provider] || "Unknown"; }
function description(person) { return [nameOf(person), providerOf(person), person.host].filter(Boolean).join(" · "); }
