(function() {
    const messageBus = F1Unleashed.messageBus;
    const state = {
        weather: {},
        trackSvgLoaded: false,
        svgWidthM: null,
        svgHeightM: null,
        svgViewBoxAspect: null,
        trackRotation: 0,
        tileWidthM: null,
        circuitFracX: 0.5,
        circuitFracY: 0.5,
        forecastSlots: null,
    };

    const MINI_RADAR_LOOK = {
        background: '#05060a',
        ringColor: 'rgba(255, 255, 255, 0.35)',
        bullseyeFill: 'rgba(0, 0, 0, 0.5)',
        bullseyeOutline: '#ffffff',
        bullseyeOutlineWidthPx: 3,
        thinRingWidth: 0.5,
        overdraw: 1.5,
        displayPx: 96,
    };

    function handleWeather(data) {
        if (!data || typeof data !== 'object') return;
        Object.assign(state.weather, data);
        updateDisplay();
    }

    function updateDisplay() {
        const w = state.weather;

        const set = (id, val, suffix) => {
            const el = document.getElementById(id);
            if (el) el.textContent = val != null ? `${val}${suffix || ''}` : '--';
        };

        set('liveAirTemp', w.airTemp, '°');
        set('liveTrackTemp', w.trackTemp, '°');
        set('liveHumidity', w.humidity, '%');
        set('livePressure', w.pressure, '');

        updateWindIndicator(w.windDirection, w.windSpeed);

        const rainfall = Number(w.rain) > 0;
        const container = document.getElementById('weatherRadarMap');
        if (container) {
            container.classList.toggle('raining', rainfall);
        }
        if (rainfall) {
            state.lastRainfallTs = Date.now();
        }
        state.rainfall = rainfall;

        positionWeatherOverlay();
    }

    function getNorthHeadingDeg() {
        const rotor = document.getElementById('trackCompassRotor');
        const transform = rotor && rotor.getAttribute('transform');
        const m = transform && /rotate\(\s*(-?[\d.]+)/.exec(transform);
        return m ? parseFloat(m[1]) : 0;
    }

    function updateWindIndicator(windFromDeg, speed) {
        const overlay = document.getElementById('windOverlay');
        const icon = document.getElementById('windIndicatorIcon');
        const speedEl = document.getElementById('liveWind');
        const label = document.getElementById('liveWindDir');
        if (!overlay || !icon || !label) return;
        if (windFromDeg == null) {
            overlay.hidden = true;
            return;
        }
        overlay.hidden = false;
        positionWindOverlay(overlay);
        if (speedEl) speedEl.textContent = speed != null ? `${speed} kph` : '--';
        const screenDeg = (windFromDeg + getNorthHeadingDeg() + 360) % 360;
        icon.style.transform = `rotate(${screenDeg.toFixed(0)}deg)`;
        label.textContent = compass16(windFromDeg);
        icon.setAttribute('aria-label', label.textContent);
    }

    function positionWindOverlay(overlay) {
        if (hasAnchorClass(overlay) || overlay.style.left) return;
        const compass = document.getElementById('trackCompass');
        const compassHasRight = compass && compass.classList.contains('pos-top-right');
        overlay.classList.toggle('pos-top-right', compassHasRight);
        overlay.classList.toggle('pos-top-left', !compassHasRight);
    }

    function extractMainTrackDimensions(svgEl) {
        if (state.trackSvgLoaded || !svgEl) return;
        const vb = (svgEl.getAttribute('viewBox') || '').split(/\s+/).map(Number);
        const trackRoot = svgEl.querySelector('#track-root');
        const dataScale = parseFloat(trackRoot?.dataset?.scale || '');
        if (vb.length !== 4 || !(dataScale > 0)) return;
        state.svgWidthM = vb[2] / dataScale / 10;
        state.svgHeightM = vb[3] / dataScale / 10;
        state.svgViewBoxAspect = vb[2] / vb[3];
        state.trackRotation = parseFloat(trackRoot?.dataset?.rotation || '') || 0;
        state.trackSvgLoaded = true;
    }

    function handleRadarExtent(data) {
        if (!data || typeof data !== 'object') return;
        if (data.tile_width_m != null) state.tileWidthM = data.tile_width_m;
        if (data.circuit_frac_x != null) state.circuitFracX = data.circuit_frac_x;
        if (data.circuit_frac_y != null) state.circuitFracY = data.circuit_frac_y;
    }

    const MINI_RADAR_WINDOWS_KM = [20, 40, 60, 80, 100];
    const MINI_RADAR_DEFAULT_WINDOW_KM = 40;
    const MINI_RADAR_DEFAULT_WIDTH_M = 100000;
    const MINI_RADAR_DEFAULT_BULLSEYE_M = 1500;
    const MINI_RADAR_RING_STEP_KM = 5;
    const MINI_RADAR_PLAY_MS = 800;
    const MINI_RADAR_PLAY_ICON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><path d="M7 4l13 8-13 8z"/></svg>';
    const MINI_RADAR_PAUSE_ICON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>';

    function miniRadarWindows(maxWindowKm) {
        const limit = Math.min(100, Number.isFinite(maxWindowKm) ? maxWindowKm : 100);
        const levels = MINI_RADAR_WINDOWS_KM.filter((km) => km <= limit);
        return levels.length ? levels : [MINI_RADAR_WINDOWS_KM[0]];
    }

    function miniRadarClampWindow(km, maxWindowKm) {
        const levels = miniRadarWindows(maxWindowKm);
        let best = levels[0];
        for (const lv of levels) {
            if (Math.abs(lv - km) < Math.abs(best - km)) best = lv;
        }
        return best;
    }

    function miniRadarStepWindow(km, dir, maxWindowKm) {
        const levels = miniRadarWindows(maxWindowKm);
        const at = levels.indexOf(miniRadarClampWindow(km, maxWindowKm));
        return levels[Math.min(Math.max(at + dir, 0), levels.length - 1)];
    }

    function miniRadarRingRadii(winKm) {
        const out = [];
        const max = Math.SQRT2 * winKm / 2;
        for (let i = 1; i * MINI_RADAR_RING_STEP_KM <= max + 1e-6; i++) {
            out.push({ km: i * MINI_RADAR_RING_STEP_KM, thin: i % 2 === 1 });
        }
        return out;
    }

    function miniRadarBullseyeKm(bullseyeM) {
        const m = Number(bullseyeM);
        return (m > 0 ? m : MINI_RADAR_DEFAULT_BULLSEYE_M) / 1000;
    }

    function miniRadarScaleText(winKm) {
        return `\u2190 ${winKm} km \u2192`;
    }

    function miniRadarView(fx, fy, widthM, winKm, rasterPx) {
        const metersPerPx = widthM / rasterPx;
        return {
            srcCx: fx * rasterPx,
            srcCy: fy * rasterPx,
            halfCrop: winKm * 1000 / 2 / metersPerPx,
            winKm,
        };
    }

    function miniRadarOrder(frames) {
        return frames
            .map((f, i) => ({ f, i, t: Date.parse(f.valid_time) }))
            .sort((a, b) => (a.t - b.t) || (a.i - b.i))
            .map((x) => x.f);
    }

    function miniRadarSelectIndex(frames, selectedFile) {
        if (!frames.length) return -1;
        if (selectedFile) {
            const at = frames.findIndex((f) => f.file === selectedFile);
            if (at >= 0) return at;
        }
        const now = frames.findIndex((f) => f.kind === 'now');
        if (now >= 0) return now;
        let last = -1;
        frames.forEach((f, i) => { if (f.kind !== 'fcst') last = i; });
        return last >= 0 ? last : 0;
    }

    function miniRadarNextIndex(i, n) {
        return n > 0 ? (i + 1) % n : -1;
    }

    function miniRadarGmtOffsetMs(str) {
        const m = typeof str === 'string' && str.match(/^(-?)(\d+):(\d+):(\d+)$/);
        if (!m) return 0;
        const ms = ((+m[2] * 60 + +m[3]) * 60 + +m[4]) * 1000;
        return m[1] ? -ms : ms;
    }

    function miniRadarLocalHHMM(validTime, offsetMs) {
        const t = Date.parse(validTime);
        if (!Number.isFinite(t)) return '--:--';
        const d = new Date(t + offsetMs);
        const p = (n) => String(n).padStart(2, '0');
        return `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
    }

    const mini = {
        visible: false,
        frames: [],
        geometry: null,
        winKm: MINI_RADAR_DEFAULT_WINDOW_KM,
        selectedFile: null,
        shownFile: null,
        playing: false,
        userPaused: false,
        timer: null,
        gen: 0,
        cache: new Map(),
        pending: new Map(),
    };

    function miniRadarGeometry() {
        const g = mini.geometry || {};
        return {
            widthM: g.width_m || MINI_RADAR_DEFAULT_WIDTH_M,
            fx: g.circuit_frac_x != null ? g.circuit_frac_x : state.circuitFracX,
            fy: g.circuit_frac_y != null ? g.circuit_frac_y : state.circuitFracY,
            rasterPx: g.raster_px > 0 ? g.raster_px : null,
            bullseyeKm: miniRadarBullseyeKm(g.bullseye_m),
            maxWindowKm: g.max_window_km != null ? Number(g.max_window_km) : 100,
        };
    }

    function miniRadarLimit() {
        return miniRadarGeometry().maxWindowKm;
    }

    function miniRadarHeading() {
        const meta = F1Unleashed.tiles.trackMap && F1Unleashed.tiles.trackMap.getTrackMetadata
            ? F1Unleashed.tiles.trackMap.getTrackMetadata() : null;
        if (!meta) return 0;
        return ((Number(meta.north_heading_deg) || 0) - (Number(meta.rotation_deg) || 0) + 360) % 360;
    }

    function loadMiniRadarFrame(frame) {
        const file = frame.file;
        if (mini.cache.has(file)) return Promise.resolve(mini.cache.get(file));
        if (mini.pending.has(file)) return mini.pending.get(file);
        const sid = (F1Unleashed.config || {}).sessionId || '';
        if (!sid && !frame.url) return Promise.resolve(null);
        const url = frame.url || (`/api/v1/weather/radar/frame?session=${encodeURIComponent(sid)}` +
                    `&file=${encodeURIComponent(file)}`);
        const p = (async () => {
            try {
                const resp = await fetch(url);
                if (resp.status !== 200) return null;
                const bitmap = await createImageBitmap(await resp.blob());
                if (mini.frames.some((f) => f.file === file)) mini.cache.set(file, bitmap);
                return bitmap;
            } catch (e) {
                return null;
            } finally {
                mini.pending.delete(file);
            }
        })();
        mini.pending.set(file, p);
        return p;
    }

    function drawMiniRadar(canvas, bitmap, view, heading, bullseyeKm) {
        const ctx = canvas.getContext('2d');
        const W = canvas.width, H = canvas.height;
        const cx = W / 2, cy = H / 2;
        const pxPerKm = W / view.winKm;
        const pxScale = W / (canvas.clientWidth || MINI_RADAR_LOOK.displayPx);
        ctx.clearRect(0, 0, W, H);
        ctx.fillStyle = MINI_RADAR_LOOK.background;
        ctx.fillRect(0, 0, W, H);
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 0, W, H);
        ctx.clip();
        ctx.translate(cx, cy);
        ctx.rotate(heading * Math.PI / 180);
        ctx.translate(-cx, -cy);
        if (bitmap) {
            const over = MINI_RADAR_LOOK.overdraw;
            const half = view.halfCrop * over;
            ctx.imageSmoothingEnabled = false;
            ctx.drawImage(bitmap, view.srcCx - half, view.srcCy - half, half * 2, half * 2,
                          cx - W * over / 2, cy - H * over / 2, W * over, H * over);
        }
        ctx.restore();

        ctx.strokeStyle = MINI_RADAR_LOOK.ringColor;
        for (const ring of miniRadarRingRadii(view.winKm)) {
            ctx.lineWidth = pxScale * (ring.thin ? MINI_RADAR_LOOK.thinRingWidth : 1);
            ctx.beginPath();
            ctx.arc(cx, cy, ring.km * pxPerKm, 0, Math.PI * 2);
            ctx.stroke();
        }
        ctx.lineWidth = pxScale;
        ctx.beginPath();
        ctx.moveTo(cx, 0); ctx.lineTo(cx, H);
        ctx.moveTo(0, cy); ctx.lineTo(W, cy);
        ctx.stroke();

        ctx.beginPath();
        ctx.arc(cx, cy, bullseyeKm * pxPerKm, 0, Math.PI * 2);
        ctx.fillStyle = MINI_RADAR_LOOK.bullseyeFill;
        ctx.fill();
        ctx.strokeStyle = MINI_RADAR_LOOK.bullseyeOutline;
        ctx.lineWidth = MINI_RADAR_LOOK.bullseyeOutlineWidthPx * pxScale;
        ctx.stroke();
    }

    function updateMiniRadarControls() {
        const limit = miniRadarLimit();
        mini.winKm = miniRadarClampWindow(mini.winKm, limit);
        const zin = document.getElementById('miniRadarZoomIn');
        const zout = document.getElementById('miniRadarZoomOut');
        const play = document.getElementById('miniRadarPlay');
        const levels = miniRadarWindows(limit);
        if (zin) zin.disabled = mini.winKm <= levels[0];
        if (zout) zout.disabled = mini.winKm >= levels[levels.length - 1];
        if (play) {
            play.innerHTML = mini.playing ? MINI_RADAR_PAUSE_ICON : MINI_RADAR_PLAY_ICON;
            play.title = mini.playing ? 'Pause' : 'Play';
        }
    }

    function setMiniRadarLabel(frame) {
        const timeEl = document.getElementById('miniRadarTime');
        const scaleEl = document.getElementById('miniRadarScale');
        const off = miniRadarGmtOffsetMs(messageBus.gmtOffset);
        if (timeEl) timeEl.textContent = frame ? miniRadarLocalHHMM(frame.valid_time, off) : '';
        if (scaleEl) scaleEl.textContent = frame ? miniRadarScaleText(mini.winKm) : '';
    }

    async function showMiniRadarFrame() {
        if (!mini.visible || !mini.frames.length) return;
        const canvas = document.getElementById('miniRadarCanvas');
        if (!canvas) return;
        updateMiniRadarControls();
        const frame = mini.frames[miniRadarSelectIndex(mini.frames, mini.selectedFile)];
        const gen = ++mini.gen;
        const bitmap = await loadMiniRadarFrame(frame);
        if (gen !== mini.gen || !mini.visible || !bitmap) return;
        const g = miniRadarGeometry();
        const view = miniRadarView(g.fx, g.fy, g.widthM, mini.winKm, g.rasterPx || bitmap.width);
        drawMiniRadar(canvas, bitmap, view, miniRadarHeading(), g.bullseyeKm);
        mini.shownFile = frame.file;
        setMiniRadarLabel(frame);
    }

    function startMiniRadarPlay() {
        if (mini.playing || !mini.frames.length) return;
        mini.playing = true;
        mini.selectedFile = mini.frames[miniRadarSelectIndex(mini.frames, mini.selectedFile)].file;
        mini.timer = setInterval(() => {
            const i = miniRadarSelectIndex(mini.frames, mini.selectedFile);
            mini.selectedFile = mini.frames[miniRadarNextIndex(i, mini.frames.length)].file;
            showMiniRadarFrame();
        }, MINI_RADAR_PLAY_MS);
    }

    function stopMiniRadarPlay() {
        if (mini.timer) clearInterval(mini.timer);
        mini.timer = null;
        mini.playing = false;
    }

    function hideMiniRadar() {
        stopMiniRadarPlay();
        mini.userPaused = false;
        mini.visible = false;
        mini.frames = [];
        mini.geometry = null;
        mini.selectedFile = null;
        mini.shownFile = null;
        mini.gen++;
        mini.cache.clear();
        const el = document.getElementById('miniRadar');
        if (el) el.hidden = true;
    }

    function applyMiniRadar(msg) {
        if (!msg.visible || !Array.isArray(msg.frames) || !msg.frames.length) {
            hideMiniRadar();
            return;
        }
        mini.visible = true;
        mini.frames = miniRadarOrder(msg.frames);
        if (msg.geometry) mini.geometry = msg.geometry;
        const keep = new Set(mini.frames.map((f) => f.file));
        for (const k of [...mini.cache.keys()]) if (!keep.has(k)) mini.cache.delete(k);
        if (mini.selectedFile && !keep.has(mini.selectedFile)) mini.selectedFile = null;
        const el = document.getElementById('miniRadar');
        if (el) {
            const wasHidden = el.hidden;
            el.hidden = false;
            if (wasHidden) positionMiniRadar(el);
        }
        showMiniRadarFrame();
        mini.frames.forEach((f) => { loadMiniRadarFrame(f); });
        if (!mini.userPaused) startMiniRadarPlay();
    }

    function onMiniRadarAction(act) {
        if (!mini.visible) return;
        if (act === 'clock') {
            mini.userPaused = true;
            stopMiniRadarPlay();
            mini.selectedFile = null;
        } else if (act === 'play') {
            if (mini.playing) {
                mini.userPaused = true;
                stopMiniRadarPlay();
            } else {
                mini.userPaused = false;
                startMiniRadarPlay();
            }
        } else if (act === 'zin') {
            mini.winKm = miniRadarStepWindow(mini.winKm, -1, miniRadarLimit());
        } else if (act === 'zout') {
            mini.winKm = miniRadarStepWindow(mini.winKm, 1, miniRadarLimit());
        } else {
            return;
        }
        showMiniRadarFrame();
    }

    const miniRadarEl = document.getElementById('miniRadar');
    if (miniRadarEl) {
        miniRadarEl.addEventListener('click', (e) => {
            const btn = e.target && e.target.closest ? e.target.closest('[data-act]') : null;
            if (btn) onMiniRadarAction(btn.dataset.act);
        });
    }

    function positionMiniRadar(el) {
        if (window.OverlayPlacement && positionWeatherOverlay()) return;
        const weatherOverlay = document.getElementById('weatherOverlay');
        const weatherHasBR = weatherOverlay && weatherOverlay.classList.contains('anchor-bottom-right');
        el.classList.remove('pos-bottom-right', 'pos-bottom-left', 'pos-top-right', 'pos-top-left');
        el.classList.add(weatherHasBR ? 'pos-bottom-left' : 'pos-bottom-right');
    }

    const ICON_BASE = '/static/images/weather/';

    function handleForecast(data) {
        if (!data || !Array.isArray(data.slots)) return;
        state.forecastSlots = data.slots;
        renderForecast();
    }

    function renderForecast() {
        const el = document.getElementById('weatherForecast');
        if (!el) return;
        const slots = state.forecastSlots;
        if (!slots || !slots.length) { el.classList.add('hidden'); return; }

        const rows = slots.map((s) =>
            `<div class="wf-slot" title="${s.label}">` +
            `<span class="wf-when">${s.when}</span>` +
            `<span class="wf-icon"><img src="${ICON_BASE}${s.key}.svg" width="24" height="24" alt="${s.label}"></span>` +
            (s.wet && s.prob != null ? `<span class="wf-rain">${s.prob}%</span>` : '') +
            `</div>`).join('');
        el.innerHTML = `<div class="wf-slots">${rows}</div>`;
        el.classList.remove('hidden');
        positionWeatherOverlay();
    }

    messageBus.on('weatherData', handleWeather);
    messageBus.on('weatherRadarExtent', handleRadarExtent);
    messageBus.on('weatherForecast', handleForecast);
    messageBus.on('weatherTiles', handleWeatherTile);

    function setTrackRain(trackRain) {
        const tm = F1Unleashed.tiles.trackMap;
        if (tm && tm.setTrackRain) tm.setTrackRain(trackRain || null);
    }

    function handleWeatherTile(data) {
        if (!data || typeof data !== 'object') return;
        const radar = data.miniRadar && typeof data.miniRadar === 'object' ? data.miniRadar : null;
        if (radar) applyMiniRadar(radar);
        if (data.clear) {
            setTrackRain(null);
            updateRainAlert(data.alert || null);
            return;
        }
        if (!data.file) return;
        updateRainAlert(data.alert);
        setTrackRain(data.trackRain);
    }

    const COMPASS_16 = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
                        'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
    const compass16 = (deg) => COMPASS_16[Math.round((deg % 360) / 22.5) % 16];
    const RAIN_DROP_ICON =
        '<img class="rain-alert-icon" src="/static/images/icons/rain-drop.svg" ' +
        'width="36" height="36" alt="">';

    function updateRainAlert(alert) {
        const container = document.getElementById('trackAlerts');
        if (!container) return;
        let el = document.getElementById('rainAlert');
        if (!alert || !alert.rain) { if (el) el.classList.add('hidden'); return; }
        if (!el) {
            el = document.createElement('div');
            el.id = 'rainAlert';
            el.className = 'rain-alert';
            container.appendChild(el);
        }
        el.classList.remove('hidden');
        const put = (msg) => { el.innerHTML = RAIN_DROP_ICON + `<span class="rain-alert-msg">${msg}</span>`; };
        const asText = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        if (alert.over_circuit) { put('Rain detected! Currently over circuit'); return; }
        if (alert.over_text) {
            const over = asText(alert.over_text);
            put(over.startsWith('near ')
                ? `Rain detected! Currently over circuit ${over}`
                : `Rain detected! Currently over ${over}`);
            return;
        }
        const d = alert.distance_m;
        const dist = d < 1000 ? '&lt;1km' : `${(d / 1000).toFixed(1)}km`;
        put(alert.near_corner
            ? `Rain detected! Currently ${dist} ${compass16(alert.bearing_deg)} of ${asText(alert.near_corner)}`
            : `Rain detected! Currently ${dist} ${compass16(alert.bearing_deg)} of circuit edge`);
    }

    messageBus.on('state:reset', () => {
        state.weather = {};
        state.forecastSlots = null;
        setTrackRain(null);
        updateRainAlert(null);
        const fEl = document.getElementById('weatherForecast');
        if (fEl) fEl.classList.add('hidden');
        hideMiniRadar();
        const windEl = document.getElementById('windOverlay');
        if (windEl) windEl.hidden = true;
    });

    const ANCHOR_CLASSES = [
        'anchor-top-left', 'anchor-top-right',
        'anchor-bottom-left', 'anchor-bottom-right',
        'anchor-left-mid', 'anchor-right-mid',
        'anchor-top-mid', 'anchor-bottom-mid',
    ];

    function applyAnchor(overlay, anchor) {
        for (const cls of ANCHOR_CLASSES) overlay.classList.remove(cls);
        overlay.style.left = overlay.style.top = overlay.style.right = overlay.style.bottom = '';
        overlay.style.transform = '';
        overlay.classList.add(anchor);
    }

    function applyRect(overlay, rect) {
        for (const cls of ANCHOR_CLASSES) overlay.classList.remove(cls);
        overlay.style.left = `${rect.left}px`;
        overlay.style.top = `${rect.top}px`;
        overlay.style.right = 'auto';
        overlay.style.bottom = 'auto';
        overlay.style.transform = 'none';
    }

    function renderedTrackWidth(trackSvg) {
        let widest = 0;
        for (const p of trackSvg.querySelectorAll('path.track, path.track-outline')) {
            const m = p.getScreenCTM && p.getScreenCTM();
            if (!m) continue;
            const sw = parseFloat(getComputedStyle(p).strokeWidth);
            if (!(sw > 0)) continue;
            widest = Math.max(widest, sw * Math.sqrt(Math.abs(m.a * m.d - m.b * m.c)));
        }
        return widest;
    }

    function hasAnchorClass(overlay) {
        return ANCHOR_CLASSES.some((cls) => overlay.classList.contains(cls));
    }

    const placementState = { previous: {} };
    const POS_CLASSES = ['pos-top-left', 'pos-top-right', 'pos-bottom-left', 'pos-bottom-right'];

    function trackPolyline(trackSvg, origin) {
        const pts = [];
        for (const p of trackSvg.querySelectorAll('path.track')) {
            const len = p.getTotalLength ? p.getTotalLength() : 0;
            const m = p.getScreenCTM && p.getScreenCTM();
            if (!len || !m) continue;
            const samples = 160;
            for (let i = 0; i < samples; i++) {
                const s = p.getPointAtLength((len * i) / samples).matrixTransform(m);
                pts.push([s.x - origin.left, s.y - origin.top]);
            }
        }
        return pts;
    }

    function placeWithAlgorithm(trackContainer, trackSvg) {
        const OP = window.OverlayPlacement;
        if (!OP) return false;
        const c = trackContainer.getBoundingClientRect();
        const polyline = trackPolyline(trackSvg, c);
        if (polyline.length < 2) return false;
        const specs = [
            { id: 'forecast', el: document.getElementById('weatherOverlay'), pad: 6 },
            { id: 'radar', el: document.getElementById('miniRadar') },
            { id: 'north', el: document.getElementById('trackCompass'), cornersFirst: true },
            { id: 'wind', el: document.getElementById('windOverlay') },
        ];
        const overlays = [];
        for (const spec of specs) {
            if (!spec.el || spec.el.hidden) continue;
            const r = spec.el.getBoundingClientRect();
            if (!r.width || !r.height) continue;
            overlays.push({ id: spec.id, el: spec.el, pad: spec.pad, cornersFirst: spec.cornersFirst,
                            width: r.width, height: r.height });
        }
        if (!overlays.length || overlays[0].id !== 'forecast') return false;
        const result = OP.placeOverlays({
            polyline,
            trackWidth: renderedTrackWidth(trackSvg),
            container: { width: c.width, height: c.height },
            overlays,
            previous: placementState.previous,
        });
        for (const ov of overlays) {
            const res = result[ov.id];
            placementState.previous[ov.id] = res.key;
            for (const cls of POS_CLASSES) ov.el.classList.remove(cls);
            if (res.anchor) applyAnchor(ov.el, res.anchor);
            else applyRect(ov.el, res.rect);
        }
        return true;
    }

    function overlapScore(trackSvg, overlayRect) {
        if (!trackSvg) return 0;
        const paths = trackSvg.querySelectorAll('#track-sectors .track, #track-outline');
        if (!paths.length) return 0;
        let hits = 0;
        for (const p of paths) {
            const len = p.getTotalLength ? p.getTotalLength() : 0;
            if (!len) continue;
            const samples = 60;
            for (let i = 0; i <= samples; i++) {
                const pt = p.getPointAtLength((len * i) / samples);
                const screenPt = pt.matrixTransform(p.getScreenCTM());
                if (screenPt.x >= overlayRect.left && screenPt.x <= overlayRect.right
                        && screenPt.y >= overlayRect.top && screenPt.y <= overlayRect.bottom) {
                    hits++;
                }
            }
        }
        return hits;
    }

    function rectForAnchor(anchor, container, overlaySize) {
        const c = container.getBoundingClientRect();
        const w = overlaySize.width, h = overlaySize.height;
        const pad = 6;
        let left, top;
        switch (anchor) {
            case 'anchor-top-left':     left = c.left + pad;            top = c.top + pad;            break;
            case 'anchor-top-right':    left = c.right - w - pad;       top = c.top + pad;            break;
            case 'anchor-bottom-left':  left = c.left + pad;            top = c.bottom - h - pad;     break;
            case 'anchor-bottom-right': left = c.right - w - pad;       top = c.bottom - h - pad;     break;
            case 'anchor-left-mid':     left = c.left + pad;            top = c.top + (c.height - h) / 2; break;
            case 'anchor-right-mid':    left = c.right - w - pad;       top = c.top + (c.height - h) / 2; break;
            case 'anchor-top-mid':      left = c.left + (c.width - w) / 2; top = c.top + pad;          break;
            case 'anchor-bottom-mid':   left = c.left + (c.width - w) / 2; top = c.bottom - h - pad;   break;
            default: return null;
        }
        return { left, top, right: left + w, bottom: top + h };
    }

    function positionWeatherOverlay() {
        const overlay = document.getElementById('weatherOverlay');
        const trackContainer = document.getElementById('trackMap');
        if (!overlay || !trackContainer) return;
        const trackSvg = trackContainer.querySelector('svg');
        if (!trackSvg) return;
        const overlayRect0 = overlay.getBoundingClientRect();
        if (!overlayRect0.width || !overlayRect0.height) return;
        if (placeWithAlgorithm(trackContainer, trackSvg)) return true;
        const size = { width: overlayRect0.width, height: overlayRect0.height };
        let best = null;
        let bestScore = Infinity;
        for (const anchor of ANCHOR_CLASSES) {
            const r = rectForAnchor(anchor, trackContainer, size);
            if (!r) continue;
            const score = overlapScore(trackSvg, r);
            if (score === 0) { best = anchor; bestScore = 0; break; }
            if (score < bestScore) { best = anchor; bestScore = score; }
        }
        if (best) applyAnchor(overlay, best);
        if (F1Unleashed.tiles.trackMap && F1Unleashed.tiles.trackMap.repositionCompass) {
            F1Unleashed.tiles.trackMap.repositionCompass();
        }
        const windOverlay = document.getElementById('windOverlay');
        if (windOverlay && !windOverlay.hidden) positionWindOverlay(windOverlay);
    }

    const trackMapEl = document.getElementById('trackMap');
    if (trackMapEl && typeof MutationObserver !== 'undefined') {
        const mo = new MutationObserver(() => {
            const svg = trackMapEl.querySelector('svg');
            if (svg) {
                requestAnimationFrame(() => {
                    extractMainTrackDimensions(svg);
                    positionWeatherOverlay();
                });
            }
        });
        mo.observe(trackMapEl, { childList: true, subtree: true });
    }
    window.addEventListener('resize', () => {
        requestAnimationFrame(positionWeatherOverlay);
    });
    window.addEventListener('overlays:relayout', () => {
        requestAnimationFrame(positionWeatherOverlay);
    });
    if (trackMapEl && typeof ResizeObserver !== 'undefined') {
        new ResizeObserver(() => requestAnimationFrame(positionWeatherOverlay)).observe(trackMapEl);
    }

})();
