const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const sessionKey = new RegExp("^[a-z][a-z0-9-]{0,31}/[a-z][a-z0-9_-]{0,31}:" + uuid + "$");
const conversation = new RegExp("^#/conversation/(" + uuid + ")(?:/(" + uuid + "))?$");

export function dashboardRoute(hash) {
  if (!hash || hash === "#" || hash === "#conversations") return {view:"conversations"};
  if (hash === "#sessions") return {view:"sessions"};
  if (hash === "#nests") return {view:"nests"};
  if (hash.startsWith("#nest/")) {
    const node = hash.slice(6);
    return /^[a-z][a-z0-9-]{0,31}$/.test(node) ? {view:"nest", node} : {view:"missing", message:"Nest not found."};
  }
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

export function nestLink(node) {
  const link = document.createElement("a");
  link.href = "#nest/" + encodeURIComponent(node);
  link.textContent = node;
  return link;
}
