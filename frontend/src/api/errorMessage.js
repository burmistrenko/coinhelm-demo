const compactLocation = (location) => {
  if (!Array.isArray(location)) return '';
  return location
    .filter((part) => !['body', 'query', 'path'].includes(String(part)))
    .map(String)
    .join('.');
};

const knownValidationMessage = (detail, location) => {
  if (location === 'config.symbols' && detail.type === 'too_long') {
    const maximum = detail.ctx?.max_length;
    return maximum == null
      ? 'Too many coins selected for Grid'
      : `You can select no more than ${maximum} coins for Grid`;
  }
  if (location !== 'config.gridCount') return '';

  if (detail.type === 'greater_than_equal') {
    const minimum = detail.ctx?.ge;
    return minimum == null
      ? 'The number of cells is too small'
      : `The number of cells must be at least ${minimum}`;
  }
  if (detail.type === 'less_than_equal') {
    const maximum = detail.ctx?.le;
    return maximum == null
      ? 'The number of cells is too large'
      : `The number of cells must be no more than ${maximum}`;
  }
  return '';
};

const detailItemMessage = (detail) => {
  if (typeof detail === 'string') return detail.trim();
  if (detail == null || typeof detail !== 'object') return '';

  const message = typeof detail.msg === 'string'
    ? detail.msg.trim()
    : typeof detail.message === 'string'
      ? detail.message.trim()
      : '';
  if (!message) return '';

  const location = compactLocation(detail.loc);
  const knownMessage = knownValidationMessage(detail, location);
  if (knownMessage) return knownMessage;
  return location ? `${location}: ${message}` : message;
};

export function apiErrorMessage(detail, fallback = 'Request failed') {
  const messages = (Array.isArray(detail) ? detail : [detail])
    .map(detailItemMessage)
    .filter(Boolean);
  return messages.length ? messages.join('. ') : fallback;
}
