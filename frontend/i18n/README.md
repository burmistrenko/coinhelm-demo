# Interface languages

CoinHelm ships with two interface languages: **English** (default) and
**Ukrainian**. The selection is stored in browser local storage under
`coinhelm.interface-language`; unsupported values fall back to English. The
language affects only presentation — text, MUI locale, chart/date/number
formatting and the optional liquidation voice alert. It never changes an
account, a strategy, a saved form value or a request payload.

## How it works

* Source text in the code is English.
* `src/i18n/sources.json` holds the English source of every catalogued message,
  keyed by a stable opaque ID. `src/i18n/locales/en.json` and `uk.json` hold the
  display wording for each key.
* `display-plugin.mjs` (a Babel plugin used by Vite) wraps JSX text, rendered
  string children and display props (`label`, `title`, `helperText`, …) at build
  time. Values, keys, comparisons and request payloads are never touched.
* `src/i18n/text.js` resolves complete messages, `{{slotN}}` templates and known
  fragments of composed messages, including messages returned by the server.
  Unknown native exchange messages are shown verbatim.
* Use `data-i18n-verbatim` on elements whose text must never be translated.

## Adding a message

Add the English text to `sources.json` and `locales/en.json`, and the Ukrainian
translation to `locales/uk.json`, all under the same key. Template values use
`{{slot0}}`, `{{slot1}}`, …

## Checks

```sh
npm run i18n:check   # catalog parity, slots, numbers, native codes
```

Keep these meanings explicit in translations: leverage, order book, maker/taker
fee rate, distance to liquidation, margin top-up/return, average entry price and
fill price. Estimates and exchange-confirmed facts must stay distinguishable.
