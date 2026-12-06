import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const FRONTEND = fileURLToPath(new URL('..', import.meta.url));
export const SRC = path.join(FRONTEND, 'src');
export const REPOSITORY = path.join(FRONTEND, '..');

export function walk(dir, filter = () => true) {
  const result = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (!['node_modules', 'dist', '.git'].includes(entry.name)) result.push(...walk(full, filter));
    } else if (filter(full)) result.push(full);
  }
  return result;
}

export const sourceFiles = () => walk(SRC, file => /\.(js|jsx)$/.test(file));

const IMPORT = /(?:from|import)\s*\(?\s*(['"])(\.{1,2}\/[^'"]+)\1/g;
export function relativeImports(file) {
  const code = fs.readFileSync(file, 'utf8');
  return [...code.matchAll(IMPORT)].map(match => match[2]);
}

export function resolveImport(file, specifier) {
  const target = path.resolve(path.dirname(file), specifier);
  for (const candidate of [target, `${target}.js`, `${target}.jsx`, `${target}/index.js`, `${target}/index.jsx`]) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
  }
  return null;
}

export const relativeToSrc = file => path.relative(SRC, file).split(path.sep).join('/');
