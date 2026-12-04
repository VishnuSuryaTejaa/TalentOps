import React, { useEffect, useRef } from 'react';
import Editor from '@monaco-editor/react';
import { languageOf } from './monaco';

/** One model per file (its own undo history); the parent owns the text. Changes are passed on with
    Monaco's change event (offsets and the model's version), which the event log records. `onReady`
    hands the parent the editor (null when it goes away), for the assistant's suggested changes. */
export default function CodeEditor({ path, defaultValue, onChange, readOnly = false, onRun, onSave, onPaste, onReady }) {
  // Shortcuts and listeners are registered once, at mount: keep them pointing at the latest callbacks.
  const handlers = useRef({ onRun, onSave, onPaste, onReady });
  useEffect(() => { handlers.current = { onRun, onSave, onPaste, onReady }; }, [onRun, onSave, onPaste, onReady]);
  useEffect(() => () => handlers.current.onReady?.(null), []);
  return (
    <Editor
      path={path}
      defaultValue={defaultValue}
      defaultLanguage={languageOf(path)}
      theme="vs-dark"
      onChange={(v, ev) => onChange?.(v ?? '', ev)}
      onMount={(editor, m) => {
        editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.Enter, () => handlers.current.onRun?.());
        editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.KeyS, () => handlers.current.onSave?.());
        editor.onDidPaste(e => {
          const model = editor.getModel();
          // Lines of pasted text: a paste ending with a line break ends at column 1 of the next line.
          const r = e.range;
          const lines = Math.max(1, r.endLineNumber - r.startLineNumber + (r.endColumn > 1 ? 1 : 0));
          if (model) handlers.current.onPaste?.({ chars: model.getValueLengthInRange(r), lines });
        });
        handlers.current.onReady?.(editor);
      }}
      loading={<span className="font-mono text-[11px] uppercase tracking-[0.14em] text-cream/40">Opening the editor…</span>}
      options={{
        readOnly, minimap: { enabled: false }, fontSize: 13, lineHeight: 20, tabSize: 4, insertSpaces: true,
        scrollBeyondLastLine: false, automaticLayout: true, renderWhitespace: 'selection', padding: { top: 12 },
        fontFamily: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace", smoothScrolling: true,
      }}
    />
  );
}
