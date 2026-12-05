

(function() {
    const messageBus = F1Unleashed.messageBus;
    const _ST = (F1Unleashed.config && F1Unleashed.config.sessionType) || '';
    const IS_RACE = _ST === 'race' || _ST === 'sprint';
    const CHANNELS = {
        speed:         { idx: 1, label: 'Speed (km/h)', min: 0, max: 360 },
        rpm:           { idx: 2, label: 'RPM',          min: 5500, max: 13500 },
        gear:          { idx: 3, label: 'Gear',          min: 0, max: 9 },
        throttleBrake: { idx: -1, label: 'Thr/Brk',     min: 0, max: 100 },
    };

    const state = {
        drivers: {},
        activeChannel: 'speed',
        mode: 'live',

        lastLaps: {},
        bestLaps: {},
        selectionLaps: {},

        pendingSelection: new Set(),
        pendingLast: new Set(),
        pendingBest: new Set(),
        lastSeenLastLap: {},
        liveSamples: {},
        liveGauges: {},
        liveDp: {},
        liveFix: {},
        liveHold: {},
        fadeTraces: {},
        calibrated: false,
        liveLap: {},
        lapStartMs: {},
        dashInfo: {},
        driverStatus: {},
        lapTimes: {},
        lapCls: {},
        bestLapNum: {},
        lapSegments: {},
        eliminated: new Set(),
        qualifyingPart: 0,
        activePart: 0,
        lapNoData: {},
        telemetryLaps: {},
        hiddenDrivers: new Set(),
        view: 'dashboard',
        dashSlots: [null, null],
        canvas: null,
        ctx: null,
        renderPending: false,
        lapListScrollLeft: 0,

        raceStarted: false,
        corners: [],
        sectorRanges: [],

        xMin: 0,
        xMax: 100,
    };

    function pctToX(pct, leftMargin, plotW) {
        const span = state.xMax - state.xMin;
        if (span <= 0) return leftMargin;
        return leftMargin + ((pct - state.xMin) / span) * plotW;
    }
    function xToPct(xPx, leftMargin, plotW) {
        const span = state.xMax - state.xMin;
        return state.xMin + ((xPx - leftMargin) / plotW) * span;
    }

    function currentLaps() {
        if (state.mode === 'last') return state.lastLaps;
        if (state.mode === 'best') return state.bestLaps;
        if (state.mode === 'selection') return state.selectionLaps;
        return {};
    }

    function canvasFont(px, bold) {
        if (typeof getComputedStyle !== 'function') return px + 'px monospace';
        const cs = getComputedStyle(document.documentElement);
        const family = cs.getPropertyValue('--font-mono').trim();
        const weight = cs.getPropertyValue(bold ? '--fw-bold' : '--fw-normal').trim();
        return weight + ' ' + px + 'px ' + family;
    }

    function scheduleRender() {
        if (_telPlaying && (state.view === 'dashboard' || state.mode === 'live')) return;
        if (state.renderPending) return;
        state.renderPending = true;
        requestAnimationFrame(() => {
            state.renderPending = false;
            if (state.view === 'dashboard') renderDashboard(); else renderChart();
        });
    }

    const TEL_LAG_MS = 500;
    let _telPlaying = false;

    let _telClockAnchorWallMs = null, _telClockAnchorVal = null;

    function telRenderNowMs() {
        const ct = messageBus.clockTime, st = messageBus.startTime;
        if (!ct || !st) return null;
        const ctMs = ct.getTime();
        if (ctMs !== _telClockAnchorVal) {
            _telClockAnchorVal = ctMs;
            _telClockAnchorWallMs = performance.now();
        }
        let extrapolated = ctMs;
        if (messageBus.isPlaying) {
            extrapolated += (performance.now() - _telClockAnchorWallMs) * (messageBus.speed || 1);
        }
        return (extrapolated - st.getTime()) - TEL_LAG_MS;
    }

    function liveViewAt(samples, t) {
        const last = samples[samples.length - 1];
        if (t == null || last[6] == null || t >= last[6]) return { trace: samples, marker: last };
        if (t <= samples[0][6]) return { trace: [samples[0]], marker: samples[0] };
        let i = samples.length - 1;
        while (i > 0 && samples[i][6] > t) i--;
        const a = samples[i], b = samples[i + 1];
        const f = (t - a[6]) / (b[6] - a[6]);
        const m = a.slice();
        for (let k = 0; k < 6; k++) if (k !== 3) m[k] = a[k] + (b[k] - a[k]) * f;
        m[6] = t;
        return { trace: samples.slice(0, i + 1).concat([m]), marker: m };
    }

    const FADE_HOLD_MS = 1000, FADE_OUT_MS = 1000;

    function fadeAlpha(fade) {
        return Math.min(1, (FADE_HOLD_MS + FADE_OUT_MS - (performance.now() - fade.at)) / FADE_OUT_MS);
    }

    function pruneFades() {
        const nums = Object.keys(state.fadeTraces);
        for (const num of nums) if (fadeAlpha(state.fadeTraces[num]) <= 0) delete state.fadeTraces[num];
        return nums.length > 0;
    }

    function drawFading(ctx, num, draw) {
        const fade = state.fadeTraces[num];
        const alpha = fade ? fadeAlpha(fade) : 0;
        if (alpha <= 0) return;
        ctx.save();
        ctx.globalAlpha = alpha;
        draw(fade.samples);
        ctx.restore();
    }

    function animateLive() {
        const fading = pruneFades();
        if (_telPlaying || fading) {
            if (state.view === 'dashboard') renderDashboard();
            else if (state.mode === 'live') renderChart();
        }
        requestAnimationFrame(animateLive);
    }
    requestAnimationFrame(animateLive);

    messageBus.on('playback:status', (data) => {
        if (data) { _telPlaying = !!data.isPlaying; scheduleRender(); }
    });

    const D_A0 = 215, D_A1 = 360, D_B0 = 0, D_B1 = 145;

    const D_SPAN = (D_A1 - D_A0) + (D_B1 - D_B0), D_VMAX = 360, D_CELL = 34;
    let _dashPanels = [], _dashBuilt = false, _dashSelBar = null, _dashMidInfo = [], _dashMapCv = null, _dashRace = null;

    let _autoOn = true, _autoPair = [], _autoBtn = null;
    const autoNorm = p => { const s = (p || []).filter(Boolean).map(String).slice(0, 2); return [s[0] || null, s[1] || null]; };

    const dPt = (cx, cy, r, d) => { const t = d * Math.PI / 180; return [cx + r * Math.sin(t), cy - r * Math.cos(t)]; };
    function dArc(cx, cy, r, d0, d1) {
        const [x0, y0] = dPt(cx, cy, r, d0), [x1, y1] = dPt(cx, cy, r, d1);
        const large = Math.abs(d1 - d0) > 180 ? 1 : 0, sweep = d1 > d0 ? 1 : 0;
        return `M${x0.toFixed(2)} ${y0.toFixed(2)} A${r} ${r} 0 ${large} ${sweep} ${x1.toFixed(2)} ${y1.toFixed(2)}`;
    }
    function dashInk(hex) {
        const c = (hex || '').replace('#', ''); if (c.length < 6) return '#fff';
        const l = parseInt(c.slice(0, 2), 16) * .299 + parseInt(c.slice(2, 4), 16) * .587 + parseInt(c.slice(4, 6), 16) * .114;

        return l > 128 ? '#0b0d10' : '#fff';
    }

    function dashToggle(num) {
        if (_autoOn) { _autoOn = false; syncAutoBtn(); }
        num = String(num);
        if (!state.drivers[num]) return;
        let sel = state.dashSlots.filter(Boolean);
        const at = sel.indexOf(num);
        if (at >= 0) sel.splice(at, 1);
        else sel.push(num);
        sel = sel.slice(-2);
        state.dashSlots = [sel[0] || null, sel[1] || null];
        if (_dashBuilt) { paintDashSlot(0); paintDashSlot(1); paintDashSelector(); }
    }

    function applyAuto(pair) {
        const s = autoNorm(pair);
        state.dashSlots = s;
        if (_dashBuilt) { paintDashSlot(0); paintDashSlot(1); paintDashSelector(); }
    }

    function autoTick() {
        if (!_autoOn) return;
        const want = autoNorm(_autoPair);
        if (want[0] === state.dashSlots[0] && want[1] === state.dashSlots[1]) return;
        applyAuto(want);
    }
    function syncAutoBtn() { if (_autoBtn) _autoBtn.classList.toggle('on', _autoOn); }
    function toggleAuto() {
        _autoOn = !_autoOn; syncAutoBtn();
        if (_autoOn) autoTick();
    }

    function buildDashboard() {
        const cont = document.getElementById('dashboardContainer');
        if (!cont) return;
        cont.innerHTML = ''; _dashPanels = [];

        _dashSelBar = document.createElement('div'); _dashSelBar.className = 'dash-selbar';
        cont.appendChild(_dashSelBar);

        const panels = document.createElement('div'); panels.className = 'dash-panels';
        cont.appendChild(panels);
        let ticks = '';
        for (const s of [60, 120, 180, 240, 300, 360]) {
            let d = D_A0 + D_SPAN * (s / D_VMAX); if (d > 360) d -= 360;
            const [tx, ty] = dPt(120, 120, 118, d);
            ticks += `<text class="dash-tick" x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle" dominant-baseline="middle">${s}</text>`;
        }
        const mkPanel = (idx) => {
            const el = document.createElement('div'); el.className = 'dash-panel';
            el.innerHTML = `
                <div class="dash-gauge">
                    <svg viewBox="0 0 240 240" aria-hidden="true">
                        <path class="dash-track" stroke-width="12" d="${dArc(120,120,105,D_A0,D_A1)} ${dArc(120,120,105,D_B0,D_B1)}"/>
                        <path class="dash-track" stroke-width="16" d="${dArc(120,120,84,D_A0,D_A1)}"/>
                        <path class="dash-track" stroke-width="16" d="${dArc(120,120,84,D_B0,D_B1)}"/>
                        <path class="dash-fill d-spd" stroke="var(--c-blue)"  stroke-width="12" d=""/>
                        <path class="dash-fill d-thr" stroke="var(--c-green)" stroke-width="16" d=""/>
                        <path class="dash-fill d-brk" stroke="var(--c-red)"   stroke-width="16" d=""/>
                        ${ticks}
                    </svg>
                    <div class="dash-readout">
                        <div class="dash-speed d-v">0</div>
                        <div class="dash-kmh">KM/H</div>
                        <div class="dash-tape"><div class="dash-tape-mark"></div><div class="dash-tape-row d-tape"></div></div>
                    </div>
                </div>
                <div class="dash-tla d-tla"></div>`;
            const row = el.querySelector('.d-tape');

            for (const gv of [-1, 0, 1, 2, 3, 4, 5, 6, 7, 8]) {
                const c = document.createElement('div'); c.className = 'dash-tape-cell';
                c.textContent = gv === -1 ? 'R' : gv === 0 ? 'N' : gv; c.dataset.g = gv; row.appendChild(c);
            }
            const p = {
                el, spd: el.querySelector('.d-spd'), thr: el.querySelector('.d-thr'), brk: el.querySelector('.d-brk'),
                v: el.querySelector('.d-v'), tapeRow: row, cells: row.querySelectorAll('.dash-tape-cell'),
                tla: el.querySelector('.d-tla'),
            };
            return p;
        };
        const p0 = mkPanel(0); panels.appendChild(p0.el); _dashPanels.push(p0);

        const mid = document.createElement('div'); mid.className = 'dash-mid';
        if (IS_RACE) {

            mid.innerHTML = `
                <div class="dm-map dm-map-race"></div>
                <div class="dm-race">
                    <div class="dr-tla" data-side="0"></div>
                    <div></div>
                    <div class="dr-tla" data-side="1"></div>
                    <div class="dr-pos" data-side="0"></div>
                    <div class="dr-gap"></div>
                    <div class="dr-pos" data-side="1"></div>
                    <div class="dr-status" data-side="0"></div>
                    <div></div>
                    <div class="dr-status" data-side="1"></div>
                </div>`;
            _dashRace = {
                map: mid.querySelector('.dm-map'),
                gap: mid.querySelector('.dr-gap'),
                sides: [0, 1].map(i => ({
                    tla: mid.querySelector(`.dr-tla[data-side="${i}"]`),
                    pos: mid.querySelector(`.dr-pos[data-side="${i}"]`),
                    status: mid.querySelector(`.dr-status[data-side="${i}"]`),
                })),
            };
            _dashMapCv = null; _dashMidInfo = [];
            if (F1Unleashed.tiles.trackMap && F1Unleashed.tiles.trackMap.mountMini) F1Unleashed.tiles.trackMap.mountMini(_dashRace.map);
        } else {
            const infoHtml = (slot) => `<div class="dm-info" data-slot="${slot}">` +
                `<div class="dm-flag"></div>` +
                `<div class="dm-topline"><span class="dm-tla"></span><span class="dm-watch">-:--.-</span></div>` +
                `<div class="dm-label"></div>` +
                `<div class="dm-delta"></div>` +
                `<div class="dm-pos"></div></div>`;
            mid.innerHTML = `
                <div class="dm-map"><canvas class="dm-map-cv"></canvas></div>
                ${infoHtml(0)}${infoHtml(1)}`;
            _dashMapCv = mid.querySelector('.dm-map-cv');
            _dashMidInfo = [...mid.querySelectorAll('.dm-info')].map(el => ({
                el, flag: el.querySelector('.dm-flag'), tla: el.querySelector('.dm-tla'), watch: el.querySelector('.dm-watch'),
                label: el.querySelector('.dm-label'), delta: el.querySelector('.dm-delta'), pos: el.querySelector('.dm-pos'),
            }));
        }
        panels.appendChild(mid);
        const p1 = mkPanel(1); panels.appendChild(p1.el); _dashPanels.push(p1);
        _dashBuilt = true;
        refreshDashDrivers();
    }

    function paintDashSelector() {
        if (!_dashSelBar) return;
        const order = _dashOrder.length ? _dashOrder : getSortedDrivers().map(d => d.num);
        const prevRects = window.PositionSwap
            ? window.PositionSwap.captureRects(_dashSelBar, '.dash-selcell', 'data-driver')
            : [];
        _dashSelBar.innerHTML = '';
        order.forEach(num => {
            const d = state.drivers[num]; if (!d) return;
            const cell = document.createElement('div'); cell.className = 'dash-selcell';
            cell.dataset.driver = num;
            const b = document.createElement('button'); b.className = 'dash-selbtn'; b.dataset.num = num;
            b.textContent = d.tla || num;

            b.style.setProperty('--team', d.color || '#888');
            b.style.setProperty('--ink', dashInk(d.color));
            if (state.dashSlots.includes(num)) b.classList.add('sel');
            b.addEventListener('click', () => dashToggle(num));
            cell.appendChild(b);
            _dashSelBar.appendChild(cell);
        });
        if (window.PositionSwap) {
            window.PositionSwap.play(_dashSelBar, '.dash-selcell', 'data-driver', prevRects, { axis: 'x' });
        }
    }

    function refreshDashDrivers() {
        if (!_dashBuilt) return;
        paintDashSelector();
        paintDashSlot(0); paintDashSlot(1);
    }

    function paintDashSlot(i) {
        const p = _dashPanels[i]; if (!p) return;
        const num = state.dashSlots[i], d = num && state.drivers[num];
        p.el.dataset.driver = num || '';
        p.el.classList.toggle('empty', !d);
        p.tla.style.background = d ? d.color : 'transparent';
        p.tla.style.color = d ? dashInk(d.color) : '';
        p.tla.textContent = d ? d.tla : '---';
    }

    function maybeSwapDashPanels() {
        if (!_dashBuilt || !state.dashSlots[0] || !state.dashSlots[1]) return;
        const i0 = _dashOrder.indexOf(state.dashSlots[0]);
        const i1 = _dashOrder.indexOf(state.dashSlots[1]);
        if (i0 === -1 || i1 === -1 || i0 <= i1) return;
        const panelsEl = _dashPanels[0] && _dashPanels[0].el.parentElement;
        const prevRects = (window.PositionSwap && panelsEl)
            ? window.PositionSwap.captureRects(panelsEl, '.dash-panel', 'data-driver') : [];
        state.dashSlots = [state.dashSlots[1], state.dashSlots[0]];
        paintDashSlot(0); paintDashSlot(1);
        if (window.PositionSwap && panelsEl) {
            window.PositionSwap.play(panelsEl, '.dash-panel', 'data-driver', prevRects, { axis: 'x' });
        }
    }

    function renderDashboard() {
        if (!_dashBuilt) return;
        autoTick();
        const t = telRenderNowMs();
        _dashPanels.forEach((p, i) => {
            const num = state.dashSlots[i];
            const samples = num && state.liveGauges[num];
            let spd = 0, thr = 0, brk = 0, gear = 1;
            if (samples && samples.length && !liveTraceSuppressed(num)) {
                const m = liveViewAt(samples, t).marker;
                spd = m[1] || 0; gear = m[3] == null ? 1 : m[3];
                thr = Math.max(0, Math.min(1, (m[4] || 0) / 100));
                brk = Math.max(0, Math.min(1, (m[5] || 0) / 100));
            }
            p.thr.setAttribute('d', dArc(120, 120, 84, D_A0, D_A0 + (D_A1 - D_A0) * thr));
            p.brk.setAttribute('d', dArc(120, 120, 84, D_B1 - (D_B1 - D_B0) * brk, D_B1));
            p.spd.setAttribute('d', dArc(120, 120, 105, D_A0, D_A0 + D_SPAN * (Math.min(spd, D_VMAX) / D_VMAX)));
            p.v.textContent = Math.round(spd);
            const g = Math.max(-1, Math.min(8, Math.round(gear)));

            p.tapeRow.style.transform = `translateX(${50 - (g + 1.5) * D_CELL}%)`;
            p.cells.forEach(c => c.classList.toggle('cur', +c.dataset.g === g));
        });
        if (IS_RACE) {
            renderRaceInfo();
        } else {
            renderDashInfo(0); renderDashInfo(1);
            renderDashMap();
        }
    }

    function renderRaceInfo() {
        const R = _dashRace; if (!R) return;
        if (R.map) R.map.style.display = state.dashSlots.some(Boolean) ? '' : 'none';
        const infos = state.dashSlots.map(num => (num && state.dashInfo[num]) || null);
        R.sides.forEach((side, i) => {
            const num = state.dashSlots[i], di = infos[i];
            if (!num || !state.drivers[num] || !di) {
                side.tla.textContent = '';
                side.pos.textContent = ''; side.pos.className = 'dr-pos';
                side.status.innerHTML = ''; side.status.className = 'dr-status'; side._key = '';
                return;
            }
            side.tla.textContent = state.drivers[num].tla || num;
            side.pos.textContent = di.position == null ? '' : (typeof di.position === 'object' ? (di.position.text || '') : `P${di.position}`);
            side.pos.className = 'dr-pos';

            let key, html, cls;
            if (di.status === 'PIT') {
                key = 'PIT'; html = 'PIT'; cls = 'dr-status st-pit';
            } else if (di.tyreCompound) {
                const comp = String(di.tyreCompound).toLowerCase();
                key = `T${comp}${di.tyreNew ? 1 : 0}${di.tyreAge}`;
                html = `<img class="dr-tyre" src="/static/images/tyres/${comp}-${di.tyreNew ? 'new' : 'used'}.svg" alt="">` +
                       `<span class="dr-tyre-age">${di.tyreAge != null ? di.tyreAge : ''}</span>`;
                cls = 'dr-status st-tyre';
            } else { key = ''; html = ''; cls = 'dr-status'; }
            if (side._key !== key) {
                side.status.innerHTML = html; side.status.className = cls; side._key = key;
            }
        });

        let gapText = '', gapCls = 'dr-gap', chaser = null;
        if (state.dashSlots.every(Boolean) && infos.every(d => d && d.position != null)) {
            const pL = infos[0].position, pR = infos[1].position;
            chaser = pL >= pR ? state.dashSlots[0] : state.dashSlots[1];
            const ms = raceGapMs(Math.max(pL, pR), Math.min(pL, pR));
            if (ms != null) {

                gapText = (ms / 1000).toFixed(3);
                const col = (state.dashInfo[chaser] || {}).intColour;
                if (col) gapCls += ` c-${col}`;
            } else {
                gapText = ((state.dashInfo[chaser] || {}).intText || '—').replace(/^\+/, '');
            }
        }
        R.gap.textContent = gapText; R.gap.className = gapCls;
        const focus = chaser || state.dashSlots.filter(Boolean).slice(-1)[0] || null;
        if (F1Unleashed.tiles.trackMap && F1Unleashed.tiles.trackMap.setMiniFocus) F1Unleashed.tiles.trackMap.setMiniFocus(focus);
    }

    function raceGapMs(chaserPos, leaderPos) {
        const byPos = {};
        for (const n in state.dashInfo) {
            const di = state.dashInfo[n];
            if (di && di.position != null) byPos[di.position] = di.intMs;
        }
        let sum = 0;
        for (let p = leaderPos + 1; p <= chaserPos; p++) {
            const iv = byPos[p];
            if (iv == null) return null;
            sum += iv;
        }
        return sum;
    }

    function renderDashMap() {
        const cv = _dashMapCv; if (!cv) return;
        const dpr = window.devicePixelRatio || 1;
        const cw = cv.clientWidth, ch = cv.clientHeight;
        if (cw <= 0 || ch <= 0) return;
        if (cv.width !== Math.round(cw * dpr) || cv.height !== Math.round(ch * dpr)) {
            cv.width = Math.round(cw * dpr); cv.height = Math.round(ch * dpr);
        }
        const ctx = cv.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, cw, ch);
        const margin = { top: 8, right: 8, bottom: 8, left: 30 };
        const plotW = cw - margin.left - margin.right, plotH = ch - margin.top - margin.bottom;
        if (plotW <= 0 || plotH <= 0) return;
        const yMin = CHANNELS.speed.min, yMax = CHANNELS.speed.max, range = yMax - yMin || 1;

        const sMin = state.xMin, sMax = state.xMax;
        state.xMin = 0; state.xMax = 100;
        try {

            ctx.strokeStyle = 'rgba(255,255,255,0.08)'; ctx.lineWidth = 0.5;
            ctx.fillStyle = '#666'; ctx.font = canvasFont(9, false);
            ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
            for (let v = 0; v <= yMax; v += 60) {
                const y = margin.top + (1 - (v - yMin) / range) * plotH;
                ctx.beginPath(); ctx.moveTo(margin.left, y); ctx.lineTo(margin.left + plotW, y); ctx.stroke();
                ctx.fillText(v, margin.left - 3, y);
            }
            ctx.textBaseline = 'alphabetic';

            ctx.strokeStyle = 'rgba(255,255,255,0.18)'; ctx.lineWidth = 1;
            ctx.strokeRect(margin.left, margin.top, plotW, plotH);

            drawCornerMarkers(ctx, margin.left, margin.top, plotW, plotH);

            const teamOrder = {};
            for (const { num, teamOrder: to } of getSortedDrivers()) teamOrder[num] = to;
            for (const num of state.dashSlots) {
                if (!num) continue;
                const samples = state.liveSamples[num];
                if (!samples || !samples.length || liveTraceSuppressed(num)) continue;
                const d = state.drivers[num], color = d ? d.color : F1Unleashed.colors.defaultCar;
                const view = liveViewAt(samples, telRenderNowMs());
                drawFading(ctx, num, (old) => drawTrace(ctx, old, color, 'speed', margin, plotW, plotH, yMin, yMax, teamOrder[num] === 1));
                drawTrace(ctx, view.trace, color, 'speed', margin, plotW, plotH, yMin, yMax, teamOrder[num] === 1);
                drawMiniMarker(ctx, view.marker, color, d ? d.tla : num, margin, plotW, plotH, yMin, yMax);
            }
        } finally {
            state.xMin = sMin; state.xMax = sMax;
        }
    }

    function drawMiniMarker(ctx, sample, color, tla, margin, plotW, plotH, yMin, yMax) {
        if (!sample || sample[1] == null || sample[0] < 0 || sample[0] > 100) return;
        const x = pctToX(sample[0], margin.left, plotW);
        const y = margin.top + (1 - (sample[1] - yMin) / (yMax - yMin)) * plotH;
        ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2);
        ctx.fillStyle = color; ctx.fill();
        ctx.lineWidth = 1; ctx.strokeStyle = '#fff'; ctx.stroke();
        ctx.fillStyle = getContrastColor(color); ctx.font = canvasFont(7, true);
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(tla, x, y);
        ctx.textBaseline = 'alphabetic';
    }

    function fmtWatch(ms, dp) {
        dp = dp || 1;
        const t = Math.max(0, ms) / 1000, m = Math.floor(t / 60), s = t - m * 60;
        return `${m}:${s < 10 ? '0' : ''}${s.toFixed(dp)}`;
    }

    function renderDashInfo(i) {
        const info = _dashMidInfo[i]; if (!info) return;
        const num = state.dashSlots[i];
        const di = num && state.dashInfo[num];
        if (!num || !state.drivers[num] || !di) {
            info.el.classList.add('empty');
            info.flag.className = 'dm-flag';
            info.tla.textContent = '';
            info._run = null; info._fc = false;
            info.watch.textContent = '-:--.-'; info.watch.className = 'dm-watch';
            info.label.textContent = '';
            info.delta.textContent = ''; info.delta.className = 'dm-delta';
            info.pos.textContent = ''; info.pos.className = 'dm-pos';
            return;
        }
        info.el.classList.remove('empty');
        info.tla.textContent = state.drivers[num].tla || num;

        const forecasting = di.lapTimeLabel === 'FORECAST';

        const nowMs = telRenderNowMs();
        const eNow = (di.running && state.lapStartMs[num] != null && nowMs != null)
            ? (nowMs - state.lapStartMs[num]) : null;
        if (forecasting && eNow != null) {
            if (!info._fc) info._run = null;
            info._fc = true;

            info._run = (info._run != null && eNow < info._run - 1000) ? info._run : eNow;
            info.watch.textContent = fmtWatch(info._run, 1);
        } else {
            info._fc = false;
            if (di.lapTimeLabel === 'LAP TIME' && info._run != null) {
                info.watch.textContent = fmtWatch(info._run, 1);
            } else {
                info._run = null;
                info.watch.textContent = '-:--.-';
            }
        }
        info.watch.className = 'dm-watch';

        info.label.textContent = di.lapTimeLabel || '';

        if (di.lapTime) {
            info.delta.textContent = di.lapTime.ms != null ? fmtWatch(di.lapTime.ms, di.lapTime.dp || 1) : '-:--.-';
            info.delta.className = 'dm-delta' + (di.lapTime.colour ? ` c-${di.lapTime.colour}` : '');
        } else { info.delta.textContent = ''; info.delta.className = 'dm-delta'; }

        if (di.position) {
            info.pos.textContent = di.position.text;
            info.pos.className = 'dm-pos' + (di.position.colour ? ` c-${di.position.colour}` : '');
        } else { info.pos.textContent = ''; info.pos.className = 'dm-pos'; }
        info.flag.className = 'dm-flag' + (di.flag ? ` flag-${di.flag}` : '');
    }

    function setView(view) {
        state.view = view;
        document.querySelectorAll('#telemetryViewToggle .tile-btn').forEach(b => b.classList.toggle('active', b.dataset.view === view));
        const tile = document.getElementById('telemetryTile');
        if (view === 'dashboard') {
            if (!_dashBuilt) buildDashboard(); else refreshDashDrivers();
            tile.classList.add('dashboard-mode');
            renderDashboard();
        } else {
            tile.classList.remove('dashboard-mode');
            resizeCanvas(); renderChart();
            renderCornerLabels();
        }
    }

    let _dashOrder = [];
    messageBus.on('standings', (d) => {
        if (d && Array.isArray(d.drivers)) {
            _dashOrder = d.drivers.map(x => String(x.num));
            if (state.view === 'dashboard') paintDashSelector();
            renderDriverSelector();
            maybeSwapDashPanels();
        }
    });
    function dashSelect(nums) {
        const s = (nums || []).filter(Boolean).map(String).slice(0, 2);
        state.dashSlots = [s[0] || null, s[1] || null];
        setView('dashboard');
        if (_dashBuilt) refreshDashDrivers();
    }

    messageBus.on('dashAutoSelect', (pair) => { _autoPair = Array.isArray(pair) ? pair : []; autoTick(); });
    function dashFocus(num) { dashToggle(num); setView('dashboard'); }
    F1Unleashed.tiles.dashboard = { focus: dashFocus, select: dashSelect };

    function partNum(seg) {
        const m = String(seg || '').match(/(\d)\s*$/);
        return m ? parseInt(m[1]) : 0;
    }

    function koHidden(num) {
        return state.qualifyingPart >= 2 && state.eliminated.has(num);
    }

    function getSortedDrivers() {
        const teams = {};
        for (const [num, d] of Object.entries(state.drivers)) {
            const key = d.teamName || d.color || num;
            (teams[key] || (teams[key] = [])).push(num);
        }
        const groups = Object.entries(teams).map(([key, nums]) => {
            nums.sort((a, b) => parseInt(a) - parseInt(b));
            return { key, nums };
        });

        groups.sort((a, b) => parseInt(a.nums[0]) - parseInt(b.nums[0]));
        const result = [];
        for (const g of groups) {
            g.nums.forEach((num, i) => result.push({ num, teamOrder: i }));
        }
        return result;
    }

    function getContrastColor(hex) {
        const r = parseInt(hex.slice(1, 3), 16);
        const g = parseInt(hex.slice(3, 5), 16);
        const b = parseInt(hex.slice(5, 7), 16);
        return (0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.5 ? '#000' : '#fff';
    }

    function setupZoomInteractions() {
        if (!state.canvas) return;
        const LEFT = 45, RIGHT = 10;
        const plotW = () => state.canvas.clientWidth - LEFT - RIGHT;

        state.canvas.addEventListener('wheel', (e) => {
            e.preventDefault();
            const rect = state.canvas.getBoundingClientRect();
            const cursorX = e.clientX - rect.left;
            const pw = plotW();
            if (pw <= 0) return;
            const cursorPct = xToPct(cursorX, LEFT, pw);
            const scale = e.deltaY > 0 ? 1.25 : 0.8;
            let newSpan = (state.xMax - state.xMin) * scale;
            newSpan = Math.max(2, Math.min(100, newSpan));

            let newMin = cursorPct - ((cursorX - LEFT) / pw) * newSpan;
            let newMax = newMin + newSpan;
            if (newMin < 0)   { newMax -= newMin; newMin = 0; }
            if (newMax > 100) { newMin -= (newMax - 100); newMax = 100; }
            state.xMin = Math.max(0, newMin);
            state.xMax = Math.min(100, newMax);
            scheduleRender();
            renderCornerLabels();
        }, { passive: false });

        let dragging = false, dragStartX = 0, dragStartMin = 0, dragStartMax = 0;
        state.canvas.addEventListener('mousedown', (e) => {

            if (state.xMax - state.xMin >= 99.9) return;
            dragging = true;
            dragStartX = e.clientX;
            dragStartMin = state.xMin;
            dragStartMax = state.xMax;
            state.canvas.style.cursor = 'grabbing';
        });
        window.addEventListener('mousemove', (e) => {
            if (!dragging) return;
            const pw = plotW();
            if (pw <= 0) return;
            const span = dragStartMax - dragStartMin;
            const deltaPct = -((e.clientX - dragStartX) / pw) * span;
            let newMin = dragStartMin + deltaPct;
            let newMax = dragStartMax + deltaPct;
            if (newMin < 0)   { newMax -= newMin; newMin = 0; }
            if (newMax > 100) { newMin -= (newMax - 100); newMax = 100; }
            state.xMin = newMin;
            state.xMax = newMax;
            scheduleRender();
            renderCornerLabels();
        });
        window.addEventListener('mouseup', () => {
            dragging = false;
            if (state.canvas) state.canvas.style.cursor = '';
        });
        state.canvas.addEventListener('dblclick', () => {
            state.xMin = 0;
            state.xMax = 100;
            scheduleRender();
            renderCornerLabels();
        });
    }

    function init() {
        state.canvas = document.getElementById('telemetryCanvas');
        if (!state.canvas) return;
        state.ctx = state.canvas.getContext('2d');

        document.querySelectorAll('.telemetry-channel').forEach(btn => {
            btn.addEventListener('click', () => {
                document.querySelectorAll('.telemetry-channel').forEach(b => b.classList.remove('active'));
                btn.classList.add('active');
                state.activeChannel = btn.dataset.channel;
                resizeCanvas();
                renderChart();
            });
        });

        document.querySelectorAll('.telemetry-mode').forEach(btn => {
            btn.addEventListener('click', () => setMode(btn.dataset.mode));
        });

        document.querySelectorAll('#telemetryViewToggle .tile-btn').forEach(btn => {
            btn.addEventListener('click', () => setView(btn.dataset.view));
        });

        _autoBtn = document.getElementById('dashAutoToggle');
        if (_autoBtn) { _autoBtn.addEventListener('click', toggleAuto); syncAutoBtn(); }

        document.addEventListener('click', (e) => {
            const btn = e.target.closest('[data-action="all"]');
            if (!btn) return;
            if (!btn.classList.contains('telemetry-driver-toggle-all')) return;
            const willShowAll = state.hiddenDrivers.size > 0;
            if (willShowAll) state.hiddenDrivers.clear();
            else state.hiddenDrivers = new Set(Object.keys(state.drivers));
            if (willShowAll && (state.mode === 'last' || state.mode === 'best')) {
                fetchLapsForVisibleDrivers(state.mode);
            }
            renderDriverSelector();
            scheduleRender();
        });

        setupZoomInteractions();

        resizeCanvas();
        renderChart();
        renderCornerLabels();
        renderPartTabs();
        setView('dashboard');
        window.addEventListener('resize', () => {
            resizeCanvas();
            renderChart();
            renderCornerLabels();
        });
    }

    function setMode(mode) {
        state.mode = mode;
        document.querySelectorAll('.telemetry-mode').forEach(b => {
            b.classList.toggle('active', b.dataset.mode === mode);
        });

        if (mode === 'last') { state.lastLaps = {}; fetchLapsForVisibleDrivers('last'); }
        else if (mode === 'best') { state.bestLaps = {}; fetchLapsForVisibleDrivers('best'); }
        updateDriverBar();
        scheduleRender();
    }

    function fetchLapsForVisibleDrivers(mode) {
        const cmd = mode === 'last' ? 'getLastLapTelemetry' : 'getBestLapTelemetry';
        const pend = mode === 'last' ? state.pendingLast : state.pendingBest;
        for (const num of Object.keys(state.drivers)) {
            if (state.hiddenDrivers.has(num)) continue;
            if (koHidden(num)) continue;
            pend.add(num);
            messageBus.send({ cmd, driver: num });
        }
    }

    function countDriversToStack() {

        let n = 0;
        for (const num of Object.keys(state.drivers)) {
            if (state.hiddenDrivers.has(num)) continue;
            const hasLive = state.mode === 'live' && state.liveSamples[num] && state.liveSamples[num].length;
            const hasSelected = state.mode !== 'live' &&
                Object.values(currentLaps()).some(l => l.driver === num);
            if (hasLive || hasSelected) n++;
        }
        return n;
    }

    function resizeCanvas() {
        if (!state.canvas) return;
        const wrapper = state.canvas.parentElement;
        const scroller = wrapper && wrapper.parentElement;
        if (!scroller) return;
        const dpr = window.devicePixelRatio || 1;
        const cssW = scroller.clientWidth;
        let cssH = scroller.clientHeight;

        if (state.activeChannel === 'throttleBrake') {
            const n = countDriversToStack();
            const bandUnit = cssH * 0.22;
            if (n > 4) cssH = Math.max(cssH, Math.ceil(n * bandUnit));
        }

        const targetW = Math.round(cssW * dpr);
        const targetH = Math.round(cssH * dpr);
        if (state.canvas.width !== targetW || state.canvas.height !== targetH) {
            state.canvas.width = targetW;
            state.canvas.height = targetH;
            state.canvas.style.width = cssW + 'px';
            state.canvas.style.height = cssH + 'px';
            if (state.ctx) state.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
    }

    function toggleLap(driverNum, lapIndex) {

        if (state.mode !== 'selection') setMode('selection');
        const key = `${driverNum}:${lapIndex}`;
        if (state.selectionLaps[key]) {
            delete state.selectionLaps[key];
            renderChart();
            updateDriverBar();
            renderDriverSelector();
        } else {
            state.hiddenDrivers.delete(driverNum);
            state.pendingSelection.add(key);
            messageBus.send({ cmd: 'getLapTelemetry', driver: driverNum, lap: lapIndex });
            renderDriverSelector();
        }
    }

    F1Unleashed.dev.telemetryToggleLap = toggleLap;

    function toLegacyLapSamples(rows) {
        if (!Array.isArray(rows)) return rows;
        return rows.map((r) => Array.isArray(r) ? [r[3], r[4], r[5], r[6], r[7], r[8]] : r);
    }

    function handleLapTelemetry(topic, data) {
        const parts = topic.split(':');
        if (parts.length < 3) return;
        const driverNum = parts[1];
        const lap = parseInt(parts[2]);
        const key = `${driverNum}:${lap}`;

        const driver = state.drivers[driverNum];
        const color = driver ? driver.color : (F1Unleashed.colors.team[driverNum] || F1Unleashed.colors.defaultCar);

        if (Array.isArray(data) && data.length === 0) {
            if (!state.lapNoData[driverNum]) state.lapNoData[driverNum] = new Set();
            state.lapNoData[driverNum].add(lap);
        }

        if (!isNaN(lap) && Array.isArray(data) && data.length > 0) {
            const set = state.telemetryLaps[driverNum] || (state.telemetryLaps[driverNum] = new Set());
            if (!set.has(lap)) { set.add(lap); renderDriverSelector(); }
        }

        const lapTime = (state.lapTimes[driverNum] || {})[lap] || '';
        const obj = {
            driver: driverNum,
            lap: lap,
            samples: toLegacyLapSamples(data),
            color: color,
            tla: driver ? driver.tla : driverNum,
            lapTime: lapTime,
        };

        let used = false;
        if (state.pendingSelection.has(key)) {
            state.pendingSelection.delete(key);
            state.selectionLaps[key] = obj;
            used = true;
        }
        if (state.pendingLast.has(driverNum)) {
            state.pendingLast.delete(driverNum);
            for (const k of Object.keys(state.lastLaps)) {
                if (state.lastLaps[k].driver === driverNum) delete state.lastLaps[k];
            }
            state.lastLaps[key] = obj;
            used = true;
        }
        if (state.pendingBest.has(driverNum)) {
            state.pendingBest.delete(driverNum);
            for (const k of Object.keys(state.bestLaps)) {
                if (state.bestLaps[k].driver === driverNum) delete state.bestLaps[k];
            }
            state.bestLaps[key] = obj;
            used = true;
        }
        if (!used) return;

        renderChart();
        updateDriverBar();
        renderDriverSelector();
    }

    function handleLivePosition(num, data) {
        state.calibrated = true;
        const valid = data && data.valid !== false;
        const fix = state.liveFix[num];
        if (valid && Number.isFinite(data.dp)) {
            const seen = state.liveGauges[num];
            const speed = seen && seen.length ? seen[seen.length - 1][1] : null;
            state.liveDp[num] = data.dp;
            state.liveFix[num] = { dp: data.dp, ms: data.offsetMs, speed, offBand: false };
        } else if (valid && (Number.isFinite(data.mdp) || data.far) && fix) {
            state.liveDp[num] = fix.dp;
            fix.offBand = true;
        } else {
            delete state.liveDp[num];
        }
    }

    let _lengthMeta = null, _lengthM = null;

    function trackLengthM() {
        const map = F1Unleashed.tiles.trackMap;
        const meta = map && map.getTrackMetadata ? map.getTrackMetadata() : null;
        if (meta !== _lengthMeta) {
            _lengthMeta = meta;
            const total = centrelineTotalLength(meta);
            _lengthM = total && meta.svg_to_meters ? total * meta.svg_to_meters : null;
        }
        return _lengthM;
    }

    function advanceBySpeed(fix, speed, offsetMs) {
        const length = trackLengthM();
        if (offsetMs > fix.ms) {
            const mean = ((fix.speed == null ? speed : fix.speed) + speed) / 2 / 3.6;
            if (length) fix.dp += mean * (offsetMs - fix.ms) / 1000 / length * 100;
            fix.ms = offsetMs;
        }
        fix.speed = speed;
    }

    function pushCapped(map, num, sample) {
        if (!map[num]) map[num] = [];
        map[num].push(sample);
        if (map[num].length > 500) map[num] = map[num].slice(-400);
    }

    function handleLiveTelemetry(num, data, offsetMs) {
        if (!data || typeof data !== 'object' || data.valid !== true) return;

        const seen = state.liveGauges[num];
        if (seen && seen.length && offsetMs <= seen[seen.length - 1][6]) return;

        const row = [
            null,
            data.speed || 0,
            data.rpm || 0,
            data.gear || 0,
            data.throttle || 0,
            data.brake || 0,
            offsetMs,
        ];
        pushCapped(state.liveGauges, num, row);

        const fix = state.liveFix[num];
        if (fix) advanceBySpeed(fix, row[1], offsetMs);

        let dp = state.liveDp[num];
        if (dp != null) {
            const trace = state.liveSamples[num];
            const prev = trace && trace.length ? trace[trace.length - 1][0] : null;
            const offBand = !!(fix && fix.offBand);
            if (offBand) {
                dp = fix.dp % 100;
                state.liveHold[num] = true;
            }
            const behind = prev == null ? 0 : ((prev - dp + 150) % 100) - 50;
            if (state.liveHold[num] && behind > 0) dp = prev;
            else if (!offBand) delete state.liveHold[num];
            if (prev != null && prev > 90 && dp < 10) {
                state.fadeTraces[num] = { samples: trace, at: performance.now() };
                state.liveSamples[num] = [];
                state.lapStartMs[num] = offsetMs;
            }
            pushCapped(state.liveSamples, num, [dp].concat(row.slice(1)));
        }
        scheduleRender();
    }

    function handleDriverStatus(num, status) {
        state.driverStatus[num] = status;

        if (status === 'RET' || status === 'STOP') {
            state.liveSamples[num] = [];
            state.liveGauges[num] = [];
            delete state.liveDp[num];
            delete state.liveFix[num];
            delete state.liveHold[num];
            delete state.fadeTraces[num];
        }
        scheduleRender();
    }

    function renderChart() {
        resizeCanvas();
        const ctx = state.ctx;
        const canvas = state.canvas;
        if (!ctx || !canvas) return;

        const dpr = window.devicePixelRatio || 1;
        const w = canvas.width / dpr;
        const h = canvas.height / dpr;

        ctx.clearRect(0, 0, w, h);

        const channel = state.activeChannel;
        if (channel === 'throttleBrake') {
            renderStackedThrottleBrake(ctx, w, h);
        } else {
            renderSingle(ctx, w, h, channel);
        }
    }

    function liveTraceSuppressed(num) {
        const s = state.driverStatus[num];
        if (s === 'RET' || s === 'STOP') return true;
        const sType = (F1Unleashed.config && F1Unleashed.config.sessionType) || '';
        const isRaceLike = (sType === 'race' || sType === 'sprint');
        if (!isRaceLike && (s === 'OUT' || s === 'PIT')) return true;
        return false;
    }

    function renderSingle(ctx, w, h, channel) {
        const margin = { top: 10, right: 10, bottom: 4, left: 45 };
        const plotW = w - margin.left - margin.right;
        const plotH = h - margin.top - margin.bottom;
        if (plotW <= 0 || plotH <= 0) return;

        const chInfo = CHANNELS[channel];
        const yMin = chInfo.min;
        const yMax = chInfo.max;

        drawGrid(ctx, margin, plotW, plotH, yMin, yMax, h, channel === 'speed' ? 60 : (yMax - yMin) / 5);

        if (state.mode === 'live') drawYellowSectors(ctx, margin, plotW, plotH);

        const teamOrder = {};
        for (const { num, teamOrder: to } of getSortedDrivers()) teamOrder[num] = to;

        if (state.mode !== 'live') {
            for (const lap of Object.values(currentLaps())) {
                if (state.hiddenDrivers.has(lap.driver)) continue;
                if (!lap.samples || !lap.samples.length) continue;

                const dashed = teamOrder[lap.driver] === 1;
                drawTrace(ctx, lap.samples, lap.color, channel, margin, plotW, plotH, yMin, yMax, dashed);
            }
        } else {
            for (const [num, samples] of Object.entries(state.liveSamples)) {
                if (state.hiddenDrivers.has(num)) continue;
                if (!samples.length) continue;

                if (liveTraceSuppressed(num)) continue;
                const driver = state.drivers[num];
                const color = driver ? driver.color : F1Unleashed.colors.defaultCar;
                const tla = driver ? driver.tla : num;
                const dashed = teamOrder[num] === 1;
                const view = liveViewAt(samples, telRenderNowMs());
                drawFading(ctx, num, (old) => drawTrace(ctx, old, color, channel, margin, plotW, plotH, yMin, yMax, dashed));
                drawTrace(ctx, view.trace, color, channel, margin, plotW, plotH, yMin, yMax, dashed);
                drawMarker(ctx, view.marker, color, tla,
                    channel, margin, plotW, plotH, yMin, yMax);
            }
        }
    }

    function drawGrid(ctx, margin, plotW, plotH, yMin, yMax, h, yStep) {
        const range = yMax - yMin || 1;
        yStep = yStep || range / 5;

        ctx.strokeStyle = 'rgba(255,255,255,0.08)';
        ctx.lineWidth = 0.5;
        for (let v = yMin; v <= yMax + 1e-6; v += yStep) {
            const y = margin.top + (1 - (v - yMin) / range) * plotH;
            ctx.beginPath();
            ctx.moveTo(margin.left, y);
            ctx.lineTo(margin.left + plotW, y);
            ctx.stroke();
        }
        ctx.fillStyle = '#666';
        ctx.font = canvasFont(10, false);
        ctx.textAlign = 'right';
        for (let v = yMin; v <= yMax + 1e-6; v += yStep) {
            const y = margin.top + (1 - (v - yMin) / range) * plotH;
            ctx.fillText(Math.round(v), margin.left - 4, y + 3);
        }

        drawCornerMarkers(ctx, margin.left, margin.top, plotW, plotH);
    }

    function drawCornerMarkers(ctx, left, top, plotW, plotH) {
        if (!state.corners || state.corners.length === 0) return;
        ctx.save();
        ctx.strokeStyle = 'rgba(255, 213, 0, 0.45)';
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        for (const c of state.corners) {
            const pct = Number(c.pct);
            if (!isFinite(pct) || pct < state.xMin || pct > state.xMax) continue;
            const x = pctToX(pct, left, plotW);
            ctx.beginPath();
            ctx.moveTo(x, top);
            ctx.lineTo(x, top + plotH);
            ctx.stroke();
        }
        ctx.restore();
    }

    function renderStackedThrottleBrake(ctx, w, h) {
        const teamOrder = {};
        for (const { num, teamOrder: to } of getSortedDrivers()) teamOrder[num] = to;

        const rows = [];
        for (const { num } of getSortedDrivers()) {
            if (state.hiddenDrivers.has(num)) continue;
            const driver = state.drivers[num] || {};
            const color = driver.color || F1Unleashed.colors.defaultCar;
            const tla = driver.tla || num;
            const dashed = teamOrder[num] === 1;

            let samples = null;
            if (state.mode === 'live') {
                if (liveTraceSuppressed(num)) continue;
                const ls = state.liveSamples[num];
                samples = (ls && ls.length) ? liveViewAt(ls, telRenderNowMs()).trace : ls;
            } else {
                const lap = Object.values(currentLaps()).find(l => l.driver === num);
                if (!lap) continue;

                samples = lap.samples;
            }
            if (samples && samples.length) rows.push({ num, color, tla, samples, dashed });
        }
        if (!rows.length) return;

        const left = 45, right = 10, topGap = 6;
        const plotW = w - left - right;
        const bandUnit = h / Math.max(4, rows.length);

        const plotBandH = Math.max(10, bandUnit * 0.41);

        for (let i = 0; i < rows.length; i++) {
            const row = rows[i];
            const top = topGap + i * bandUnit;
            const margin = { top, right, bottom: 0, left };

            ctx.strokeStyle = 'rgba(255,255,255,0.08)';
            ctx.lineWidth = 0.5;
            for (const p of [0, 50, 100]) {
                const y = top + (1 - p / 100) * plotBandH;
                ctx.beginPath();
                ctx.moveTo(left, y);
                ctx.lineTo(left + plotW, y);
                ctx.stroke();
            }

            ctx.fillStyle = row.color;
            ctx.font = canvasFont(11, true);
            ctx.textAlign = 'right';
            ctx.textBaseline = 'middle';
            ctx.fillText(row.tla, left - 6, top + plotBandH / 2);
            ctx.textBaseline = 'alphabetic';

            if (state.mode === 'live') {
                drawFading(ctx, row.num, (old) => drawTrace(ctx, old, row.color, 'throttleBrake', margin, plotW, plotBandH, 0, 100, row.dashed));
            }
            drawLine(ctx, row.samples, '#00cc00', 4, margin, plotW, plotBandH, 0, 100, row.dashed);
            drawLine(ctx, row.samples, '#cc0000', 5, margin, plotW, plotBandH, 0, 100, row.dashed);
        }

        drawCornerMarkers(ctx, left, topGap, plotW, h - topGap);
    }

    function drawMarker(ctx, sample, color, tla, channel, margin, plotW, plotH, yMin, yMax) {

        const valIdx = channel === 'throttleBrake' ? 4 : CHANNELS[channel].idx;
        const range = yMax - yMin || 1;

        if (sample[0] == null) return;

        if (sample[0] < state.xMin || sample[0] > state.xMax) return;
        const x = pctToX(sample[0], margin.left, plotW);
        const y = margin.top + (1 - (sample[valIdx] - yMin) / range) * plotH;

        const r = 11.25;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = '#ffffff';
        ctx.stroke();

        ctx.fillStyle = getContrastColor(color);
        ctx.font = canvasFont(11, true);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(tla, x, y);
        ctx.textBaseline = 'alphabetic';
    }

    function drawTrace(ctx, samples, color, channel, margin, plotW, plotH, yMin, yMax, dashed) {
        if (channel === 'throttleBrake') {
            drawLine(ctx, samples, '#00cc00', 4, margin, plotW, plotH, 0, 100, dashed);
            drawLine(ctx, samples, '#cc0000', 5, margin, plotW, plotH, 0, 100, dashed);
        } else {
            drawLine(ctx, samples, color, CHANNELS[channel].idx, margin, plotW, plotH, yMin, yMax, dashed);
        }
    }

    function isOutageSample(s) {
        return s[0] == null
            || s[1] == null || s[2] == null || s[4] == null || s[5] == null
            || (s[1] === 0 && s[2] === 0 && s[4] === 0 && s[5] === 0);
    }

    function drawLine(ctx, samples, color, valIdx, margin, plotW, plotH, yMin, yMax, dashed) {

        ctx.save();
        ctx.beginPath();
        ctx.rect(margin.left, margin.top, plotW, plotH);
        ctx.clip();

        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';
        const range = yMax - yMin || 1;
        const solidDash = dashed ? [6, 4] : [];
        const bridgeDash = [2, 3];

        let inRun = false;
        let lastValid = null;
        let lastPct = null;

        for (const s of samples) {
            const outage = isOutageSample(s);
            if (outage) {
                if (inRun) {

                    ctx.stroke();
                    inRun = false;
                }
                continue;
            }
            const x = pctToX(s[0], margin.left, plotW);
            const val = s[valIdx];
            const y = margin.top + (1 - (val - yMin) / range) * plotH;

            const wrap = lastPct !== null && lastPct - s[0] > 50;
            if (wrap && inRun) {
                ctx.stroke();
                inRun = false;
            }
            if (!inRun) {

                if (lastValid && !wrap) {
                    ctx.strokeStyle = color;
                    ctx.lineWidth = 1;
                    ctx.setLineDash(bridgeDash);
                    ctx.beginPath();
                    ctx.moveTo(lastValid.x, lastValid.y);
                    ctx.lineTo(x, y);
                    ctx.stroke();
                }

                ctx.strokeStyle = color;
                ctx.lineWidth = 2.5;
                ctx.setLineDash(solidDash);
                ctx.beginPath();
                ctx.moveTo(x, y);
                inRun = true;
            } else {
                ctx.lineTo(x, y);
            }
            lastValid = { x, y };
            lastPct = s[0];
        }
        if (inRun) ctx.stroke();
        ctx.restore();
        ctx.setLineDash([]);
    }

    let _selectorPending = false;
    function renderDriverSelector() {
        if (_selectorPending) return;
        _selectorPending = true;
        requestAnimationFrame(() => { _selectorPending = false; renderDriverSelectorNow(); });
    }

    function renderDriverSelectorNow() {
        const el = document.getElementById('telemetryDriverSelector');
        if (!el) return;

        const teamOrderMap = {};
        for (const { num, teamOrder: to } of getSortedDrivers()) teamOrderMap[num] = to;
        const seen = new Set();
        const sorted = [];
        for (const num of _dashOrder) {
            if (state.drivers[num] && !seen.has(num)) { seen.add(num); sorted.push({ num, teamOrder: teamOrderMap[num] || 0 }); }
        }
        for (const { num } of getSortedDrivers()) {
            if (!seen.has(num)) { seen.add(num); sorted.push({ num, teamOrder: teamOrderMap[num] || 0 }); }
        }
        if (!sorted.length) { el.innerHTML = ''; return; }

        let maxLap = 0;
        for (const num of Object.keys(state.drivers)) {
            const srcs = [state.lapCls[num], state.lapTimes[num]];
            for (const src of srcs) {
                if (!src) continue;
                for (const k of Object.keys(src)) {
                    const n = parseInt(k);
                    if (n > maxLap) maxLap = n;
                }
            }
            const teleLaps = state.telemetryLaps[num];
            if (teleLaps) for (const n of teleLaps) if (n > maxLap) maxLap = n;
        }
        if (maxLap === 0) maxLap = 1;

        const hasSegments = Object.values(state.lapSegments)
            .some(segMap => segMap && Object.values(segMap).some(s => s > 0));
        const activePart = state.activePart || state.qualifyingPart || 1;
        const localPos = {};
        let partMax = 0;
        if (hasSegments) {
            for (const num of Object.keys(state.drivers)) {
                const segs = state.lapSegments[num] || {};

                const known = Object.keys(segs).map(Number).filter(n => !isNaN(n)).sort((a, b) => a - b);
                const segOf = (lap) => {
                    if (segs[lap]) return segs[lap];
                    if (!known.length) return 0;
                    let best = known[0];
                    for (const k of known) if (Math.abs(k - lap) < Math.abs(best - lap)) best = k;
                    return segs[best];
                };
                const cand = new Set(known);
                for (const k of Object.keys(state.lapTimes[num] || {})) cand.add(parseInt(k));
                for (const k of Object.keys(state.lapCls[num] || {})) cand.add(parseInt(k));
                const tl = state.telemetryLaps[num];
                if (tl) for (const n of tl) cand.add(n);
                const partLaps = Array.from(cand)
                    .filter(l => !isNaN(l) && segOf(l) === activePart)
                    .sort((a, b) => a - b);
                localPos[num] = {};
                partLaps.forEach((absLap, idx) => { localPos[num][absLap] = idx + 1; });
                if (partLaps.length > partMax) partMax = partLaps.length;
            }
        }

        const totalLapCols = hasSegments ? Math.max(1, partMax) : maxLap;

        const allBtn = document.getElementById('telemetryAllDrivers');
        if (allBtn) allBtn.classList.toggle('active', state.hiddenDrivers.size === 0);

        let html = `<div class="telemetry-driver-list" style="--max-lap:${totalLapCols}">`;
        for (const { num, teamOrder } of sorted) {
            const d = state.drivers[num];
            const hidden = state.hiddenDrivers.has(num) ? ' hidden' : '';
            const second = teamOrder === 1 ? ' second' : '';
            html += `<div class="telemetry-driver-entry${hidden}${second}" data-driver="${num}" style="--swatch-color:${d.color};--swatch-ink:${getContrastColor(d.color)}">` +
                    `<span class="telemetry-driver-row" data-action="toggle">` +
                    `<span class="telemetry-driver-tla">${d.tla}</span>` +
                    `</span>` +
                    renderLapList(num, maxLap, { hasSegments, activePart, localPos: localPos[num] || {} }) +
                    `</div>`;
        }
        html += `</div>`;

        const prevScroll = el.scrollLeft;
        const prevRects = window.PositionSwap
            ? window.PositionSwap.captureRects(el, '.telemetry-driver-entry', 'data-driver')
            : [];
        el.innerHTML = html;
        el.scrollLeft = state.lapListScrollLeft != null
            ? state.lapListScrollLeft
            : prevScroll;
        if (window.PositionSwap) {
            window.PositionSwap.play(el, '.telemetry-driver-entry', 'data-driver', prevRects);
        }

        el.onscroll = () => { state.lapListScrollLeft = el.scrollLeft; };

        el.querySelectorAll('.telemetry-driver-row[data-action="toggle"]').forEach(row => {
            row.addEventListener('click', (e) => {
                e.stopPropagation();
                const entry = row.closest('.telemetry-driver-entry');
                const num = entry.dataset.driver;
                const wasHidden = state.hiddenDrivers.has(num);
                if (wasHidden) state.hiddenDrivers.delete(num);
                else state.hiddenDrivers.add(num);
                if (wasHidden && (state.mode === 'last' || state.mode === 'best') && !koHidden(num)) {
                    const cmd = state.mode === 'last' ? 'getLastLapTelemetry' : 'getBestLapTelemetry';
                    (state.mode === 'last' ? state.pendingLast : state.pendingBest).add(num);
                    messageBus.send({ cmd, driver: num });
                }
                renderDriverSelector();
                scheduleRender();
            });
        });

        el.querySelectorAll('.telemetry-lap-pill').forEach(pill => {
            pill.addEventListener('click', (e) => {
                e.stopPropagation();
                const driver = pill.dataset.driver;
                const lap = parseInt(pill.dataset.lap);
                if (driver && !isNaN(lap)) toggleLap(driver, lap);
            });
        });

    }

    function lapTimeToMs(s) {
        if (typeof s !== 'string') return null;
        const m = s.match(/^(?:(\d+):)?(\d+)\.(\d+)$/);
        if (!m) return null;
        const mins = m[1] ? parseInt(m[1], 10) : 0;
        return mins * 60000 + parseInt(m[2], 10) * 1000
             + parseInt(m[3].padEnd(3, '0').slice(0, 3), 10);
    }

    function renderLapList(num, maxLap, segCtx) {
        const _sType = (F1Unleashed.config && F1Unleashed.config.sessionType) || '';
        const _isRaceLike = (_sType === 'race' || _sType === 'sprint');

        if (_isRaceLike && !state.raceStarted) {
            return '';
        }
        const times = state.lapTimes[num] || {};
        const cls = state.lapCls[num] || {};
        const segs = state.lapSegments[num] || {};
        const teleLaps = state.telemetryLaps[num];

        const useSegLayout = !!(segCtx && segCtx.hasSegments);
        const localPos = segCtx ? (segCtx.localPos || {}) : {};

        const allLaps = new Set();
        for (const k of Object.keys(times)) { const n = parseInt(k); if (!isNaN(n)) allLaps.add(n); }
        for (const k of Object.keys(cls))   { const n = parseInt(k); if (!isNaN(n)) allLaps.add(n); }
        if (teleLaps) for (const n of teleLaps) allLaps.add(n);

        const hasSegments = Object.values(segs).some(s => s > 0);
        const segOfLap = (lap) => (hasSegments ? (segs[lap] || 0) : 0);
        const bestPushBySeg = {};
        const bestLongBySeg = {};
        for (const lap of allLaps) {
            const ms = lapTimeToMs(times[lap]);
            if (ms === null) continue;
            const seg = segOfLap(lap);
            const status = cls[lap] || '';
            if (status === 'PUSH' && (!bestPushBySeg[seg] || ms < bestPushBySeg[seg].ms)) bestPushBySeg[seg] = { lap, ms };
            if (status === 'LONG' && (!bestLongBySeg[seg] || ms < bestLongBySeg[seg].ms)) bestLongBySeg[seg] = { lap, ms };
        }

        const noData = state.lapNoData[num] || new Set();
        const sessionType = (F1Unleashed.config && F1Unleashed.config.sessionType) || '';
        const isRace = (sessionType === 'race');

        let inProgressLap = null;
        for (const lap of allLaps) {
            if (lap in times) continue;
            const st = cls[lap];
            if (st === 'PIT') continue;
            if (teleLaps && teleLaps.has(lap)) continue;
            if (inProgressLap === null || lap > inProgressLap) {
                inProgressLap = lap;
            }
        }

        let html = '';
        const lapsToRender = useSegLayout ? Array.from(allLaps).sort((a, b) => a - b)
                                          : Array.from({ length: maxLap }, (_, i) => i + 1);
        for (const lap of lapsToRender) {
            let col, pillLabel;
            if (useSegLayout) {
                const lp = localPos[lap];
                if (!lp) continue;
                col = lp + 1;
                pillLabel = lap;
            } else {
                col = lap + 1;
                pillLabel = lap;
            }
            if (!allLaps.has(lap) || lap === inProgressLap) {
                html += `<span class="telemetry-lap-empty" style="grid-column:${col}"></span>`;
                continue;
            }
            const status = cls[lap] || '';
            const seg = segOfLap(lap);
            const isIn = (status === 'PIT');
            const isOut = (status === 'OUT');
            const isInOrOut = isIn || isOut;
            let colorCls;
            if (isInOrOut) colorCls = 'lap-skip';
            else if (noData.has(lap)) colorCls = 'lap-no-data';
            else if (status === 'PUSH') colorCls = 'lap-push';
            else if (isRace && status) colorCls = 'lap-push';
            else if (status === 'SLOW') colorCls = 'lap-cool';
            else colorCls = 'lap-unknown';
            let bestTypeCls = '';
            if (bestPushBySeg[seg] && lap === bestPushBySeg[seg].lap) bestTypeCls = ' lap-best-push';
            else if (bestLongBySeg[seg] && lap === bestLongBySeg[seg].lap) bestTypeCls = ' lap-best-long';
            if (state.bestLapNum[num] === lap) bestTypeCls += ' lap-purple';
            const selCls = state.selectionLaps[`${num}:${lap}`] ? ' selected' : '';
            html += `<span class="telemetry-lap-pill ${colorCls}${bestTypeCls}${selCls}"`
                  + ` data-driver="${num}" data-lap="${lap}" title="L${lap} ${times[lap] || ''}"`
                  + ` style="grid-column:${col}">${pillLabel}</span>`;
        }
        return html;
    }

    function renderPartTabs() {
        const el = document.getElementById('telemetryPartTabs');
        if (!el) return;
        const part = state.qualifyingPart || 0;
        if (part <= 0) { el.classList.add('hidden'); el.innerHTML = ''; return; }
        el.classList.remove('hidden');
        const prefix = state.isSprintQuali ? 'SQ' : 'Q';
        const active = state.activePart || part;
        el.innerHTML = [1, 2, 3].map(p =>
            `<button class="telemetry-part${p === active ? ' active' : ''}" data-part="${p}"`
            + `${p > part ? ' disabled' : ''}>${prefix}${p}</button>`).join('');
        el.querySelectorAll('.telemetry-part').forEach(btn => btn.addEventListener('click', () => {
            const p = +btn.dataset.part;
            if (p > (state.qualifyingPart || 0)) return;
            state.activePart = p;
            renderPartTabs();
            renderDriverSelector();
        }));
    }

    function updateDriverBar() {
        const legend = document.getElementById('telemetryLegend');
        if (!legend) return;

        let entries = Object.entries(currentLaps());

        if (entries.length === 0 || state.mode === 'live') {
            legend.innerHTML = '';
            legend.classList.remove('has-entries');
            return;
        }

        if (state.mode === 'last' || state.mode === 'best') {
            entries = entries.slice().sort(([, a], [, b]) => {
                const ta = lapTimeToMs((state.lapTimes[a.driver] || {})[a.lap]);
                const tb = lapTimeToMs((state.lapTimes[b.driver] || {})[b.lap]);
                if (ta == null && tb == null) return 0;
                if (ta == null) return 1;
                if (tb == null) return -1;
                return ta - tb;
            });
        }

        const teamOrder = {};
        for (const { num, teamOrder: to } of getSortedDrivers()) teamOrder[num] = to;

        legend.classList.add('has-entries');
        let html = '';
        for (const [key, lap] of entries) {
            const isSecond = teamOrder[lap.driver] === 1;
            const secondCls = isSecond ? ' second' : '';
            const status = (state.lapCls[lap.driver] || {})[lap.lap] || '';
            const noData = (state.lapNoData[lap.driver] || new Set()).has(lap.lap);
            const f1Time = (state.lapTimes[lap.driver] || {})[lap.lap] || '';
            let timeLabel;
            if (status === 'IN' || status === 'PIT') timeLabel = 'IN LAP';
            else if (status === 'OUT') timeLabel = 'OUT LAP';
            else if (noData) timeLabel = f1Time ? `NO DATA ${f1Time}` : 'NO DATA';
            else timeLabel = f1Time;
            html += `<div class="telemetry-legend-entry${secondCls}" data-key="${key}" style="--swatch-color:${lap.color}">`
                  + `<span class="telemetry-driver-swatch"></span>`
                  + `<span class="telemetry-legend-tla" style="color:${lap.color}">${lap.tla}</span>`
                  + `<span class="telemetry-legend-lap">L${lap.lap}</span>`
                  + `<span class="telemetry-legend-time">${timeLabel}</span>`
                  + `<button class="telemetry-legend-remove" data-key="${key}" title="Remove">&times;</button>`
                  + `</div>`;
        }
        legend.innerHTML = html;

        legend.querySelectorAll('.telemetry-legend-remove').forEach(btn => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const key = btn.dataset.key;
                if (!key) return;
                delete currentLaps()[key];
                renderChart();
                updateDriverBar();
                renderDriverSelector();
            });
        });
    }

    messageBus.on('sessionInfo', (data) => {
        if (data && data.sessionStatus === 'Started') {
            state.raceStarted = true;
        }
    });

    messageBus.on('raceLaps', (d) => {
        if (d && d.currentLap >= 1 && !state.raceStarted) {
            state.raceStarted = true;
            renderDriverSelector();
        }
    });

    messageBus.on('driverList', (data) => {
        if (!data || typeof data !== 'object') return;
        for (const [num, info] of Object.entries(data)) {
            const isNew = !state.drivers[num];
            state.drivers[num] = {
                tla: info.tla || num,
                color: info.teamColour ? `#${info.teamColour}` : (F1Unleashed.colors.team[num] || F1Unleashed.colors.defaultCar),
                teamName: info.teamName || '',
            };
            if (isNew) state.hiddenDrivers.add(num);
        }
        renderDriverSelector();
        refreshDashDrivers();
    });

    messageBus.on('liveTelemetry:', (topic, data, offsetMs) => {
        const num = topic.split(':')[1];
        if (num) handleLiveTelemetry(num, data, offsetMs);
    });

    messageBus.on('livePosition:', (topic, data) => {
        const num = topic.split(':')[1];
        if (num) handleLivePosition(num, data);
    });

    messageBus.on('driverStatus:', (topic, data) => {
        const num = topic.split(':')[1];
        if (num) handleDriverStatus(num, data);
    });

    messageBus.on('qualifyingSegment', (data) => {
        if (!data) return;
        const newPart = partNum(data.segment);
        const partChanged = newPart && newPart !== state.qualifyingPart;
        if (newPart) state.qualifyingPart = newPart;

        if (partChanged) state.activePart = newPart;
        state.eliminated = new Set((data.eliminated || []).map(String));
        state.isSprintQuali = !!data.isSprintQuali;

        for (const map of [state.lastLaps, state.bestLaps]) {
            for (const k of Object.keys(map)) {
                if (koHidden(map[k].driver)) delete map[k];
            }
        }
        renderPartTabs();
        renderDriverSelector();
        updateDriverBar();
        scheduleRender();
    });

    messageBus.on('driverLaps:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data) return;
        if (data.lastLap && data.lastLap.lap != null && data.lastLap.time) {
            (state.lapTimes[num] || (state.lapTimes[num] = {}))[data.lastLap.lap] =
                data.lastLap.time;

            if (data.lastLap.part != null) {
                (state.lapSegments[num] || (state.lapSegments[num] = {}))[data.lastLap.lap] =
                    data.lastLap.part;
            }
        }

        const prevBest = state.bestLapNum[num];
        if (data.bestLap && data.bestLap.lap != null) {
            state.bestLapNum[num] = data.bestLap.lap;
        }

        if (state.mode === 'last' && data.lastLap && data.lastLap.lap != null
                && !state.hiddenDrivers.has(num) && !koHidden(num)
                && state.lastSeenLastLap[num] !== data.lastLap.lap) {
            state.lastSeenLastLap[num] = data.lastLap.lap;
            state.pendingLast.add(num);
            messageBus.send({ cmd: 'getLastLapTelemetry', driver: num });
        }

        if (state.mode === 'best' && data.bestLap && data.bestLap.lap != null
                && !state.hiddenDrivers.has(num) && !koHidden(num)
                && data.bestLap.lap !== prevBest) {
            state.pendingBest.add(num);
            messageBus.send({ cmd: 'getBestLapTelemetry', driver: num });
        }
        renderDriverSelector();
    });

    messageBus.on('driverLapClassification:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num || !data || data.lap == null) return;
        const map = state.lapCls[num] || {};
        map[data.lap] = data.type;
        state.lapCls[num] = map;
        renderDriverSelector();
    });

    const _dashPq = (_ST === 'practice' || _ST === 'qualifying');
    const _dashRaceLike = (_ST === 'race' || _ST === 'sprint');
    const _dashSrc = {};
    function _dashD(num) {
        return _dashSrc[num] || (_dashSrc[num] = {
            intMs: null, intText: null, intColour: '', rStatus: null, rPos: null, tyre: {},
            mode: null, lapTime: null, position: null, status: undefined, cls: '',
            bestColour: '', obsColour: '', obsPb: false,
        });
    }
    function _dashParseMs(v, signed) {
        if (typeof v !== 'string') return null;
        let t = v.trim();
        if (!t) return null;
        if (signed) {
            if (/L/i.test(t)) return null;
            t = t.replace(/^[+-]+/, '').trim();
            if (!t) return null;
        }
        let ms;
        if (t.includes(':')) {
            const i = t.indexOf(':');
            ms = (parseInt(t.slice(0, i), 10) * 60 + parseFloat(t.slice(i + 1))) * 1000;
        } else {
            ms = parseFloat(t) * 1000;
        }
        return Number.isFinite(ms) ? Math.round(ms) : null;
    }
    function _dashFlag(status, cls) {
        if (status === 'PIT' || cls === 'PIT') return 'orange';
        if (status === 'STOP') return 'red';
        if (cls === 'PUSH') return 'green';
        if (cls === 'SLOW' || cls === 'OUT') return 'white';
        return null;
    }
    function _dashPublish(num) {
        const d = _dashD(num);
        if (_dashRaceLike) {
            const tyre = d.tyre || {};
            let indicator = null;
            if (d.rStatus === 'PIT') indicator = 'orange';
            else if (d.intMs != null && d.intMs < 1000) indicator = 'green';
            state.dashInfo[num] = {
                race: true, position: d.rPos, status: d.rStatus, intText: d.intText, intMs: d.intMs,
                intColour: d.intColour || null, indicator,
                tyreCompound: tyre.compound || null, tyreNew: tyre.isNew, tyreAge: tyre.age,
            };
            return;
        }
        state.dashInfo[num] = {
            running: !(d.status === 'PIT' || d.status === 'STOP' || d.status === 'RET'),
            lapTimeLabel: d.mode === 'predicting' ? 'FORECAST' : (d.mode === 'observed' ? 'LAP TIME' : null),
            lapTime: d.lapTime,
            position: d.position,
            flag: _dashFlag(d.status, d.cls || ''),
        };
    }
    const _dashNum = (topic) => topic.split(':')[1];
    const _dashPos = (p) => ({ text: 'P' + p });

    messageBus.on('driverInt:', (topic, data) => {
        const num = _dashNum(topic);
        if (!_dashRaceLike || !num || !data || typeof data !== 'object') return;
        const d = _dashD(num);
        d.intText = data.interval === undefined ? null : data.interval;
        d.intMs = _dashParseMs(data.interval, true);
        d.intColour = data.trend || '';
        _dashPublish(num);
    });
    messageBus.on('driverStatus:', (topic, data) => {
        const num = _dashNum(topic);
        if (!num || typeof data !== 'string') return;
        const d = _dashD(num);
        if (_dashRaceLike) d.rStatus = data;
        else if (_dashPq) d.status = data;
        else return;
        _dashPublish(num);
    });
    messageBus.on('currentTyre:', (topic, data) => {
        const num = _dashNum(topic);
        if (!_dashRaceLike || !num || !data || !data.compound) return;
        _dashD(num).tyre = { compound: data.compound, isNew: data.isNew, age: data.age };
        _dashPublish(num);
    });
    messageBus.on('standings', (data) => {
        if (!data || !Array.isArray(data.drivers)) return;
        for (const x of data.drivers) {
            if (!x || x.num == null || x.position == null) continue;
            const num = String(x.num);
            const d = _dashD(num);
            if (_dashRaceLike) {
                d.rPos = x.position;
                _dashPublish(num);
            } else if (_dashPq && d.mode === 'observed') {
                d.position = { text: _dashPos(x.position).text, colour: d.obsColour || '' };
                _dashPublish(num);
            }
        }
    });
    messageBus.on('driverLapClassification:', (topic, data) => {
        const num = _dashNum(topic);
        if (!_dashPq || !num || !data || data.type == null) return;
        _dashD(num).cls = data.type;
        _dashPublish(num);
    });
    messageBus.on('lapPrediction:', (topic, data) => {
        const num = _dashNum(topic);
        if (!_dashPq || !num || !data || typeof data !== 'object') return;
        const d = _dashD(num);
        const proj = data.projectedMs;
        const colour = data.posColour || '';
        const pp = data.predictedPos;
        if (data.status === 'lapEnd') {
            d.mode = 'observed';
            if (proj != null) {
                d.lapTime = { ms: proj, dp: 1, colour };
                d.position = pp != null ? { text: _dashPos(pp).text, colour } : null;
            }
        } else if (pp != null) {
            d.mode = 'predicting';
            d.lapTime = { ms: proj === undefined ? null : proj, dp: 1, colour };
            d.position = { text: _dashPos(pp).text, colour };
        } else {
            d.mode = null;
            d.lapTime = null;
            d.position = null;
        }
        _dashPublish(num);
    });
    messageBus.on('driverLaps:', (topic, data) => {
        const num = _dashNum(topic);
        if (!_dashPq || !num || !data || typeof data !== 'object') return;
        const ll = data.lastLap;
        if (!ll || typeof ll !== 'object' || ll.lap == null || !ll.time) return;
        const ms = _dashParseMs(ll.time, false);
        if (ms == null) return;
        const d = _dashD(num);
        if (d.mode === 'observed') {
            const pb = !!(ll.personalBest || ll.overallBest);
            const colour = pb ? (ll.overallBest ? 'purple' : (d.bestColour || 'green')) : 'white';
            d.obsColour = colour;
            d.obsPb = pb;
            d.lapTime = { ms, dp: 3, colour };
            if (d.position) d.position = { text: d.position.text, colour };
            _dashPublish(num);
        }
    });
    messageBus.on('driverBestLapColour:', (topic, data) => {
        const num = _dashNum(topic);
        if (!_dashPq || !num || !data || !data.colour) return;
        const d = _dashD(num);
        d.bestColour = data.colour;
        if (d.mode === 'observed' && d.obsPb) {
            d.obsColour = data.colour;
            if (d.lapTime) d.lapTime = { ...d.lapTime, colour: data.colour };
            if (d.position) d.position = { ...d.position, colour: data.colour };
            _dashPublish(num);
        }
    });

    messageBus.on('telemetryLap:', (topic, data, offset_ms) => {
        handleLapTelemetry(topic, data);
    });

    messageBus.on('telemetryAvailable', (data) => {
        if (!data || typeof data !== 'object') return;
        for (const [num, laps] of Object.entries(data)) {
            if (Array.isArray(laps)) state.telemetryLaps[num] = new Set(laps);
        }
        renderDriverSelector();
    });

    function centrelineTotalLength(meta) {
        const pts = meta && Array.isArray(meta.centreline_points_pdf) ? meta.centreline_points_pdf : null;
        if (!pts || pts.length < 2) return null;
        let total = 0;
        for (let i = 0; i < pts.length; i++) {
            const a = pts[i], b = pts[(i + 1) % pts.length];
            total += Math.hypot(b[0] - a[0], b[1] - a[1]);
        }
        return total;
    }

    function applyTrackMetadataMarkers(meta) {
        const total = centrelineTotalLength(meta);
        const markers = meta && Array.isArray(meta.track_markers) ? meta.track_markers : [];
        if (!total || !markers.length) {
            state.corners = [];
            state.sectorRanges = [];
            renderCornerLabels();
            scheduleRender();
            return;
        }
        const toPct = (stationM) => (stationM / total) * 100;

        state.corners = markers
            .filter(m => m.kind === 'corner_marker')
            .map(m => ({ number: m.label, pct: toPct(m.station_m) }));

        const boundaries = markers
            .filter(m => m.kind === 'marshal_sector_boundary')
            .map(m => ({ sector: parseInt(m.label, 10), station: m.station_m }))
            .filter(b => isFinite(b.sector) && isFinite(b.station))
            .sort((a, b) => a.station - b.station);

        state.sectorRanges = boundaries.map((b, i) => {
            const next = boundaries[(i + 1) % boundaries.length];
            const endStation = next.station > b.station ? next.station : next.station + total;
            return { sector: b.sector, startPct: toPct(b.station), endPct: toPct(endStation) };
        });

        renderCornerLabels();
        scheduleRender();
    }

    async function fetchTrackMarkersFromUrl(url) {
        try {
            const response = await fetch(url);
            if (!response.ok) return;
            applyTrackMetadataMarkers(await response.json());
        } catch (e) {
            F1Unleashed.log.warn('Telemetry: failed to load track metadata:', e);
        }
    }

    messageBus.on('trackMetadata', (data) => {
        if (data && data.url) fetchTrackMarkersFromUrl(data.url);
    });

    messageBus.on('yellowFlag', (data) => {
        state.yellowSectors = Array.isArray(data) ? data.slice() : [];
        scheduleRender();
    });

    function drawYellowSectors(ctx, margin, plotW, plotH) {
        if (!state.yellowSectors || !state.yellowSectors.length) return;
        if (!state.sectorRanges || !state.sectorRanges.length) return;
        const byNum = new Map(state.sectorRanges.map(s => [s.sector, s]));
        ctx.save();
        ctx.fillStyle = 'rgba(255, 215, 0, 0.18)';
        for (const num of state.yellowSectors) {
            const range = byNum.get(num);
            if (!range) continue;
            const spans = range.endPct > 100
                ? [[range.startPct, 100], [0, range.endPct - 100]]
                : [[range.startPct, range.endPct]];
            for (const [s, e] of spans) {
                const x1 = pctToX(s, margin.left, plotW);
                const x2 = pctToX(e, margin.left, plotW);
                if (x2 > x1) ctx.fillRect(x1, margin.top, x2 - x1, plotH);
            }
        }
        ctx.restore();
    }

    function renderCornerLabels() {
        const el = document.getElementById('telemetryXAxis');
        if (!el || !state.canvas) return;
        if (!state.corners || state.corners.length === 0) {
            el.innerHTML = '';
            return;
        }
        const cssW = state.canvas.clientWidth;
        const leftMargin = 45, rightMargin = 10;
        const plotW = Math.max(0, cssW - leftMargin - rightMargin);

        if (plotW <= 0) return;

        const CLL = window.CornerLabelLayout;
        const axisW = typeof el.clientWidth === 'number' ? el.clientWidth : 0;
        const items = CLL.cornerLabelItems(state.corners, {
            xMin: state.xMin, xMax: state.xMax, leftMargin, plotW,
        });
        const asText = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const renderLabels = (list) => list.map((it) => `<span class="corner-label" style="left: ${it.x}px">${asText(it.text)}</span>`).join('');

        el.innerHTML = renderLabels(items.map((it) => ({ text: it.text, x: it.px })));
        const nodes = el.querySelectorAll('.corner-label');
        const style = typeof window.getComputedStyle === 'function' && nodes.length ? window.getComputedStyle(nodes[0]) : null;
        const layout = CLL.layoutCornerLabels(
            items.map((it, i) => ({ px: it.px, width: nodes[i].getBoundingClientRect().width })),
            { emPx: style ? parseFloat(style.fontSize) : NaN, minLeft: 0, maxRight: axisW > 0 ? Math.min(cssW, axisW) : cssW },
        );
        el.innerHTML = renderLabels(
            items.map((it, i) => ({ text: it.text, x: it.px + layout[i].shift })).filter((_, i) => layout[i].visible),
        );
    }

    messageBus.on('state:reset', () => {
        state.liveSamples = {};
        state.liveGauges = {};
        state.liveDp = {};
        state.liveFix = {};
        state.liveHold = {};
        state.fadeTraces = {};
        state.calibrated = false;
        state.liveLap = {};
        state.driverStatus = {};
        state.lapTimes = {};
        state.lapCls = {};
        state.lapSegments = {};
        state.eliminated = new Set();
        state.lapNoData = {};
        state.telemetryLaps = {};

        state.dashInfo = {};
        for (const k in _dashSrc) delete _dashSrc[k];
        state.lapStartMs = {};

        state.yellowSectors = [];

        state.raceStarted = false;

        state.lastLaps = {};
        state.bestLaps = {};
        state.pendingSelection.clear();
        state.pendingLast.clear();
        state.pendingBest.clear();
        state.lastSeenLastLap = {};
        renderDriverSelector();
    });

    messageBus.on('state:restore-done', () => {
        for (const k of Object.keys(state.selectionLaps)) {
            const { driver, lap } = state.selectionLaps[k];
            const known = (state.lapTimes[driver] && lap in state.lapTimes[driver])
                || (state.telemetryLaps[driver] && state.telemetryLaps[driver].has(lap));
            if (!known) delete state.selectionLaps[k];
        }
        messageBus.scheduleRender('telemetry', () => { renderChart(); updateDriverBar(); });
    });

    document.addEventListener('DOMContentLoaded', init);
    if (document.fonts && document.fonts.load) {
        Promise.all([document.fonts.load(canvasFont(10, false)), document.fonts.load(canvasFont(10, true))])
            .then(() => document.fonts.ready).then(() => { if (state.canvas) scheduleRender(); });
    }

})();
