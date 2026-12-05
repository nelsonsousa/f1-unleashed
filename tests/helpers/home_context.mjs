import { loadComponent } from './f1_globals.mjs';

export function homeCtx(globals = {}) {
    const w = {};
    loadComponent('static/js/utils/html_escape.js', { window: w }, { expose: false });
    const docRef = { current: { addEventListener() {}, getElementById: () => null, querySelector: () => null } };
    const document = new Proxy({}, { get: (_t, k) => docRef.current[k] });
    const { document: testDoc, ...rest } = globals;
    const m = loadComponent('static/js/home.js', { window: w, document, ...rest }, { namespace: w.F1Unleashed });
    if (testDoc) docRef.current = testDoc;
    m.window = w;
    return m;
}
