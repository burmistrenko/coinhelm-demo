// Translate presentation boundaries only. Values, keys, callbacks, request
// payloads and strategy/state comparisons retain their original identities.
export default function displayPlugin({ types: t }) {
  const displayProps = /^(label|title|description|helperText|placeholder|alt|aria-label|confirmLabel|cancelLabel|emptyText|loadingText|noOptionsText|closeText|openText|clearText|.*Label|.*Caption|.*Title|.*Description)$/;
  const verbatim = path => path.parentPath.isJSXElement()
    && path.parentPath.node.openingElement.attributes.some(attribute => attribute.name?.name === 'data-i18n-verbatim');
  return {
    visitor: {
      Program: {
        enter(path, state) {
          state.localized = false;
          state.eligible = /\/src\//.test(state.filename) && !/\/i18n\//.test(state.filename);
          state.presentation = new Set(path.node.body.filter(node => t.isImportDeclaration(node) && node.source.value.startsWith('@mui/material'))
            .flatMap(node => node.specifiers.map(specifier => specifier.local.name)));
        },
        exit(path, state) {
          if (!state.localized) return;
          path.unshiftContainer('body', t.importDeclaration([
            t.importSpecifier(t.identifier('__chText'), t.identifier('displayText')),
            t.importSpecifier(t.identifier('__chNode'), t.identifier('displayNode')),
            t.importSpecifier(t.identifier('__chLocale'), t.identifier('currentLocale')),
            t.importSpecifier(t.identifier('__chOptionLabel'), t.identifier('optionLabel')),
            t.importSpecifier(t.identifier('__chDefaultOptionLabel'), t.identifier('defaultOptionLabel')),
            t.importSpecifier(t.identifier('__chProps'), t.identifier('displayProps')),
          ], t.stringLiteral('/src/i18n/display.jsx')));
        },
      },
      JSXOpeningElement(path, state) {
        if (!state.eligible || path.node.name.name !== 'Autocomplete') return;
        if (!path.node.attributes.some(attribute => attribute.name?.name === 'getOptionLabel')) {
          state.localized = true;
          const expression = t.jsxExpressionContainer(t.identifier('__chDefaultOptionLabel'));
          expression.__localized = true;
          path.node.attributes.push(t.jsxAttribute(t.jsxIdentifier('getOptionLabel'), expression));
        }
      },
      JSXSpreadAttribute(path, state) {
        if (!state.eligible) return;
        const name = path.parentPath.node.name?.name;
        if (!name || (!/^[a-z]/.test(name) && !state.presentation.has(name))) return;
        state.localized = true;
        path.node.argument = t.callExpression(t.identifier('__chProps'), [path.node.argument]);
      },
      JSXText(path, state) {
        if (!state.eligible || verbatim(path) || !path.node.value.trim()) return;
        // Match JSX's whitespace folding, preserving intentional inline spaces.
        const lines = path.node.value.replace(/\r/g, '').split('\n');
        const last = lines.reduce((n, line, i) => line.trim() ? i : n, 0);
        let value = '';
        lines.forEach((line, i) => {
          let part = line.replace(/\t/g, ' ');
          if (i !== 0) part = part.replace(/^ +/, '');
          if (i !== lines.length - 1) part = part.replace(/ +$/, '');
          if (part) value += part + (i !== last ? ' ' : '');
        });
        if (!/\p{L}/u.test(value)) return;
        state.localized = true;
        const expression = t.jsxExpressionContainer(t.callExpression(t.identifier('__chNode'), [t.stringLiteral(value)]));
        expression.__localized = true;
        path.replaceWith(expression);
      },
      JSXExpressionContainer(path, state) {
        if (!state.eligible || verbatim(path) || path.node.__localized || t.isJSXEmptyExpression(path.node.expression)) return;
        const parent = path.parentPath;
        if (parent.isJSXAttribute()) {
          if (parent.node.name.name === 'getOptionLabel') {
            state.localized = true;
            path.node.expression = t.callExpression(t.identifier('__chOptionLabel'), [path.node.expression]);
            return;
          }
          if (!displayProps.test(parent.node.name.name)) return;
          state.localized = true;
          path.node.expression = t.callExpression(t.identifier('__chText'), [path.node.expression]);
        } else if (parent.isJSXElement() || parent.isJSXFragment()) {
          state.localized = true;
          path.node.expression = t.callExpression(t.identifier('__chNode'), [path.node.expression]);
        }
      },
      JSXAttribute(path, state) {
        if (!state.eligible || !displayProps.test(path.node.name.name) || !t.isStringLiteral(path.node.value)) return;
        state.localized = true;
        const value = t.jsxExpressionContainer(t.callExpression(t.identifier('__chText'), [path.node.value]));
        value.__localized = true;
        path.node.value = value;
      },
      StringLiteral(path, state) {
        if (!state.eligible || path.node.value !== 'en-US') return;
        // Locale changes are presentation-only; precision/options are untouched.
        state.localized = true;
        path.replaceWith(t.callExpression(t.identifier('__chLocale'), []));
      },
    },
  };
}
