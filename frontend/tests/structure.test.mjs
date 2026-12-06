// Guards the feature-based layout of frontend/src.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { SRC, sourceFiles, relativeImports, resolveImport, relativeToSrc } from './helpers.mjs';

const SHARED_COMPONENTS = ['AccountNavigationTabs.jsx', 'ConfirmationDialog.jsx', 'ControlLabel.jsx',
  'FloatingNotice.jsx', 'ModuleAccountGate.jsx'];

test('src root holds only the entry files', () => {
  const files = fs.readdirSync(SRC, { withFileTypes: true }).filter(entry => entry.isFile()).map(entry => entry.name).sort();
  assert.deepEqual(files, ['App.jsx', 'main.jsx']);
});

test('top-level folders follow the agreed layout', () => {
  const folders = fs.readdirSync(SRC, { withFileTypes: true }).filter(entry => entry.isDirectory()).map(entry => entry.name).sort();
  assert.deepEqual(folders, ['api', 'app', 'components', 'features', 'i18n', 'pages']);
});

test('components/ contains only shared, feature-independent UI', () => {
  const files = fs.readdirSync(path.join(SRC, 'components')).sort();
  assert.deepEqual(files, SHARED_COMPONENTS);
});

test('pages/ holds exactly the product areas of this edition', () => {
  const pages = fs.readdirSync(path.join(SRC, 'pages')).sort();
  assert.deepEqual(pages, ['AnalysisReportsPage.jsx', 'ConnectionsPage.jsx', 'DashboardPage.jsx', 'GridPage.jsx',
    'LoginPage.jsx', 'MarketPage.jsx', 'ProfilePage.jsx']);
});

test('the app shell routes no removed product areas', () => {
  const app = fs.readFileSync(path.join(SRC, 'App.jsx'), 'utf8');
  assert.doesNotMatch(app, /calculator|\/admin/i);
});

test('every relative import resolves to an existing file', () => {
  const broken = [];
  for (const file of sourceFiles()) {
    for (const specifier of relativeImports(file)) {
      if (!resolveImport(file, specifier)) broken.push(`${relativeToSrc(file)} -> ${specifier}`);
    }
  }
  assert.deepEqual(broken, []);
});

test('nothing outside pages/ and App.jsx imports a page', () => {
  const offenders = [];
  for (const file of sourceFiles()) {
    const own = relativeToSrc(file);
    if (own.startsWith('pages/') || own === 'App.jsx') continue;
    for (const specifier of relativeImports(file)) {
      const target = resolveImport(file, specifier);
      if (target && relativeToSrc(target).startsWith('pages/')) offenders.push(`${own} -> ${specifier}`);
    }
  }
  assert.deepEqual(offenders, []);
});

test('logic modules (.js) never import JSX, so they stay testable without a browser', () => {
  const offenders = [];
  for (const file of sourceFiles().filter(name => name.endsWith('.js'))) {
    for (const specifier of relativeImports(file)) {
      const target = resolveImport(file, specifier);
      if (target?.endsWith('.jsx')) offenders.push(`${relativeToSrc(file)} -> ${specifier}`);
    }
  }
  assert.deepEqual(offenders, []);
});

test('every logic module under features/ and app/ loads in Node', async () => {
  const modules = sourceFiles().filter(file => file.endsWith('.js') && /^(features|app)\//.test(relativeToSrc(file)));
  assert.ok(modules.length > 50, 'expected the feature logic modules to be found');
  const failed = [];
  for (const file of modules) {
    try { await import(file); } catch (error) { failed.push(`${relativeToSrc(file)}: ${error.message}`); }
  }
  assert.deepEqual(failed, []);
});
