/* What a workspace file is, from its name, for Python and JavaScript tasks (build item 19). The server
   decides the same things in app/workspace/stacks.py. Kept apart from monaco.js so views can use it
   without loading the editor. */

const CODE = /\.(py|js|jsx|mjs|cjs|ts|tsx|css|html)$/i;
const PY_TEST = /(^|\/)test_[^/]*\.py$|_test\.py$/;
const JS_TEST = /\.(test|spec)\.(js|jsx|mjs|cjs|ts|tsx)$/;
const MAIN = /(^|\/)(api\.py|main\.py|app\.jsx?|App\.jsx|index\.jsx?)$/;

/** Source code (shown with the code icon), as opposed to docs and settings. */
export const isCodeFile = (path) => CODE.test(path);

/** A test file: pytest's test_*.py and *_test.py, or *.test.js and *.spec.js (also .jsx, .mjs, .cjs, .ts, .tsx). */
export const isTestFile = (path) => PY_TEST.test(path) || JS_TEST.test(path);

/** The file to show first: the README, else the app's main code file, else any code that isn't a test. */
export function firstFile(paths) {
  const code = paths.filter(p => isCodeFile(p) && !isTestFile(p));
  return paths.find(p => p === 'README.md') || code.find(p => MAIN.test(p)) || code[0] || paths[0] || null;
}

/** An example name for a new test file, in the task's own style (next to its first test file). */
export function exampleTestPath(paths) {
  const sample = paths.find(isTestFile);
  if (!sample) return 'tests/test_my_case.py';
  const dir = sample.includes('/') ? sample.slice(0, sample.lastIndexOf('/') + 1) : '';
  const js = sample.match(JS_TEST);
  return js ? `${dir}my_case.${js[1]}.${js[2]}` : `${dir}test_my_case.py`;
}
