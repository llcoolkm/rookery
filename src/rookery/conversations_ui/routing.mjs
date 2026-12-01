import {byRecentChange} from "./ordering.mjs";

const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const sessionKey = new RegExp("^[a-z][a-z0-9-]{0,31}/[a-z][a-z0-9_-]{0,31}:" + uuid + "$");
const conversation = new RegExp("^#/conversation/(" + uuid + ")(?:/(" + uuid + "))?$");

export function dashboardRoute(hash) {
  if (!hash || hash === "#" || hash === "#conversations") return {view:"conversations"};
  if (hash === "#sessions") return {view:"sessions"};
  if (hash === "#rook" || hash === "#profile") return {view:"rook"};
  const profilePrefix = ["#/session/", "#profile/", "#/profile/"].find(prefix => hash.startsWith(prefix));
  if (profilePrefix) {
    try {
      const key = decodeURIComponent(hash.slice(profilePrefix.length));
      if (sessionKey.test(key)) return {view:"profile", key};
    } catch { /* Invalid percent encoding. */ }
    return {view:"missing", message:"Session not found."};
  }
  const pair = conversation.exec(hash);
  if (pair) return {view:"conversations", pair:pair.slice(1)};
  return {view:"missing", message:hash.startsWith("#/conversation/") ? "Conversation not found." : "Page not found."};
}

// Accessing localStorage itself or writing to it can fail independently.
export function lastViewedProfile(storage) {
  const name = "rookery.lastProfile";
  let memory = null;
  let memoryOnly = false;
  return {
    get() {
      if (!memoryOnly) {
        try { memory = storage().getItem(name); } catch { /* Use the last local value. */ }
      }
      return memory;
    },
    set(key) {
      memory = key;
      try {
        if (key === null) storage().removeItem(name);
        else storage().setItem(name, key);
        memoryOnly = false;
      } catch {
        memoryOnly = true;
      }
    },
  };
}

// A missing directory row can still have a profile in message history. Only a
// definitive 404 should replace a remembered choice with an online session.
export async function openRook(savedKey, roster, visit) {
  if (savedKey && sessionKey.test(savedKey)) {
    const status = await visit(savedKey);
    if (status !== "missing") return {status, key:savedKey};
  }
  const online = (await roster()).filter(s => s.online).sort(byRecentChange);
  for (const session of online) {
    const key = session.node + "/" + session.provider + ":" + session.id;
    if (key === savedKey || !sessionKey.test(key)) continue;
    const status = await visit(key);
    if (status !== "missing") return {status, key};
  }
  return {status:"empty"};
}
