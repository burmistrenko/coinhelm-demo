import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import en from './locales/en.json' with { type: 'json' };
import uk from './locales/uk.json' with { type: 'json' };

export const LANGUAGE_STORAGE_KEY = 'coinhelm.interface-language';
export const SUPPORTED_LANGUAGES = ['en', 'uk'];
export function savedLanguage(storage) {
  try {
    const value = storage?.getItem(LANGUAGE_STORAGE_KEY);
    return SUPPORTED_LANGUAGES.includes(value) ? value : 'en';
  } catch { return 'en'; }
}
let storage;
try { storage = globalThis.window?.localStorage; } catch { /* Private browser mode. */ }
await i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, uk: { translation: uk } },
  lng: savedLanguage(storage),
  fallbackLng: 'en',
  supportedLngs: SUPPORTED_LANGUAGES,
  interpolation: { escapeValue: false },
  keySeparator: false,
  returnNull: false,
  react: { useSuspense: false },
});
function syncLanguage(language) {
  const supported = SUPPORTED_LANGUAGES.includes(language) ? language : 'en';
  if (globalThis.document) document.documentElement.lang = supported;
  try { storage?.setItem(LANGUAGE_STORAGE_KEY, supported); } catch { /* Still switch for this session. */ }
}
i18n.on('languageChanged', syncLanguage);
syncLanguage(i18n.language);
globalThis.window?.addEventListener?.('storage', event => {
  if (event.key === LANGUAGE_STORAGE_KEY) {
    const language = SUPPORTED_LANGUAGES.includes(event.newValue) ? event.newValue : 'en';
    if (language !== i18n.language) void i18n.changeLanguage(language);
  }
});
export const currentLocale = () => (i18n.language === 'uk' ? 'uk-UA' : 'en-US');
export default i18n;
