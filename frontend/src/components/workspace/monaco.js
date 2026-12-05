import { loader } from '@monaco-editor/react';
import * as monaco from 'monaco-editor';
import EditorWorker from 'monaco-editor/editor/editor.worker?worker';

// Monaco ships with the app (no CDN during an interview). Languages load on demand; the task's files
// (Python, JavaScript, Markdown, TOML, JSON) only need the basic editor worker.
self.MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

// The candidate gets colouring, not a language service: JavaScript/TypeScript, JSON, CSS and HTML would
// each want a worker of their own (TypeScript's is several MB, and its hints would differ from what the
// tests run). Their tokenizers work without one, so everything but `tokens` is switched off.
const FEATURES = ['completionItems', 'hovers', 'documentSymbols', 'definitions', 'references', 'documentHighlights',
  'rename', 'diagnostics', 'documentRangeFormattingEdits', 'documentFormattingEdits', 'signatureHelp',
  'onTypeFormattingEdits', 'codeActions', 'inlayHints', 'links', 'colors', 'foldingRanges', 'selectionRanges'];
for (const defaults of [monaco.typescript?.javascriptDefaults, monaco.typescript?.typescriptDefaults,
  monaco.json?.jsonDefaults, monaco.css?.cssDefaults, monaco.html?.htmlDefaults]) {
  if (!defaults?.setModeConfiguration) continue;
  const keys = new Set([...FEATURES, ...Object.keys(defaults.modeConfiguration || {})]);
  defaults.setModeConfiguration(Object.fromEntries([...keys].map(k => [k, k === 'tokens'])));
}

const LANGUAGE = {
  py: 'python', js: 'javascript', jsx: 'javascript', mjs: 'javascript', cjs: 'javascript', ts: 'typescript', tsx: 'typescript',
  css: 'css', html: 'html', md: 'markdown', toml: 'ini', ini: 'ini', cfg: 'ini', json: 'json', yml: 'yaml', yaml: 'yaml', txt: 'plaintext',
};
export const languageOf = (path) => LANGUAGE[(path.split('.').pop() || '').toLowerCase()] || 'plaintext';

/** Replace a file's text in its editor model (after a reload), keeping the model and its undo history. */
export function setModelText(path, text) {
  const model = monaco.editor.getModels().find(m => m.uri.path === `/${path}` || m.uri.path === path);
  if (model && model.getValue() !== text) model.setValue(text);
}
