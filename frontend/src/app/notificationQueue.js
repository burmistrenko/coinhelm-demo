// Compare visible content, not React element identity: polling must not reopen
// dismissed messages merely because JSX was created again.
export function noticeContent(value) {
  if (value == null || typeof value === 'boolean') return '';
  if (typeof value !== 'object') return String(value);
  if (Array.isArray(value)) return value.map(noticeContent).join('');
  return noticeContent(value.props?.children);
}

export function notificationQueue(items, { id, notice }) {
  if (!notice) return items.some(item => item.id === id) ? items.filter(item => item.id !== id) : items;
  const index = items.findIndex(item => item.id === id);
  if (index < 0) return [...items, { id, ...notice }];
  return items.map(item => item.id === id ? { id, ...notice } : item);
}

export function visibleNotifications(items) {
  const groups = new Map();
  for (const item of items) {
    const key = JSON.stringify([item.scope ?? '', item.severity || 'info', noticeContent(item.text)]);
    if (groups.has(key)) {
      const group = groups.get(key);
      group.sources.push(item);
      // A retry control is useful, but is not part of the error identity.
      if (!group.action && item.action) group.action = item.action;
    }
    else groups.set(key, { ...item, sources: [item] });
  }
  return [...groups.values()];
}
