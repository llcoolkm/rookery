// Rookery avatar themes (shape "square" = full-bleed rounded tile, otherwise round): 8 variants (chosen by hash of session id) + hub + unknown.
const nestVariants = ["oak","pine","birch","elm","beech","chimney","ivy","poplar"];
window.ROOKERY_THEMES = {
  "corvids-vibrant": {label: "Corvids (plates)", nests: nestVariants, ext: "webp", shape: "square", variants: ["rook","raven","crow","jackdaw","magpie","jay","chough","nutcracker"]},
  "corvids-photo": {label: "Corvids (photo)", nests: nestVariants, ext: "webp", shape: "square", variants: ["rook","raven","crow","jackdaw","magpie","jay","chough","nutcracker"]},
  robots:  {label: "Robots",  ext: "webp", shape: "square", variants: ["r1","r2","r3","r4","r5","r6","r7","r8"]},
  fruit:   {label: "Fruit",   ext: "webp", shape: "square", variants: ["lemon","plum","pear","cherry","kiwi","pomegranate","banana","blueberry"]},
  emblems: {label: "Emblems", ext: "webp",  variants: ["e1","e2","e3","e4","e5","e6","e7","e8"]},
  "humans-tile": {label: "Humans (tiles)", ext: "webp", shape: "square", variants: ["h1","h2","h3","h4","h5","h6","h7","h8"]},
};
// FNV-1a 32-bit + murmur3 finaliser over the session id; stable across reloads and hosts.
window.rookeryVariant = function (id, n) {
  let h = 0x811c9dc5;
  for (const c of id) { h ^= c.codePointAt(0); h = Math.imul(h, 0x01000193) >>> 0; }
  h ^= h >>> 16; h = Math.imul(h, 0x85ebca6b) >>> 0; h ^= h >>> 13; h = Math.imul(h, 0xc2b2ae35) >>> 0; h ^= h >>> 16;  // murmur3 fmix32
  return (h >>> 0) % n;
};
window.rookeryAvatarName = function (theme, who, assigned) {
  const t = window.ROOKERY_THEMES[theme];
  const slot = assigned?.has(who.id) ? assigned.get(who.id) : window.rookeryVariant(who.id || "", t.variants.length);
  return who.system ? "hub" : !who.id ? "unknown" : t.variants[slot];
};
window.rookeryAvatar = function (base, theme, who, assigned, size = 128) {
  const t = window.ROOKERY_THEMES[theme];
  const name = window.rookeryAvatarName(theme, who, assigned);
  return `${base}/${theme}/${size}/${name}.${t.ext}`;
};
// Reserve online identities first. History keeps its slot across views; promoting
// a historical identity may require moving it to distinguish it on the rail.
window.rookeryAssign = function (onlineIds, visibleIds, n, state) {
  // The thread list can arrive before the first successful online snapshot.
  if (!onlineIds) return;
  const {slots} = state;
  function assign(id, used) {
    let slot = slots.get(id) ?? window.rookeryVariant(id, n);
    if (used.size < n) {
      while (used.has(slot)) slot = (slot + 1) % n;
    }
    slots.set(id, slot);
    used.add(slot);
  }

  const online = new Set(onlineIds);
  const used = new Set();
  const waiting = [];
  // Keep the incumbent first in any contested slot, then reserve every other
  // non-conflicting cached slot before probing for the remaining online peers.
  const sorted = [...online].sort();
  const priority = sorted.filter(id => state.online.has(id)).concat(sorted.filter(id => !state.online.has(id)));
  for (const id of priority) {
    if (slots.has(id) && !used.has(slots.get(id))) used.add(slots.get(id));
    else waiting.push(id);
  }
  for (const id of waiting) assign(id, used);
  state.online = online;

  const occupied = new Set(slots.values());
  for (const id of [...new Set(visibleIds)].sort()) {
    if (!slots.has(id)) assign(id, occupied);
  }
};
