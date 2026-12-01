const names = new Intl.Collator(undefined, {numeric: true});

export function byRecentChange(left, right) {
  const leftTime = Number.isFinite(left.status_since) ? left.status_since : -Infinity;
  const rightTime = Number.isFinite(right.status_since) ? right.status_since : -Infinity;
  if (leftTime !== rightTime) return rightTime - leftTime;
  return names.compare(left.name || left.id, right.name || right.id) ||
    names.compare(left.id, right.id);
}

// Full keys keep both sides of the chat in place when a name or sender changes.
export function orderedPair({sender, recipient}) {
  return sender.id <= recipient.id ? [sender, recipient] : [recipient, sender];
}

// Keep counts over the complete snapshot, including suppressed offline rows.
// A selected nest that disappears on refresh stays available to deselect.
export function nestView(sessions, selected, showOffline) {
  const totals = new Map([...selected].map(node => [node, {online:0, total:0}]));
  const visible = [];
  for (const session of sessions) {
    if (!totals.has(session.node)) totals.set(session.node, {online:0, total:0});
    const count = totals.get(session.node);
    count.total++;
    if (session.online) count.online++;
    if ((showOffline || session.online) && (!selected.size || selected.has(session.node))) visible.push(session);
  }
  return {totals, visible:visible.sort(byRecentChange)};
}
