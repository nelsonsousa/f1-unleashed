

(function () {
    const messageBus = F1Unleashed.messageBus;
    const SESSION_TYPE = (F1Unleashed.config && F1Unleashed.config.sessionType) || 'practice';
    let segmentLayout = null;
    const IS_RACE = SESSION_TYPE === 'race';
    const IS_QUALI = SESSION_TYPE === 'qualifying';
    const IS_PRACTICE = !IS_RACE && !IS_QUALI;

    const SEGMENT_COLOR_CLASS = {
        '#ffd700': 'c-yellow',
        '#00ff00': 'c-green',
        '#ff00ff': 'c-purple',
        '#ffffff': 'c-dim',
    };

    const state = {
        drivers: {},
        standingsOrder: [],
        driverData: {},
        timing: {},
        prevLap: {},
        sectorsCleared: {},
        tyres: {},
        currentTyre: {},
        tyreHistory: {},
        lapTimes: {},
        status: {},
        lapCls: {},
        prediction: {},
        currentLap: 0,
        qualifyingSegment: null,
        eliminated: new Set(),
    };

    function isFinished(num) {

        return state.status[num] === 'CHECKERED';
    }

    function getTyreSvg(compound, isNew) {
        const c = (compound || 'unknown').toLowerCase();
        return `/static/images/tyres/${c}-${isNew ? 'new' : 'used'}.svg`;
    }

    function ensureDriver(num) {
        if (!state.drivers[num]) {
            state.drivers[num] = {
                tla: num,
                color: F1Unleashed.colors.team[num] || F1Unleashed.colors.defaultCar,
                team: '',
            };
        }
        return state.drivers[num];
    }

    function tyreLaps(stint, currentLap) {

        if (stint.totalLaps != null && stint.startLaps != null) {
            return Math.max(0, stint.totalLaps - stint.startLaps);
        }
        if (stint.totalLaps != null) return stint.totalLaps;
        if (stint.lap != null && currentLap > 0) {
            return Math.max(0, currentLap - stint.lap);
        }
        return 0;
    }

    let driverPenalties = {};

    let driverModes = {};

    messageBus.on('driverMode:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        driverModes[num] = data && typeof data === 'object' ? data : null;
        render();
    });

    messageBus.on('driverPenalties:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        driverPenalties[num] = Array.isArray(data) ? data : [];
        render();
    });

    const _WAVING_FLAG_PATH = 'M1 3 Q4 1 8 3 T15 3 V13 Q12 15 8 13 T1 13 Z';
    function flagSvg(fill, extra) {
        return `<svg width="16" height="16" viewBox="0 0 16 16" `
             + `stroke="rgba(0,0,0,0.7)" stroke-width="0.5" `
             + `fill="${fill}">`
             + (extra || '')
             + `<path d="${_WAVING_FLAG_PATH}"/>`
             + `</svg>`;
    }
    const TRACK_LIMITS_FLAG_SVG =

        `<svg width="16" height="16" viewBox="0 0 16 16" `
        + `stroke="rgba(0,0,0,0.7)" stroke-width="0.5">`
        + `<path d="${_WAVING_FLAG_PATH}" fill="#ffffff"/>`
        + `<path d="M1 3 L15 13 Q12 15 8 13 T1 13 Z" fill="#1a1a1a" `
        + `stroke="#ffffff" stroke-width="0.5"/>`
        + `</svg>`;
    const BLUE_FLAG_SVG = flagSvg('#1d77ff');

    function _indicatorPriority(kind) {

        if (kind === 'blackFlag') return -1;
        if (kind === 'dt' || kind === 'sg') return 0;
        if (typeof kind === 'string' && /^\d+s$/.test(kind)) return 0;
        if (kind === 'investigation') return 1;
        if (kind === 'deferred' || kind === 'noted') return 2;
        if (kind === 'trackLimits') return 3;
        if (kind === 'blueFlag') return 4;
        return 5;
    }
    function getDriverIndicators(num) {
        const list = driverPenalties[num];
        if (!list || !list.length) return [];
        const nowMs = messageBus.getCurrentOffset
            ? messageBus.getCurrentOffset() * 1000 : 0;
        const matches = [];
        for (const e of list) {

            if (e.kind === 'blueFlag'
                    && e.untilMs != null && e.untilMs < nowMs) continue;
            matches.push(e);
        }
        matches.sort((a, b) => {
            const pa = _indicatorPriority(a.kind);
            const pb = _indicatorPriority(b.kind);
            if (pa !== pb) return pa - pb;
            return (a.tsMs || 0) - (b.tsMs || 0);
        });
        return matches;
    }
    function isDriverDSQ(num) {

        return state.status[num] === 'DSQ';
    }
    function renderModeBadges(num) {
        const m = driverModes[num];
        if (!m) return '';
        let html = '';
        const OT_BADGES = {
            detected: ['pen-ot', 'Overtake mode detected'],
            detected_low: ['pen-ot pen-ot-low', 'Overtake mode detected (low confidence)'],
            active: ['pen-ot pen-ot-active', 'Overtake mode active'],
            active_low: ['pen-ot pen-ot-low pen-ot-active', 'Overtake mode active (low confidence)'],
        };
        const ot = OT_BADGES[m.ot];
        if (ot) html += `<span class="pen-badge pen-mode ${ot[0]}" data-tooltip="${ot[1]}">OT</span>`;
        return html;
    }
    function renderPenaltyStack(num) {
        if (isDriverDSQ(num)) {
            return `<span class="pen-stack"><span class="pen-badge pen-dsq" data-tooltip="DISQUALIFIED">DSQ</span></span>`;
        }
        const inds = getDriverIndicators(num);
        const modes = renderModeBadges(num);
        if (!inds.length && !modes) return '';
        const parts = ['<span class="pen-stack">'];
        for (const i of inds) {
            const tip = (i.tooltip || '').replace(/"/g, '&quot;');
            if (i.kind === 'trackLimits') {
                parts.push(`<span class="pen-flag" data-tooltip="${tip}">${TRACK_LIMITS_FLAG_SVG}</span>`);
            } else if (i.kind === 'blueFlag') {
                parts.push(`<span class="pen-flag" data-tooltip="${tip}">${BLUE_FLAG_SVG}</span>`);
            } else {
                const colorCls = `pen-${i.color || 'white'}`;
                parts.push(`<span class="pen-badge ${colorCls}" data-tooltip="${tip}">${i.label || ''}</span>`);
            }
        }
        parts.push(modes);
        parts.push('</span>');
        return parts.join('');
    }

    messageBus.on('driverList', (data) => {
        if (!data || typeof data !== 'object') return;
        for (const [num, info] of Object.entries(data)) {
            const d = ensureDriver(num);
            if (info.tla) d.tla = info.tla;
            if (info.teamColour) d.color = `#${info.teamColour}`;
            if (info.teamName) d.team = info.teamName;
        }
        render();
    });

    function ensureData(num) {
        if (!state.driverData[num]) state.driverData[num] = {};
        return state.driverData[num];
    }

    messageBus.on('standings', (data) => {
        if (!data || !Array.isArray(data.drivers)) return;
        state.standingsOrder = data.drivers.map(e => String(e.num));
        for (const e of data.drivers) ensureData(String(e.num));
        render();
    });

    messageBus.on('qualifyingSegment', (data) => {
        if (!data) return;
        const newElim = new Set((data.eliminated || []).map(String));

        if (!messageBus.restoring && data.segment && data.segment !== state.qualifyingSegment) {
            for (const num of Object.keys(state.timing)) {
                if (newElim.has(num)) continue;
                const t = state.timing[num];
                t.lapTime = null; t.personalFastest = false; t.overallFastest = false;
                delete state.prevLap[num];
                state.sectorsCleared[num] = false;
            }
            for (const num of Object.keys(state.driverData)) {
                if (newElim.has(num)) continue;
                const e = state.driverData[num];
                e.gap = ''; e.gapIsRed = false; e.gapTrend = '';
            }
        }
        if (data.segment) state.qualifyingSegment = data.segment;
        state.eliminated = newElim;
        render();
    });

    messageBus.on('raceLaps', (data) => {
        if (data && data.currentLap != null) {
            state.currentLap = data.currentLap;
            render();
        }
    });

    messageBus.on('driverGap:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        const e = ensureData(num);
        e.gap = data.gap || '';
        e.gapIsRed = !!data.cutoff;
        e.gapTrend = data.trend || '';
        e.gapBand = data.band || '';
        render();
    });

    messageBus.on('driverInt:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        const e = ensureData(num);

        if (typeof data === 'string') { e.interval = data || ''; e.intTrend = ''; }
        else { e.interval = (data && data.interval) || ''; e.intTrend = (data && data.trend) || ''; }
        render();
    });

    messageBus.on('driverPaceColour:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        ensureData(num).paceColour = data.colour || null;
        render();
    });

    messageBus.on('driverBestLapColour:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        ensureData(num).bestLapColour = data.colour || null;
        render();
    });

    messageBus.on('driverSectorColour:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        ensureData(num).sectorColour = Array.isArray(data) ? data : [];
        render();
    });

    messageBus.on('driverBestSectors:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        ensureData(num).bestSectors = Array.isArray(data) ? data : [];
        render();
    });
    messageBus.on('driverBestSectorColour:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        ensureData(num).bestSectorColour = Array.isArray(data) ? data : [];
        render();
    });

    messageBus.on('driverLaps:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        const t = state.timing[num] || (state.timing[num] = {});
        const prevLapNum = t.lap;

        t.lap = data.currentLap;

        t.bestLapTime = data.bestLap ? data.bestLap.time : null;
        if (data.lastLap) {
            t.lapTime = data.lastLap.time;
            t.personalFastest = data.lastLap.personalBest;
            t.overallFastest = data.lastLap.overallBest;
        } else {

            t.lapTime = null;
            t.personalFastest = false;
            t.overallFastest = false;
        }

        if (data.lastLap && data.lastLap.lap != null && data.lastLap.time) {
            (state.lapTimes[num] || (state.lapTimes[num] = {}))[data.lastLap.lap] =
                data.lastLap.time;
        }

        const e = ensureData(num);
        if (data.bestLap) {
            e.bestLap = data.bestLap.time;
            e.bestLapPersonal = true;
            e.bestLapNum = data.bestLap.lap;
        } else {

            e.bestLap = null;
            e.bestLapNum = null;
            e.bestLapPersonal = false;
        }

        if (data.lastLap && data.lastLap.lap != null) {
            state.prevLap[num] = {
                lap: data.lastLap.lap,
                lapTime: data.lastLap.time,
                overallFastest: data.lastLap.overallBest,
                personalFastest: data.lastLap.personalBest,
                sectors: t.sectors ? t.sectors.map(s => ({ ...s })) : null,
            };
        }

        if (prevLapNum && data.currentLap && data.currentLap !== prevLapNum) {
            state.sectorsCleared[num] = false;
        }
        render();
    });

    messageBus.on('driverSectors:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !Array.isArray(data)) return;
        const t = state.timing[num] || (state.timing[num] = {});
        if (!t.sectors) t.sectors = [{}, {}, {}];
        if (data[0] && data[0].value && !state.sectorsCleared[num]) {
            state.sectorsCleared[num] = true;

            const pg = state.prediction[num];
            if (pg && pg.observed && pg.lap != null && (t.lap || 0) > pg.lap) {
                delete state.prediction[num];
            }
        }
        for (let i = 0; i < 3; i++) {
            const seg = t.sectors[i] && t.sectors[i].segments;
            t.sectors[i] = { ...(data[i] || {}), segments: seg || [] };
        }
        render();
    });

    messageBus.on('driverMiniSectors:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !Array.isArray(data)) return;
        const t = state.timing[num] || (state.timing[num] = {});
        if (!t.sectors) t.sectors = [{}, {}, {}];
        for (let i = 0; i < 3; i++) {
            t.sectors[i] = { ...(t.sectors[i] || {}), segments: data[i] || [] };
        }
        const layout = data.map(s => (Array.isArray(s) ? s.length : 0));
        if (layout.length === 3 && layout.some(n => n > 0)) {
            segmentLayout = layout;
        }
        render();
    });

    function rebuildTyres(num) {
        const hist = state.tyreHistory[num] || [];
        const cur = state.currentTyre[num];
        const stints = hist.map(s => ({
            compound: s.compound, new: s.isNew, totalLaps: s.totalLaps,
        }));
        if (cur) {
            stints.push({
                compound: cur.compound, new: cur.isNew,
                totalLaps: cur.age, current: true,
            });
        }
        state.tyres[num] = stints;
    }
    messageBus.on('currentTyre:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        state.currentTyre[num] = data;
        rebuildTyres(num);
        render();
    });
    messageBus.on('tyreHistory:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !Array.isArray(data)) return;
        state.tyreHistory[num] = data;
        rebuildTyres(num);
        render();
    });

    messageBus.on('driverStatus:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        state.status[num] = data;
        if (data === 'ELIMINATED') state.eliminated.add(num);

        if (data === 'STOP' || data === 'PIT') {
            const pg = state.prediction[num];
            if (pg && pg.observed) delete state.prediction[num];
        }
        render();
    });

    messageBus.on('driverLapClassification:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        const curr = state.lapCls[num] || { lap: 0 };
        if (data.lap != null && data.lap >= (curr.lap || 0)) {
            state.lapCls[num] = { lap: data.lap, status: data.type };
        }
        render();
    });

    messageBus.on('lapPrediction:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        state.prediction[num] = data || {};
        render();
    });

    messageBus.on('state:reset', () => {
        state.standingsOrder = [];
        state.driverData = {};
        state.timing = {};

        state.lapTimes = {};
        state.prevLap = {};
        state.sectorsCleared = {};
        state.tyres = {};
        state.currentTyre = {};
        state.tyreHistory = {};
        state.status = {};
        state.lapCls = {};
        state.prediction = {};
        state.currentLap = 0;
        state.qualifyingSegment = null;
        state.eliminated = new Set();
        driverPenalties = {};
        driverModes = {};
        if (_deferredSwapTimer != null) { clearTimeout(_deferredSwapTimer); _deferredSwapTimer = null; }
        _swapUntil = 0;
        render();
    });

    function emptySectorCells() {
        return '<span class="sector-time c-empty"></span>'.repeat(3);
    }

    function emptySegmentsHtml() {
        const layout = (segmentLayout || [9, 5, 10]);
        let html = '';
        for (let si = 0; si < 3; si++) {
            if (si > 0) html += '<span class="seg-spacer"></span>';
            for (let j = 0; j < (layout[si] || 0); j++) {
                html += '<span class="seg-bar"></span>';
            }
        }
        return html;
    }

    const CHEQUERED_SVG = '<svg class="st-chequered-svg" width="16" height="12" viewBox="0 0 16 12">'
        + '<rect width="16" height="12" fill="white"/>'
        + '<rect x="0"  y="0" width="4" height="3" fill="black"/>'
        + '<rect x="8"  y="0" width="4" height="3" fill="black"/>'
        + '<rect x="4"  y="3" width="4" height="3" fill="black"/>'
        + '<rect x="12" y="3" width="4" height="3" fill="black"/>'
        + '<rect x="0"  y="6" width="4" height="3" fill="black"/>'
        + '<rect x="8"  y="6" width="4" height="3" fill="black"/>'
        + '<rect x="4"  y="9" width="4" height="3" fill="black"/>'
        + '<rect x="12" y="9" width="4" height="3" fill="black"/>'
        + '<rect x="0.25" y="0.25" width="15.5" height="11.5" fill="none" stroke="rgba(0,0,0,0.7)" stroke-width="0.5"/>'
        + '</svg>';

    function statusCell(num) {

        let base;

        if (isFinished(num)) {
            base = { text: CHEQUERED_SVG, cls: 'st-chequered' };
            const stackHtml = renderPenaltyStack(num);
            if (stackHtml) base.text = `${base.text} ${stackHtml}`;
            return base;
        }
        const st = state.status[num];
        if (st === 'PIT')      base = { text: 'PIT',  cls: 'st-pit'  };
        else if (st === 'STOP') base = { text: 'STOP', cls: 'st-stop' };
        else if (st === 'RET')  base = { text: 'RET',  cls: 'st-ret'  };
        else if (IS_RACE) {
            base = (st === 'OUT')
                ? { text: 'OUT', cls: 'st-out' }
                : { text: '',    cls: 'st-track' };
        } else {
            const lc = state.lapCls[num];
            if (lc && lc.status) {

                const s = lc.status;
                base = { text: s, cls: `st-${s.toLowerCase()}` };
            } else if (st === 'OUT') base = { text: 'OUT',  cls: 'st-out'  };
            else if (st === 'TRACK') base = { text: 'PUSH', cls: 'st-push' };
            else                     base = { text: '',     cls: ''        };
        }

        const stackHtml = renderPenaltyStack(num);
        if (stackHtml) {
            base.text = base.text ? `${base.text} ${stackHtml}` : stackHtml;
        }
        return base;
    }

    const BEST_LAP_COLOUR_CLASS = {
        purple: 'c-purple', blue: 'c-blue', green: 'c-green',
        yellow: 'c-yellow', orange: 'c-orange', red: 'c-red',
        white: 'c-white',
    };

    function bestLapCell(num) {
        const e = state.driverData[num] || {};
        const t = state.timing[num] || {};
        const txt = e.bestLap || t.bestLapTime || '';

        const cls = txt ? (BEST_LAP_COLOUR_CLASS[e.bestLapColour] || '') : 'c-empty';
        return `<span class="lap-time ${cls}">${txt || '--:--.---'}</span>`;
    }

    function gapCellEmpty() {
        return '<span class="gap c-empty">--.---</span>';
    }

    function lastLapCell(num) {

        const cur = state.timing[num];
        const last = (cur && cur.lapTime) || '';

        const pc = (state.driverData[num] || {}).paceColour;

        if (pc === 'blank') {
            return `<span class="lap-time lap-last c-empty">--:--.---</span>`;
        }
        let cls = 'c-empty';
        if (last) {

            cls = (!pc || pc === 'white') ? 'c-dim' : `c-${pc}`;
        }
        return `<span class="lap-time lap-last ${cls}">${last || '--:--.---'}</span>`;
    }

    function sectorCells(num) {

        const lap = state.timing[num];
        const sectors = (lap && lap.sectors) || [{}, {}, {}];
        const colours = (state.driverData[num] || {}).sectorColour || [];
        const bestVals = (state.driverData[num] || {}).bestSectors || [];
        const bestCols = (state.driverData[num] || {}).bestSectorColour || [];
        const mode = state.sectorMode || [false, false, false];
        const out = [];
        for (let i = 0; i < 3; i++) {
            let v, c, white = false;
            if (mode[i]) {
                v = bestVals[i] || '';
                c = bestCols[i];
            } else {
                const s = sectors[i] || {};
                v = s.value || '';
                c = colours[i];
                white = !!s.white;
            }
            let cls;
            if (!v) cls = 'c-empty';
            else if (white) cls = 'c-dim';

            else cls = c === 'white' ? 'c-dim' : (c ? `c-${c}` : '');
            out.push(`<span class="sector-time ${cls}">${v || '--.---'}</span>`);
        }
        return out;
    }

    function segmentBarsCell(num) {
        const t = state.timing[num] || {};
        let sectors = t.sectors || [];

        if (IS_RACE) {
            const prevAny = state.prevLap[num];
            if (prevAny && prevAny.sectors) {
                sectors = [0, 1, 2].map((i) => {
                    const cur = sectors[i] || {};
                    if (cur && cur.segments && cur.segments.length) return cur;
                    return prevAny.sectors[i] || cur;
                });
            }
        }
        const layout = (segmentLayout || [9, 5, 10]);
        let html = '';
        for (let si = 0; si < 3; si++) {
            if (si > 0) html += '<span class="seg-spacer"></span>';
            const segs = (sectors[si] && sectors[si].segments) || [];
            const cnt = layout[si] || 0;
            for (let j = 0; j < cnt; j++) {
                const seg = j < segs.length ? segs[j] : null;
                const cls = seg ? (SEGMENT_COLOR_CLASS[seg] || '') : '';
                html += `<span class="seg-bar ${cls}"></span>`;
            }
        }
        return html;
    }

    function tyreCell(num) {
        const stints = state.tyres[num];
        if (!stints || !stints.length) return '';
        const t = state.timing[num] || {};
        const curLap = t.lap || 0;

        const slice = stints.slice().reverse();
        return slice.map((stint, i) => {
            if (!stint || !stint.compound) return '';
            const laps = tyreLaps(stint, curLap);

            const role = i === 0 ? 'tyre-stint-current' : 'tyre-stint-past';
            return `<span class="tyre-stint ${role}">` +
                `<img class="tyre-stint-icon" src="${getTyreSvg(stint.compound, stint.new)}" alt="${stint.compound}">` +
                `<span class="tyre-stint-laps">${laps}</span>` +
                `</span>`;
        }).join('');
    }

    function predictionCell(num) {

        const p = state.prediction[num];

        if (!p || p.status === 'lapEnd' || (p.projectedMs == null && p.predictedPos == null)) return '<span class="pred"></span>';
        const col = p.posColour ? ` c-${p.posColour}` : '';
        const projHtml = p.projectedMs != null
            ? `<span class="pred-proj${col}">${formatLapTimeTwoDecimals(p.projectedMs)}</span>`
            : `<span class="pred-proj${col}">-:--.--</span>`;
        const posHtml = p.predictedPos != null
            ? `<span class="pred-pos${col}">P${p.predictedPos}</span>` : '';
        return `<span class="pred">${projHtml}${posHtml}</span>`;
    }

    function formatLapTimeTwoDecimals(ms) {
        if (!ms) return '';
        const cs = Math.round(ms / 10);
        const min = Math.floor(cs / 6000);
        const sec = (cs % 6000) / 100;
        const secStr = sec < 10 ? `0${sec.toFixed(2)}` : sec.toFixed(2);
        return `${min}:${secStr}`;
    }

    function gapCell(num) {
        const e = state.driverData[num] || {};
        const txt = e.gap || '';
        if (!txt) return '<span class="gap c-empty">+-.---</span>';

        if (state.eliminated && state.eliminated.has(num)) {
            return `<span class="gap c-white">${txt}</span>`;
        }

        if (e.gapIsRed) return `<span class="gap c-red">${txt}</span>`;

        const band = e.gapBand ? ` c-${e.gapBand}` : '';
        return `<span class="gap${band}">${txt}</span>`;
    }

    function lapCountCell(num) {
        const t = state.timing[num] || {};

        const n = t.lap || 0;
        return `<span class="lap-count">${n || '0'}</span>`;
    }

    function gapOrLapForRaceP1(num, position) {
        const e = state.driverData[num] || {};
        if (position === 1) {

            return `<span class="gap p1-lap">${e.gap || ''}</span>`;
        }

        const t = e.gapTrend ? ` c-${e.gapTrend}` : '';
        return `<span class="gap${t}">${e.gap || ''}</span>`;
    }

    function intervalCell(num) {
        const e = state.driverData[num] || {};

        const t = e.intTrend ? ` c-${e.intTrend}` : '';
        return `<span class="interval${t}">${e.interval || ''}</span>`;
    }

    function buildRow(num, idx) {
        const drv = ensureDriver(num);
        const elim = state.eliminated.has(num);
        const cls = ['driver-row'];

        if (idx === 0) cls.push('p1');
        if (elim) cls.push('knocked-out');
        if (isDriverDSQ(num)) cls.push('dsq');

        const style = `style="--team-color:${drv.color}"`;
        const stt = statusCell(num);
        const sec = sectorCells(num);
        const idStart = [
            `<span class="rank">${idx + 1}</span>`,
            `<span class="driver-color" ${style}></span>`,
            `<span class="driver-tla">${drv.tla}</span>`,
            `<span class="driver-num">${num}</span>`,
            `<span class="status ${stt.cls}">${stt.text}</span>`,
        ];

        const idEnd = [
            `<span class="driver-tla driver-tla-end">${drv.tla}</span>`,
            `<span class="driver-color driver-color-end" ${style}></span>`,
            `<span class="rank rank-end">${idx + 1}</span>`,
        ];
        const mini = `<span class="segments">${segmentBarsCell(num)}</span>`;
        const laps = lapCountCell(num);
        let mid;
        if (IS_RACE) {
            mid = [gapOrLapForRaceP1(num, idx + 1), intervalCell(num), lastLapCell(num),
                   sec[0], sec[1], sec[2], mini, bestLapCell(num),
                   `<span class="tyres">${tyreCell(num)}</span>`, laps];
        } else if (IS_QUALI) {
            mid = [bestLapCell(num), gapCell(num), lastLapCell(num), predictionCell(num),
                   sec[0], sec[1], sec[2], mini,
                   `<span class="tyres">${tyreCell(num)}</span>`, laps];
        } else {
            mid = [bestLapCell(num), gapCell(num), lastLapCell(num),
                   sec[0], sec[1], sec[2], mini,
                   `<span class="tyres">${tyreCell(num)}</span>`, laps];
        }

        const cols = idStart.concat(mid, idEnd).join('<span class="col-spacer"></span>');
        return `<div class="${cls.join(' ')}" data-driver="${num}">${cols}</div>`;
    }

    function sectorHeaderCell(i) {
        const best = (state.sectorMode || [])[i];
        return '<span class="sec-toggle">' +
            `<button class="tile-btn sec-btn${best ? '' : ' active'}" data-sec="${i}" data-best="0">S${i + 1}</button>` +
            `<button class="tile-btn sec-btn${best ? ' active' : ''}" data-sec="${i}" data-best="1">BS${i + 1}</button>` +
            '</span>';
    }

    function buildHeader() {

        const e = '<span></span>';
        const idStart = [e, e, '<span>Driver</span>', e, e];
        const idEnd = [e, e, e];
        const sec = [sectorHeaderCell(0), sectorHeaderCell(1), sectorHeaderCell(2)];
        const mini = '<span>Mini-sectors</span>';
        const laps = '<span>Laps</span>';
        let mid;
        if (IS_RACE) {
            mid = ['<span>Gap</span>', '<span>Int</span>', '<span>Lap time</span>',
                   sec[0], sec[1], sec[2], mini, '<span>Best lap</span>',
                   '<span>Tyres</span>', laps];
        } else if (IS_QUALI) {
            mid = ['<span>Best lap</span>', '<span>Gap</span>', '<span>Lap time</span>', '<span>Forecast</span>',
                   sec[0], sec[1], sec[2], mini, '<span>Tyre</span>', laps];
        } else {
            mid = ['<span>Best lap</span>', '<span>Gap</span>', '<span>Lap time</span>',
                   sec[0], sec[1], sec[2], mini, '<span>Tyres</span>', laps];
        }
        const cells = idStart.concat(mid, idEnd).join('<span class="col-spacer"></span>');
        return '<div class="driver-header">' + cells + '</div>';
    }

    let _tooltipEl = null;
    let _mouseX = 0, _mouseY = 0, _mouseInside = false;

    function _ensureTooltip() {
        if (!_tooltipEl) {
            _tooltipEl = document.createElement('div');
            _tooltipEl.className = 'st-tooltip';
            _tooltipEl.style.display = 'none';
            document.body.appendChild(_tooltipEl);
        }
        return _tooltipEl;
    }

    function _updateTooltip() {
        const tip = _ensureTooltip();
        if (!_mouseInside) { tip.style.display = 'none'; return; }
        const el = document.elementFromPoint(_mouseX, _mouseY);
        const host = el && el.closest ? el.closest('[data-tooltip]') : null;
        const text = host && host.getAttribute('data-tooltip');
        if (!text) { tip.style.display = 'none'; return; }
        tip.textContent = text;
        tip.style.display = 'block';

        const pad = 12;
        const r = tip.getBoundingClientRect();
        let x = _mouseX + pad;
        let y = _mouseY + pad;
        if (x + r.width > window.innerWidth) x = _mouseX - r.width - pad;
        if (y + r.height > window.innerHeight) y = _mouseY - r.height - pad;
        tip.style.left = `${Math.max(0, x)}px`;
        tip.style.top = `${Math.max(0, y)}px`;
    }

    function _setupTooltip(container) {
        if (container._stTooltipBound) return;
        container._stTooltipBound = true;

        container.addEventListener('click', (e) => {
            const btn = e.target.closest('.tile-btn[data-sec]');
            if (btn) {
                const i = parseInt(btn.dataset.sec, 10);
                const best = btn.dataset.best === '1';
                const mode = state.sectorMode || (state.sectorMode = [false, false, false]);
                if (mode[i] !== best) { mode[i] = best; render(); }
                return;
            }
        });
        container.addEventListener('mousemove', (e) => {
            _mouseX = e.clientX;
            _mouseY = e.clientY;
            _mouseInside = true;
            _updateTooltip();
        });
        container.addEventListener('mouseleave', () => {
            _mouseInside = false;
            _updateTooltip();
        });
    }

    const MOVE_MS = 800;
    let _swapUntil = 0;
    let _deferredSwapTimer = null;

    function render() {
        if (!messageBus.restoring && Date.now() < _swapUntil) {
            if (_deferredSwapTimer == null) {
                _deferredSwapTimer = setTimeout(() => {
                    _deferredSwapTimer = null;
                    _swapUntil = 0;
                    messageBus.scheduleRender('standings', renderNow);
                }, _swapUntil - Date.now());
            }
            return;
        }
        messageBus.scheduleRender('standings', renderNow);
    }

    function patchElement(el, html) {
        const tmp = document.createElement('div');
        tmp.innerHTML = html;
        const newRoot = tmp.firstElementChild;
        if (!newRoot) return;
        patchNode(el, newRoot);
    }

    function syncAttributes(oldEl, newEl) {
        const oldAttrs = oldEl.attributes;
        for (let i = oldAttrs.length - 1; i >= 0; i--) {
            const name = oldAttrs[i].name;
            if (!newEl.hasAttribute(name)) oldEl.removeAttribute(name);
        }
        const newAttrs = newEl.attributes;
        for (let i = 0; i < newAttrs.length; i++) {
            const { name, value } = newAttrs[i];
            if (oldEl.getAttribute(name) !== value) oldEl.setAttribute(name, value);
        }
    }

    function patchNode(oldNode, newNode) {
        syncAttributes(oldNode, newNode);
        const oldChildren = Array.from(oldNode.childNodes);
        const newChildren = Array.from(newNode.childNodes);
        const max = Math.max(oldChildren.length, newChildren.length);
        for (let i = 0; i < max; i++) {
            const oc = oldChildren[i];
            const nc = newChildren[i];
            if (nc === undefined) {
                oldNode.removeChild(oc);
                continue;
            }
            if (oc === undefined) {
                oldNode.appendChild(nc.cloneNode(true));
                continue;
            }
            if (oc.nodeType !== nc.nodeType || oc.nodeName !== nc.nodeName) {
                oldNode.replaceChild(nc.cloneNode(true), oc);
                continue;
            }
            if (nc.nodeType === Node.TEXT_NODE) {
                if (oc.textContent !== nc.textContent) oc.textContent = nc.textContent;
            } else if (nc.nodeType === Node.ELEMENT_NODE) {
                patchNode(oc, nc);
            }
        }
    }

    function renderNow() {
        const container = document.getElementById('driverList');
        if (!container) return;

        const order = state.standingsOrder.length
            ? state.standingsOrder
            : Object.keys(state.drivers);

        if (!order.length) {
            container.innerHTML = '<div class="loading-message">Waiting for data...</div>';
            return;
        }

        container.classList.add(`standings-${SESSION_TYPE}`);

        const headerEl = typeof container.querySelector === 'function'
            ? container.querySelector(':scope > .driver-header')
            : null;
        const rowEls = typeof container.querySelectorAll === 'function'
            ? Array.from(container.querySelectorAll(':scope > .driver-row'))
            : [];

        const sameOrder = !!headerEl
            && rowEls.length === order.length
            && rowEls.every((el, i) => el.getAttribute('data-driver') === order[i]);

        if (!sameOrder) {
            const prevRects = window.PositionSwap
                ? window.PositionSwap.captureRects(container, '.driver-row', 'data-driver')
                : [];
            container.innerHTML = buildHeader() +
                order.map((num, i) => buildRow(num, i)).join('');
            if (window.PositionSwap) {
                const moves = window.PositionSwap.play(
                    container, '.driver-row', 'data-driver', prevRects, { moveMs: MOVE_MS });
                _swapUntil = window.PositionSwap.swapUntil(moves, MOVE_MS, Date.now());
            }
        } else {
            patchElement(headerEl, buildHeader());
            for (let i = 0; i < order.length; i++) {
                patchElement(rowEls[i], buildRow(order[i], i));
            }
        }

        _setupTooltip(container);
        _updateTooltip();
    }

})();
