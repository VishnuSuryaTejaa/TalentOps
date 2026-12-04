import React, { useEffect, useLayoutEffect, useRef } from 'react';
import Editor, { DiffEditor } from '@monaco-editor/react';
import { languageOf } from './monaco';

/* The diff editor's React wrapper disposes the two files' models before the editor itself, which
   Monaco refuses ("TextModel got disposed before DiffEditorWidget model got reset"). This cleanup
   runs first (a parent's layout cleanup runs before its children's effects): detach, then dispose. */
export function SafeDiffEditor({ onReady, ...props }) {
  const editorRef = useRef(null);
  useLayoutEffect(() => () => {
    const editor = editorRef.current;
    if (!editor) return;
    const models = editor.getModel();
    editor.setModel(null);
    models?.original?.dispose();
    models?.modified?.dispose();
  }, []);
  return <DiffEditor {...props} onMount={(editor, monaco) => { editorRef.current = editor; onReady(editor.getModifiedEditor(), monaco); }} />;
}

/** Bring a line of the file into view and mark it (a report's link to a change in the final code). */
function useLine(line, path) {
  const ref = useRef({ editor: null, monaco: null, marks: null });
  const show = () => {
    const { editor, monaco } = ref.current;
    ref.current.marks?.clear();
    ref.current.marks = null;
    if (!editor || !monaco || !line) return;
    const n = Math.min(line, editor.getModel()?.getLineCount() || line);
    editor.revealLineInCenter(n);
    ref.current.marks = editor.createDecorationsCollection([
      { range: new monaco.Range(n, 1, n, 1), options: { isWholeLine: true, className: 'replay-focus-line' } }]);
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(show, [line, path]);
  return (editor, monaco) => { ref.current = { editor, monaco, marks: null }; show(); };
}

/** Read-only view of a file at one moment, or its changes since the start of the stage. `line`: a line
    to bring into view and mark. */
export default function ReplayEditor({ path, value, original, diff, line = null }) {
  const onReady = useLine(line, path);
  const options = { readOnly: true, domReadOnly: true, minimap: { enabled: false }, fontSize: 13, lineHeight: 20,
    scrollBeyondLastLine: false, automaticLayout: true, padding: { top: 12 },
    fontFamily: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace" };
  if (diff) {
    return <SafeDiffEditor original={original ?? ''} modified={value ?? ''} language={languageOf(path)} theme="vs-dark"
      options={{ ...options, renderSideBySide: true, originalEditable: false }} onReady={onReady} />;
  }
  return <Editor path={`replay/${path}`} value={value ?? ''} language={languageOf(path)} theme="vs-dark" options={options}
    onMount={onReady} />;
}
