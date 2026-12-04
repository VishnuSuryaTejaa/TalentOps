import React, { useCallback, useEffect, useRef, useState } from 'react';
import Editor from '@monaco-editor/react';
import { languageOf } from './monaco';
import { SafeDiffEditor } from './ReplayEditor';
import { changeBetween } from './live';

/* The candidate's file as it is now, read-only, in the observer's live view (build item 16). New text
   arrives every couple of seconds. Only the stretch that changed is replaced, so the observer's own
   scrolling stays where it was, and the changed lines are marked for a few seconds. While the view
   follows the candidate, each change is brought into sight. Each file (and the diff view) gets an
   editor of its own, which opens where the candidate last changed that file. */

const MARK_MS = 4000;
const OPTIONS = { readOnly: true, domReadOnly: true, minimap: { enabled: false }, fontSize: 13, lineHeight: 20,
  scrollBeyondLastLine: false, automaticLayout: true, padding: { top: 12 },
  fontFamily: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace" };

function FileView({ path, value, original, diff, follow, at, scope }) {
  const [initial] = useState(value);
  const box = useRef({ editor: null, monaco: null, marks: null, timer: null, value, follow, at });
  useEffect(() => { Object.assign(box.current, { value, follow, at }); });
  useEffect(() => () => clearTimeout(box.current.timer), []);

  const sync = useCallback((quiet) => {
    const b = box.current;
    const model = b.editor?.getModel();
    if (!model || b.value == null) return;
    const next = b.value.replace(/\r\n?/g, model.getEOL());
    const old = model.getValue();
    if (old === next) return;
    const c = changeBetween(old, next);
    const from = model.getPositionAt(c.from), to = model.getPositionAt(c.to);
    model.applyEdits([{ range: new b.monaco.Range(from.lineNumber, from.column, to.lineNumber, to.column), text: c.text }]);
    if (quiet) return;
    const first = from.lineNumber;
    const last = Math.max(first, model.getPositionAt(c.from + c.text.length).lineNumber);
    b.marks?.clear();
    b.marks = b.editor.createDecorationsCollection([
      { range: new b.monaco.Range(first, 1, last, 1), options: { isWholeLine: true, className: 'live-change-line' } }]);
    clearTimeout(b.timer);
    b.timer = setTimeout(() => b.marks?.clear(), MARK_MS);
    if (b.follow) b.editor.revealLinesInCenterIfOutsideViewport(first, last);
  }, []);

  useEffect(() => { sync(false); }, [value, sync]);

  const onReady = useCallback((editor, monaco) => {
    Object.assign(box.current, { editor, monaco });
    sync(true);                                    // what arrived while the editor was loading
    const { follow: following, at: offset } = box.current;
    const model = editor.getModel();
    if (following && offset != null && model) editor.revealLineInCenter(model.getPositionAt(offset).lineNumber);
  }, [sync]);

  if (diff) {
    return <SafeDiffEditor original={original ?? ''} modified={initial ?? ''} language={languageOf(path)} theme="vs-dark"
      options={{ ...OPTIONS, renderSideBySide: true, originalEditable: false }} onReady={onReady} />;
  }
  return <Editor path={`live/${scope}/${path}`} defaultValue={initial ?? ''} language={languageOf(path)} theme="vs-dark"
    options={OPTIONS} onMount={onReady} />;
}

/** `value`: the file now; `original`: as the stage began (for the diff view); `follow`: bring changes
    into sight; `at`: where the candidate last changed it (an offset); `scope`: keeps rooms' files apart. */
export default function LiveEditor(props) {
  return <FileView key={`${props.path}|${props.diff ? 'diff' : 'file'}`} {...props} />;
}
