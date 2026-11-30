// Rookery avatar themes (shape "square" = full-bleed rounded tile, otherwise round): 8 variants (chosen by hash of session id) + hub + unknown.
window.ROOKERY_THEMES = {
  "corvids-vibrant": {label: "Corvids (plates)", ext: "webp", shape: "square", variants: ["rook","raven","crow","jackdaw","magpie","jay","chough","nutcracker"]},
  "corvids-photo": {label: "Corvids (photo)", ext: "webp", shape: "square", variants: ["rook","raven","crow","jackdaw","magpie","jay","chough","nutcracker"]},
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
window.rookeryAvatar = function (base, theme, who, assigned, size = 128) {
  const t = window.ROOKERY_THEMES[theme];
  const slot = assigned?.has(who.id) ? assigned.get(who.id) : window.rookeryVariant(who.id || "", t.variants.length);
  const name = who.system ? "hub" : !who.id ? "unknown" : t.variants[slot];
  return `${base}/${theme}/${size}/${name}.${t.ext}`;
};
// Collision-free assignment for the sessions currently in view: each id prefers its
// hash slot and probes to the next free one, in sorted id order (deterministic).
// Unique for up to n sessions; beyond n, slots repeat by plain hash.
window.rookeryAssign = function (ids, n) {
  const map = new Map(), used = new Set();
  for (const id of [...new Set(ids)].sort()) {
    let v = window.rookeryVariant(id, n);
    if (used.size < n) { while (used.has(v)) v = (v + 1) % n; used.add(v); }
    map.set(id, v);
  }
  return map;
};
