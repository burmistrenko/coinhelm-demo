export const DEFAULT_THEME = 'crypto-man';
export const ACCOUNT_THEMES = [
  { value: 'crypto-man', label: 'Crypto Man (default)' },
  { value: 'crypto-girl', label: 'Crypto Girl' },
  { value: 'tokyo-night', label: 'Tokyo at night' },
  { value: 'quiet-luxury', label: 'Black & Gold' },
];

export function userTheme(preferences) {
  return ACCOUNT_THEMES.some((item) => item.value === preferences?.theme) ? preferences.theme : DEFAULT_THEME;
}
