(function () {
    const messageBus = F1Unleashed.messageBus;
    const escapeHtml = F1Unleashed.ui.escapeHtml;
    let stops = [];
    let observed = null;
    let transit = null;

    const plain = (row) => Object.fromEntries(
        Object.entries(row).filter(([, v]) => v === null || typeof v !== 'object'));
    function s1(v) { return (typeof v === 'number') ? v.toFixed(1) : '—'; }

    let _gmtMs = 0;
    function parseGmt(str) {
        const m = String(str || '').match(/^(-?)(\d+):(\d+):(\d+)$/);
        if (!m) return 0;
        return (m[1] === '-' ? -1 : 1) * (parseInt(m[2]) * 3600 + parseInt(m[3]) * 60) * 1000;
    }
    function toClock(iso) {
        if (!iso) return '';
        let s = String(iso);
        if (!/[Zz]$|[+-]\d\d:?\d\d$/.test(s)) s += 'Z';
        const d = new Date(s);
        return isNaN(d.getTime()) ? '' : new Date(d.getTime() + _gmtMs).toUTCString().slice(17, 25);
    }
    function statusCell(cls) {
        if (cls === 'sc') return '<span class="pit-badge pit-sc">SC</span>';
        if (cls === 'vsc') return '<span class="pit-badge pit-vsc">VSC</span>';
        return '<span class="pit-flag" title="Green"></span>';
    }
    function trafficCell(s) {
        if (typeof s.aheadStops !== 'number' || s.aheadStops >= s.stopNumber) return '';
        const iv = s.intAfter_s;
        if (typeof iv !== 'number') return '';
        if (iv < 3) return '<span class="pit-traffic tr-red">TRAFFIC</span>';
        if (iv <= 5) return '<span class="pit-traffic tr-yellow">TRAFFIC</span>';
        return '';
    }
    function tyreImg(compound) {
        if (!compound) return '';
        const c = String(compound).toLowerCase();
        if (!/^[a-z_]+$/.test(c)) return '';
        return `<img class="pit-tyre" src="/static/images/tyres/${c}-new.svg" alt="${escapeHtml(compound)}">`;
    }
    function stopClass(v, fastest) {
        if (typeof v !== 'number') return '';
        if (v === fastest) return 'st-purple';
        if (v < 3) return 'st-green';
        if (v < 4) return 'st-yellow';
        if (v < 6) return 'st-orange';
        return 'st-red';
    }

    function injectTabs() {
        const t = (F1Unleashed.config || {}).sessionType || '';
        if (t !== 'race' && t !== 'sprint') return false;
        const tabs = document.getElementById('rcTabs');
        if (!tabs || document.getElementById('pitPaneStops')) return false;
        const content = tabs.closest('.tile') &&
            tabs.closest('.tile').querySelector('.tile-content');
        if (!content) return false;

        const mkBtn = (tab, label) => {
            const b = document.createElement('button');
            b.className = 'tile-btn';
            b.dataset.tab = tab;
            b.textContent = label;
            return b;
        };
        const mkPane = (pane, id) => {
            const d = document.createElement('div');
            d.className = 'rc-pane pit-pane';
            d.dataset.pane = pane;
            d.id = id;
            return d;
        };
        tabs.appendChild(mkBtn('pitstops', 'Pit stops'));
        content.appendChild(mkPane('pitstops', 'pitPaneStops'));
        return true;
    }

    function renderStops() {
        const el = document.getElementById('pitPaneStops');
        if (!el) return;
        let html = '';
        const item = (value, label) =>
            `<span class="pit-strat-item"><span class="pit-strat-big">${value}</span>` +
            `<span class="pit-strat-title">${label}</span></span>`;
        const parts = [];
        if (transit) parts.push(item(`${s1(transit.pit_lane_transit_s)}s`, 'Predicted'));
        if (observed && typeof observed.transit_s === 'number') {
            parts.push(item(`${s1(observed.transit_s)} ± ${s1(observed.transit_std_s)}s`, 'Measured'));
        }
        if (parts.length) html += `<div class="pit-strat-block">` +
            `<span class="pit-strat-label">Pit-lane transit</span>${parts.join('')}</div>`;
        if (!stops.length) {
            el.innerHTML = html + '<div class="rc-empty">No pit stops yet.</div>';
            return;
        }
        const fastest = Math.min.apply(null,
            stops.map((s) => typeof s.stationary_s === 'number' ? s.stationary_s : Infinity));
        const sorted = stops.slice().sort((a, b) =>
            (Date.parse(b.t_pit_utc) || 0) - (Date.parse(a.t_pit_utc) || 0));
        const head = `<div class="pit-row pit-head">` +
            `<span class="pit-time">Time</span><span class="pit-lap">Lap</span>` +
            `<span class="pit-drv">Driver</span><span class="pit-tyre-h"></span>` +
            `<span class="pit-c">#</span>` +
            `<span class="pit-status"></span><span class="pit-num">Stop</span>` +
            `<span class="pit-num">Time lost</span><span class="pit-pos">Pos</span>` +
            `<span class="pit-traffic-h">Traffic</span></div>`;
        const pos = (b, a) => `P${escapeHtml(b ?? '?')} → P${escapeHtml(a ?? '?')}`;
        const rows = sorted.map((s) => {
            const hex = String(s.color || '').replace(/^#/, '');
            const colour = /^[0-9a-f]{3,8}$/i.test(hex) ? hex : '888';
            return `<div class="pit-row">` +
                `<span class="pit-time">${toClock(s.t_pit_utc)}</span>` +
                `<span class="pit-lap">L${escapeHtml(s.lap ?? '—')}</span>` +
                `<span class="pit-drv"><span class="pit-dot" style="--team-colour:#${colour}"></span>${escapeHtml(s.tla)}</span>` +
                `<span class="pit-tyre-c">${tyreImg(s.compound)}</span>` +
                `<span class="pit-c">${escapeHtml(s.stopNumber ?? '')}</span>` +
                `<span class="pit-status">${statusCell(s.cls)}</span>` +
                `<span class="pit-num ${stopClass(s.stationary_s, fastest)}" title="stationary time">${s1(s.stationary_s)}s</span>` +
                `<span class="pit-num" title="total time lost (gap before vs after)">${typeof s.timeLost_s === 'number' ? s.timeLost_s.toFixed(1) + 's' : ''}</span>` +
                `<span class="pit-pos">${pos(s.posBefore, s.posAfter)}</span>` +
                `<span class="pit-traffic-c" title="gap to car ahead on rejoin">${trafficCell(s)}</span>` +
                `</div>`;
        }).join('');
        el.innerHTML = html + head + rows;
    }

    function renderAll() { messageBus.scheduleRender('pitStrategy', renderStops); }

    async function fetchTransit() {
        const sessionId = (F1Unleashed.config || {}).sessionId
            || (F1Unleashed.config || {}).sessionKey;
        if (!sessionId) return;
        try {
            const resp = await fetch(
                `/api/v1/livetiming/analysis/pit_loss_estimate/${encodeURIComponent(sessionId)}`);
            if (!resp.ok) return;
            transit = await resp.json();
            renderStops();
        } catch (e) {}
    }

    messageBus.on('pitStopTimeLoss', (data) => {
        if (!data || typeof data !== 'object') return;
        stops = Array.isArray(data.stops) ? data.stops.filter((s) => s && typeof s === 'object').map(plain) : [];
        observed = data.observed || null;
        renderAll();
    });

    messageBus.on('pitLossEstimate', (data) => {
        if (!data || typeof data.pit_lane_transit_s !== 'number') return;
        transit = { pit_lane_transit_s: data.pit_lane_transit_s };
        renderAll();
    });

    messageBus.on('sessionInfo', (data) => {
        if (data && data.gmtOffset) { _gmtMs = parseGmt(data.gmtOffset); renderStops(); }
    });
    messageBus.on('state:reset', () => { stops = []; observed = null; renderAll(); });

    function init() {
        if (!injectTabs()) return;
        renderAll();
        fetchTransit();
    }
    document.addEventListener('DOMContentLoaded', init);
    if (document.readyState !== 'loading') init();
})();
