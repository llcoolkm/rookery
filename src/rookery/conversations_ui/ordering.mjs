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
