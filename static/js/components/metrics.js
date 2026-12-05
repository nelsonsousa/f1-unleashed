(function () {
    const ENDPOINT = '/api/v1/metrics/client';
    const SCHEMA_VERSION = 1;
    const WINDOW_MS = 60000;
    const IDLE_TIMEOUT_MS = 2000;
    const BUCKET_EDGES_MS = [20, 33, 50, 100];
    const BUCKET_COUNT = BUCKET_EDGES_MS.length + 1;
    const SLOWEST_KEEP = 3;
    const LABEL_MAX = 64;
    const LONG_TASK_OVER_A_MS = 100;
    const LONG_TASK_OVER_B_MS = 250;
    const INPUT_DURATION_THRESHOLD_MS = 100;
    const INPUT_OVER_MS = 200;
    const BREACH_LONG_TASK_MS = 250;
    const BREACH_FRAMES_OVER_100 = 5;
    const BREACH_SEEK_MS = 2000;
    const BREACH_QUEUE_AGE_MS = 1000;
    const PAGE_PATTERN = /^\/[A-Za-z0-9._~\/%-]*$/;
    const PAGE_MAX = 128;
    const SESSION_TYPES = ['practice', 'qualifying', 'race'];

    const pageId = (function () {
        let s = '';
        try {
            while (s.length < 16) s += Math.random().toString(36).slice(2);
        } catch (e) {
            s = 'page';
        }
        return ('p' + s).slice(0, 17).replace(/[^A-Za-z0-9]/g, 'x');
    })();

    let active = false;
    let intervalId = null;
    let rafId = null;
    let observers = [];
    let lastFrame = null;
    let hiddenSince = null;
    let restoringSince = null;
    let seekAt = null;
    let restoreSeen = false;
    let closedAt = null;
    let win = newWindow(0);
    let pending = [];

    function newWindow(now) {
        return {
            t0: now,
            hiddenMs: 0,
            restoringMs: 0,
            lt: { count: 0, total: 0, max: 0, over100: 0, over250: 0 },
            fr: { count: 0, max: 0, b: [0, 0, 0, 0, 0] },
            fl: { count: 0, max: 0, b: [0, 0, 0, 0, 0], slow: [] },
            bus: { n: 0, maxHandler: 0, maxQueue: 0, b: [0, 0, 0, 0, 0] },
            seek: { count: 0, max: 0, last: 0 },
            inp: { n: 0, max: 0, over200: 0 },
            rc: { count: 0, disconnected: 0 },
        };
    }

    function now() {
        return performance.now();
    }

    function num(v) {
        return typeof v === 'number' && isFinite(v);
    }

    function bucketOf(ms) {
        for (let i = 0; i < BUCKET_EDGES_MS.length; i++) {
            if (ms < BUCKET_EDGES_MS[i]) return i;
        }
        return BUCKET_COUNT - 1;
    }

    function round(v, places) {
        const k = Math.pow(10, places);
        return Math.round(v * k) / k;
    }

    function isHidden() {
        return document.visibilityState === 'hidden';
    }

    function enabled() {
        const s = F1Unleashed.settings;
        return !(s && s.metrics && s.metrics.clientBeacon === false);
    }

    function addLongTask(ms) {
        if (!num(ms) || ms < 0) return;
        const l = win.lt;
        l.count += 1;
        l.total += ms;
        if (ms > l.max) l.max = ms;
        if (ms > LONG_TASK_OVER_A_MS) l.over100 += 1;
        if (ms > LONG_TASK_OVER_B_MS) l.over250 += 1;
    }

    function addFrame(ms) {
        if (!num(ms) || ms < 0) return;
        const f = win.fr;
        f.count += 1;
        if (ms > f.max) f.max = ms;
        f.b[bucketOf(ms)] += 1;
    }

    function addSlowest(id, ms) {
        const list = win.fl.slow;
        const label = String(id == null ? '' : id).slice(0, LABEL_MAX);
        if (!label) return;
        for (let i = 0; i < list.length; i++) {
            if (list[i].id === label) {
                if (ms > list[i].ms) list[i].ms = ms;
                list.sort((a, b) => b.ms - a.ms);
                return;
            }
        }
        if (list.length < SLOWEST_KEEP) {
            list.push({ id: label, ms });
        } else if (ms > list[list.length - 1].ms) {
            list[list.length - 1] = { id: label, ms };
        } else {
            return;
        }
        list.sort((a, b) => b.ms - a.ms);
    }

    function addFlush(ms) {
        if (!num(ms) || ms < 0) return;
        const f = win.fl;
        f.count += 1;
        if (ms > f.max) f.max = ms;
        f.b[bucketOf(ms)] += 1;
    }

    function addHandler(ms) {
        if (!num(ms) || ms < 0) return;
        const b = win.bus;
        b.n += 1;
        if (ms > b.maxHandler) b.maxHandler = ms;
        b.b[bucketOf(ms)] += 1;
    }

    function addQueueAge(ms) {
        if (!num(ms)) return;
        const age = ms < 0 ? 0 : ms;
        if (age > win.bus.maxQueue) win.bus.maxQueue = age;
    }

    function addSeek(ms) {
        if (!num(ms) || ms < 0) return;
        const s = win.seek;
        s.count += 1;
        if (ms > s.max) s.max = ms;
        s.last = ms;
    }

    function addInput(ms) {
        if (!num(ms) || ms < 0) return;
        const i = win.inp;
        i.n += 1;
        if (ms > i.max) i.max = ms;
        if (ms > INPUT_OVER_MS) i.over200 += 1;
    }

    function addReconnectTime(ms) {
        if (!num(ms) || ms < 0) return;
        win.rc.disconnected += ms;
    }

    function userAgent() {
        let ua = '';
        try { ua = String(navigator.userAgent || ''); } catch (e) { ua = ''; }
        const table = [
            ['edge', /Edg\/(\d+)/],
            ['opera', /OPR\/(\d+)/],
            ['firefox', /Firefox\/(\d+)/],
            ['chrome', /Chrome\/(\d+)/],
            ['safari', /Version\/(\d+)[^]*Safari/],
        ];
        for (const [family, re] of table) {
            const m = re.exec(ua);
            if (m) return { family, major: parseInt(m[1], 10) || 0 };
        }
        return { family: 'other', major: 0 };
    }

    function pagePath() {
        let p = '/';
        try { p = String(window.location.pathname); } catch (e) { return '/'; }
        if (p.length > PAGE_MAX || p.indexOf('//') !== -1 || !PAGE_PATTERN.test(p)) return '/';
        return p;
    }

    function sessionType() {
        const t = String((F1Unleashed.config && F1Unleashed.config.sessionType) || '').toLowerCase();
        if (SESSION_TYPES.indexOf(t) !== -1) return t;
        if (t.indexOf('qual') !== -1 || t.indexOf('shootout') !== -1) return 'qualifying';
        if (t.indexOf('practice') !== -1) return 'practice';
        return 'race';
    }

    function speedBucket(speed) {
        if (!num(speed) || speed <= 1) return 1;
        return speed <= 2 ? 2 : 4;
    }

    function ratio(ms, windowMs) {
        if (windowMs <= 0) return 0;
        return round(Math.min(1, Math.max(0, ms / windowMs)), 3);
    }

    function syncRestoring(t) {
        const bus = F1Unleashed.messageBus;
        const r = !!(bus && bus.restoring);
        if (r && restoringSince === null) {
            restoringSince = t;
        } else if (!r && restoringSince !== null) {
            win.restoringMs += t - restoringSince;
            restoringSince = null;
        }
        return r;
    }

    function isEmpty() {
        return win.fr.count === 0 && win.fl.count === 0 && win.bus.n === 0 && win.lt.count === 0
            && win.inp.n === 0 && win.seek.count === 0 && win.rc.count === 0;
    }

    function capture(t) {
        return {
            w: win,
            windowMs: Math.max(0, t - win.t0),
            hiddenMs: win.hiddenMs + (hiddenSince !== null ? t - hiddenSince : 0),
            restoringMs: win.restoringMs + (restoringSince !== null ? t - restoringSince : 0),
        };
    }

    function build(parts) {
        const bus = F1Unleashed.messageBus || {};
        const { w, windowMs, hiddenMs, restoringMs } = parts;
        const rec = {
            v: SCHEMA_VERSION,
            pageId,
            page: pagePath(),
            mode: bus.isLive ? 'live' : 'replay',
            sessionType: sessionType(),
            speed: speedBucket(bus.speed),
            ua: userAgent(),
            windowMs: Math.round(windowMs),
            hiddenRatio: ratio(hiddenMs, windowMs),
            restoringRatio: ratio(restoringMs, windowMs),
            breach: false,
            frames: { count: w.fr.count, maxMs: round(w.fr.max, 2), buckets: w.fr.b.slice() },
            flush: {
                count: w.fl.count,
                maxMs: round(w.fl.max, 2),
                buckets: w.fl.b.slice(),
                slowest: w.fl.slow.map((s) => ({ id: s.id, ms: round(s.ms, 2) })),
            },
            bus: {
                messages: w.bus.n,
                maxHandlerMs: round(w.bus.maxHandler, 2),
                maxQueueAgeMs: round(w.bus.maxQueue, 2),
                buckets: w.bus.b.slice(),
            },
            reconnects: { count: w.rc.count, disconnectedMs: Math.round(w.rc.disconnected) },
        };
        if (w.lt.count > 0) {
            rec.longTasks = {
                count: w.lt.count,
                totalMs: round(w.lt.total, 2),
                maxMs: round(w.lt.max, 2),
                over100: w.lt.over100,
                over250: w.lt.over250,
            };
        }
        if (w.inp.n > 0) rec.inputDelay = { maxMs: round(w.inp.max, 2), over200: w.inp.over200 };
        if (w.seek.count > 0) rec.seek = { count: w.seek.count, maxMs: round(w.seek.max, 2), lastMs: round(w.seek.last, 2) };
        try {
            const used = performance.memory && performance.memory.usedJSHeapSize;
            if (num(used) && used >= 0) rec.heapBytes = Math.round(used);
        } catch (e) {
        }
        rec.breach = w.lt.max > BREACH_LONG_TASK_MS
            || w.fr.b[BUCKET_COUNT - 1] >= BREACH_FRAMES_OVER_100
            || w.seek.max > BREACH_SEEK_MS
            || w.bus.maxQueue > BREACH_QUEUE_AGE_MS;
        return rec;
    }

    function resetWindow(t) {
        win = newWindow(t);
        if (hiddenSince !== null) hiddenSince = t;
        if (restoringSince !== null) restoringSince = t;
    }

    function transmit(rec) {
        const json = JSON.stringify(rec);
        let sent = false;
        try {
            if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function' && typeof Blob !== 'undefined') {
                sent = !!navigator.sendBeacon(ENDPOINT, new Blob([json], { type: 'application/json' }));
            }
        } catch (e) {
            sent = false;
        }
        if (sent) return;
        try {
            if (typeof fetch !== 'function') return;
            const p = fetch(ENDPOINT, {
                method: 'POST',
                keepalive: true,
                headers: { 'Content-Type': 'application/json' },
                body: json,
            });
            if (p && typeof p.catch === 'function') p.catch(() => {});
        } catch (e) {
        }
    }

    function drainPending() {
        const list = pending;
        pending = [];
        for (const item of list) {
            if (item.done) continue;
            item.done = true;
            transmit(build(item.parts));
        }
    }

    function defer(item) {
        const run = guarded(function () {
            if (item.done) return;
            item.done = true;
            pending = pending.filter((x) => x !== item);
            transmit(build(item.parts));
        });
        if (typeof requestIdleCallback === 'function') {
            requestIdleCallback(run, { timeout: IDLE_TIMEOUT_MS });
        } else {
            setTimeout(run, 0);
        }
    }

    function flushWindow(deferSend) {
        const t = now();
        syncRestoring(t);
        if (!deferSend) drainPending();
        if (!isEmpty()) {
            const parts = capture(t);
            if (deferSend) {
                const item = { parts, done: false };
                pending.push(item);
                defer(item);
            } else {
                transmit(build(parts));
            }
        }
        resetWindow(t);
    }

    function guarded(fn) {
        return function () {
            try { return fn.apply(null, arguments); } catch (e) { return undefined; }
        };
    }

    const onTick = guarded(function () {
        if (active) flushWindow(true);
    });

    const onPageHide = guarded(function () {
        if (active) flushWindow();
    });

    const onVisibility = guarded(function () {
        if (!active) return;
        lastFrame = null;
        if (isHidden()) {
            flushWindow();
            hiddenSince = now();
        } else if (hiddenSince !== null) {
            win.hiddenMs += now() - hiddenSince;
            hiddenSince = null;
        }
    });

    function onFrame(ts) {
        rafId = null;
        if (!active) return;
        try {
            if (isHidden()) {
                lastFrame = null;
            } else {
                if (lastFrame !== null) addFrame(ts - lastFrame);
                lastFrame = ts;
            }
        } catch (e) {
        }
        try { rafId = requestAnimationFrame(onFrame); } catch (e) { rafId = null; }
    }

    function observe(type, extra, handler) {
        let po = null;
        try {
            if (typeof PerformanceObserver === 'undefined') return;
            po = new PerformanceObserver(guarded(function (list) {
                if (!active) return;
                const entries = list.getEntries();
                for (let i = 0; i < entries.length; i++) handler(entries[i].duration);
            }));
            po.observe(Object.assign({ type }, extra));
            observers.push(po);
        } catch (e) {
            try { if (po) po.disconnect(); } catch (e2) {
            }
        }
    }

    function start() {
        try {
            if (active) {
                if (!enabled()) stop();
                return;
            }
            if (!enabled()) return;
            active = true;
            const t = now();
            win = newWindow(t);
            lastFrame = null;
            seekAt = null;
            restoreSeen = false;
            closedAt = null;
            hiddenSince = isHidden() ? t : null;
            restoringSince = null;
            syncRestoring(t);
            observe('longtask', {}, addLongTask);
            observe('event', { durationThreshold: INPUT_DURATION_THRESHOLD_MS }, addInput);
            intervalId = setInterval(onTick, WINDOW_MS);
            rafId = requestAnimationFrame(onFrame);
            document.addEventListener('visibilitychange', onVisibility);
            window.addEventListener('pagehide', onPageHide);
        } catch (e) {
        }
    }

    function stop() {
        try {
            const wasActive = active;
            active = false;
            for (const po of observers) {
                try { po.disconnect(); } catch (e) {
                }
            }
            observers = [];
            for (const item of pending) item.done = true;
            pending = [];
            if (intervalId !== null) { clearInterval(intervalId); intervalId = null; }
            if (rafId !== null) { cancelAnimationFrame(rafId); rafId = null; }
            if (wasActive) {
                document.removeEventListener('visibilitychange', onVisibility);
                window.removeEventListener('pagehide', onPageHide);
            }
            hiddenSince = null;
            restoringSince = null;
            seekAt = null;
            restoreSeen = false;
            closedAt = null;
            win = newWindow(0);
        } catch (e) {
        }
    }

    function snapshot() {
        try {
            return build(capture(now()));
        } catch (e) {
            return {};
        }
    }

    function record(name, value) {
        try {
            if (!active) return;
            switch (name) {
                case 'longTask': addLongTask(value); break;
                case 'frame': addFrame(value); break;
                case 'flush': addFlush(value); break;
                case 'handler': addHandler(value); break;
                case 'queueAge': addQueueAge(value); break;
                case 'seek': addSeek(value); break;
                case 'inputDelay': addInput(value); break;
                case 'reconnect': addReconnectTime(value); break;
                default: break;
            }
        } catch (e) {
        }
    }

    const hooks = {
        messageStart: guarded(function (event) {
            if (!active) return null;
            const t = now();
            const ts = event && event.timeStamp;
            if (num(ts)) addQueueAge(t - ts);
            return t;
        }),
        messageEnd: guarded(function (t0) {
            if (!active || !num(t0)) return;
            const t = now();
            addHandler(t - t0);
            if (syncRestoring(t) && seekAt !== null) restoreSeen = true;
        }),
        flushStart: guarded(function () {
            return active ? now() : null;
        }),
        renderStart: guarded(function () {
            return active ? now() : null;
        }),
        renderEnd: guarded(function (id, t0) {
            if (!active || !num(t0)) return;
            addSlowest(id, now() - t0);
        }),
        flushEnd: guarded(function (t0) {
            if (!active || !num(t0)) return;
            const t = now();
            addFlush(t - t0);
            if (seekAt !== null && restoreSeen) {
                addSeek(t - seekAt);
                seekAt = null;
                restoreSeen = false;
            }
        }),
        seekStart: guarded(function () {
            if (!active) return;
            seekAt = now();
            restoreSeen = false;
        }),
        connectionClosed: guarded(function () {
            if (!active || closedAt !== null) return;
            win.rc.count += 1;
            closedAt = now();
        }),
        connectionOpened: guarded(function () {
            if (!active || closedAt === null) return;
            addReconnectTime(now() - closedAt);
            closedAt = null;
        }),
    };

    F1Unleashed.metrics = Object.assign({ start, stop, snapshot, record }, hooks);
})();
