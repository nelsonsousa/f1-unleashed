import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { dirname, join, resolve } from 'node:path';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');

const INERT = {
    setTimeout: () => 0, clearTimeout: () => {}, setInterval: () => 0, clearInterval: () => {},
    requestAnimationFrame: () => 0, cancelAnimationFrame: () => {},
};

function accessorsFor(code) {
    const decl = [...code.matchAll(/^(?:async\s+)?function\s+(\w+)|^(const|let|var)\s+(\w+)/gm)];
    const members = decl.map((m) => {
        const name = m[1] || m[3];
        const isConst = m[2] === 'const';
        return `get ${name}() { return ${name}; }` + (isConst ? '' : `, set ${name}(v) { ${name} = v; }`);
    });
    return `\n;return { ${members.join(', ')} };`;
}

export function loadFile(rel, userGlobals = {}, { expose = true } = {}) {
    const globals = { ...INERT, ...userGlobals };
    const abs = join(root, rel);
    const code = readFileSync(abs, 'utf8');
    const params = Object.keys(globals);
    const tail = expose ? accessorsFor(code) : '';
    const fn = vm.compileFunction(code + tail, params, { filename: pathToFileURL(abs).href });
    return fn(...params.map((n) => globals[n]));
}
