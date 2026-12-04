import { loader } from '@monaco-editor/react';
import * as monaco from 'monaco-editor';
import EditorWorker from 'monaco-editor/editor/editor.worker?worker';

// Monaco ships with the app (no CDN during an interview). Languages load on demand; the task's files
// (Python, Markdown, TOML) only need the basic editor worker.
self.MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

const LANGUAGE = { py: 'python', md: 'markdown', toml: 'ini', ini: 'ini', cfg: 'ini', json: 'json', yml: 'yaml', yaml: 'yaml', txt: 'plaintext' };
export const languageOf = (path) => LANGUAGE[(path.split('.').pop() || '').toLowerCase()] || 'plaintext';

/** Replace a file's text in its editor model (after a reload), keeping the model and its undo history. */
export function setModelText(path, text) {
  const model = monaco.editor.getModels().find(m => m.uri.path === `/${path}` || m.uri.path === path);
  if (model && model.getValue() !== text) model.setValue(text);
}
