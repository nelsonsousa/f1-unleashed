(function () {
    const LEVELS = ['error', 'warning', 'normal', 'verbose', 'debug'];
    const script = typeof document !== 'undefined' ? document.currentScript : null;
    const pageDefault = script && script.dataset ? script.dataset.level : null;
    let stored = null;
    try {
        stored = window.localStorage.getItem('f1LogLevel');
    } catch (e) {
        stored = null;
    }
    const level = [stored, pageDefault].find((name) => LEVELS.includes(name)) || 'normal';
    const rank = LEVELS.indexOf(level);

    function enabled(name) {
        const wanted = LEVELS.indexOf(name);
        return wanted >= 0 && wanted <= rank;
    }

    function method(wanted, name) {
        return enabled(wanted) ? console[name].bind(console) : () => {};
    }

    F1Unleashed.log = {
        level,
        enabled,
        error: method('error', 'error'),
        warn: method('warning', 'warn'),
        info: method('normal', 'log'),
        verbose: method('verbose', 'log'),
        debug: method('debug', 'debug'),
    };
})();
