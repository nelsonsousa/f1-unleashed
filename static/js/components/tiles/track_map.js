(function() {
    const messageBus = F1Unleashed.messageBus;
    const state = {
        trackSvg: null,
        carMarkersGroup: null,
        markerOverlay: null,
        origViewBox: null,
        rainOverlay: null,
        rainCanvas: null,
        rainRenderer: null,
        trackRain: null,
        overlayRO: null,
        carMarkers: {},
        driverInfo: {},
        driverStatus: {},
        markerRadius: 50,
        markerFontSize: 40,
        markerStrokeWidth: 8,
        location: null,
        lastFlashColour: null,
        year: null,
        cacheKey: null,
        rotationDeg: 0,
        northHeadingDeg: null,
        trackMetadata: null,
        calibration: null,
        mapFetchInFlight: false,
        centrelineSource: null,
        centrelineStations: null,
        centrelineMatrix: null,
    };

    const TARGET_MARKER_RADIUS_PX = 12.5;
    function cssPx(name, fallback) {
        const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));
        return Number.isFinite(v) ? v : fallback;
    }
    function setLineWidths(svg, unitsPerPx, mini) {
        const trackPx = cssPx('--track-line-px', 3.5);
        const outlinePx = cssPx('--track-outline-px', 3.875);
        const edgePx = mini ? cssPx('--mini-edge-px', 1.5) : outlinePx;
        const trackW = trackPx * unitsPerPx;
        const sectorW = Math.max(trackW, cssPx('--track-width-units', 15) - edgePx * unitsPerPx);
        svg.style.setProperty('--tm-track-w', trackW.toFixed(3));
        svg.style.setProperty('--tm-outline-w', (outlinePx * unitsPerPx).toFixed(3));
        svg.style.setProperty('--tm-sector-w', sectorW.toFixed(3));
        svg.style.setProperty('--tm-sector-outline-w', (sectorW + (outlinePx - trackPx) * unitsPerPx).toFixed(3));
        if (mini) svg.style.setProperty('--tm-edge-w', (edgePx * unitsPerPx).toFixed(3));
        const markerW = cssPx('--track-width-units', 15) + edgePx * unitsPerPx;
        svg.style.setProperty('--tm-marker-w', markerW.toFixed(3));
        layoutStartFinish(svg, markerW);
    }

    function layoutStartFinish(svg, width) {
        const cols = Math.max(1, Math.round(cssPx('--sf-cols', 3)));
        const rows = Math.max(1, Math.round(cssPx('--sf-rows', 3)));
        const thickness = width / cols * rows;
        const NS = 'http://www.w3.org/2000/svg';
        for (const el of svg.querySelectorAll('.track-marker.start-finish')) {
            let g = el;
            if (el.tagName !== 'g') {
                g = document.createElementNS(NS, 'g');
                g.setAttribute('class', 'track-marker start-finish sf-checker');
                g.setAttribute('transform', el.getAttribute('transform'));
                el.replaceWith(g);
            }
            g.replaceChildren();
            const w = width / cols;
            const h = thickness / rows;
            for (let r = 0; r < rows; r++) {
                for (let c = 0; c < cols; c++) {
                    const sq = document.createElementNS(NS, 'rect');
                    sq.setAttribute('class', (r + c) % 2 === 0 ? 'sf-cell-dark' : 'sf-cell-light');
                    sq.setAttribute('x', (-width / 2 + c * w).toFixed(3));
                    sq.setAttribute('y', (-thickness / 2 + r * h).toFixed(3));
                    sq.setAttribute('width', w.toFixed(3));
                    sq.setAttribute('height', h.toFixed(3));
                    g.appendChild(sq);
                }
            }
        }
    }

    function reportMapStatus(event, data) {
        if (F1Unleashed.tiles.mapStatus) F1Unleashed.tiles.mapStatus.report(event, data);
    }

    function refreshMapStatus() {
        if (F1Unleashed.tiles.mapStatus) F1Unleashed.tiles.mapStatus.refresh();
    }

    const COMPASS_R = 12;
    const COMPASS_TICK_LEN = 3;
    const COMPASS_CX = 18;
    const COMPASS_CY = 19;

    function ensureCompassOverlay() {
        const trackMap = document.getElementById('trackMap');
        if (!trackMap) return null;
        let el = document.getElementById('trackCompass');
        if (el) return el;

        el = document.createElementNS(_SVGNS, 'svg');
        el.id = 'trackCompass';
        el.setAttribute('class', 'track-compass');
        el.setAttribute('viewBox', '0 0 36 36');
        el.setAttribute('aria-hidden', 'true');
        el.hidden = true;

        const rotor = document.createElementNS(_SVGNS, 'g');
        rotor.id = 'trackCompassRotor';
        el.appendChild(rotor);

        const label = document.createElementNS(_SVGNS, 'text');
        label.setAttribute('class', 'compass-n-label');
        label.setAttribute('x', COMPASS_CX);
        label.setAttribute('y', COMPASS_CY - COMPASS_R - 3);
        label.setAttribute('text-anchor', 'middle');
        label.textContent = 'N';
        rotor.appendChild(label);

        const ring = document.createElementNS(_SVGNS, 'circle');
        ring.setAttribute('class', 'compass-ring');
        ring.setAttribute('cx', COMPASS_CX);
        ring.setAttribute('cy', COMPASS_CY);
        ring.setAttribute('r', COMPASS_R);
        rotor.appendChild(ring);

        [0, 90, 180, 270].forEach(deg => {
            const rad = (deg - 90) * Math.PI / 180;
            const ox = Math.cos(rad), oy = Math.sin(rad);
            const tick = document.createElementNS(_SVGNS, 'line');
            tick.setAttribute('class', 'compass-tick');
            tick.setAttribute('x1', (COMPASS_CX + ox * COMPASS_R).toFixed(2));
            tick.setAttribute('y1', (COMPASS_CY + oy * COMPASS_R).toFixed(2));
            tick.setAttribute('x2', (COMPASS_CX + ox * (COMPASS_R - COMPASS_TICK_LEN)).toFixed(2));
            tick.setAttribute('y2', (COMPASS_CY + oy * (COMPASS_R - COMPASS_TICK_LEN)).toFixed(2));
            rotor.appendChild(tick);
        });

        const needle = document.createElementNS(_SVGNS, 'polygon');
        needle.id = 'trackCompassNeedle';
        needle.setAttribute('class', 'compass-needle');
        const nl = COMPASS_R - 2;
        needle.setAttribute('points', `0,${-nl} 2.6,5 0,2.4 -2.6,5`);
        needle.setAttribute('transform', `translate(${COMPASS_CX}, ${COMPASS_CY})`);
        rotor.appendChild(needle);

        trackMap.appendChild(el);
        return el;
    }

    function updateCompassHeading(deg) {
        const el = ensureCompassOverlay();
        if (!el) return;
        const wasHidden = el.hidden;
        el.hidden = false;
        const rotor = document.getElementById('trackCompassRotor');
        if (rotor) {
            rotor.setAttribute('transform',
                `rotate(${deg.toFixed(1)}, ${COMPASS_CX}, ${COMPASS_CY})`);
        }

        if (window.OverlayPlacement) {
            if (wasHidden) window.dispatchEvent(new Event('overlays:relayout'));
            return;
        }
        const weatherOverlay = document.getElementById('weatherOverlay');
        const weatherHasLeft = weatherOverlay && weatherOverlay.classList.contains('anchor-top-left');
        el.classList.toggle('pos-top-left', !weatherHasLeft);
        el.classList.toggle('pos-top-right', weatherHasLeft);
    }

    function normalizeLocation(name) {
        return name.normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/\s+/g, '_');
    }

    const MAP_FETCH_MAX_RETRIES = 12;
    const MAP_FETCH_RETRY_MS = 10000;

    function loadTrackSvg(location) {
        state.location = location;
        if (!state.year || !state.cacheKey) {
            F1Unleashed.log.warn('Track map: year/cacheKey not yet known from state:full, cannot load track map');
            return;
        }
        fetchTrackMap(0);
    }

    function applyTrackSvg(svgText) {
        const parser = new DOMParser();
        const svgDoc = parser.parseFromString(svgText, 'image/svg+xml');
        const svgElement = svgDoc.querySelector('svg');
        if (!svgElement) return;

        const trackMap = document.getElementById('trackMap');
        if (trackMap) {
                trackMap.innerHTML = '';
                svgElement.classList.add('track-base-layer');
                trackMap.appendChild(svgElement);
                state.trackSvg = svgElement;
                cacheCentrelineGeometry(svgElement);

                state.origViewBox = svgElement.getAttribute('viewBox');

                const viewBox = svgElement.getAttribute('viewBox');
                if (viewBox) {
                    const vbParts = viewBox.split(/\s+/).map(Number);
                    const rendered = svgElement.getBoundingClientRect();
                    const pxPerUnit = Math.min(rendered.width / vbParts[2], rendered.height / vbParts[3]);
                    const f1PerPx = 1 / pxPerUnit;

                    state.markerRadius = TARGET_MARKER_RADIUS_PX * f1PerPx;
                    state.markerFontSize = (TARGET_MARKER_RADIUS_PX * 0.9) * f1PerPx;
                    state.markerStrokeWidth = f1PerPx;

                    setLineWidths(svgElement, f1PerPx);
                }

                buildTrackOverlays(trackMap, svgElement);

                const calibrating = document.getElementById('trackCalibrating');
                if (calibrating) calibrating.style.display = 'none';

                if (typeof state.northHeadingDeg === 'number') {
                    updateCompassHeading(state.northHeadingDeg);
                }

                if (_mini.pending) mountMini(_mini.pending);
                reportMapStatus('mapLoaded');
                refreshMapStatus();
        }
    }

    async function fetchTrackMapFromUrl(url) {
        try {
            const response = await fetch(url);
            if (!response.ok) return;
            applyTrackSvg(await response.text());
        } catch (e) {
            F1Unleashed.log.warn('Failed to load track SVG:', e);
        }
    }

    async function fetchTrackMap(attempt) {
        const base = `/api/v1/tracks/${state.year}/${state.cacheKey}`;
        state.mapFetchInFlight = true;
        try {
            const response = await fetch(`${base}/map`);
            if (response.status === 404) {
                let buildable = false;
                try {
                    const body = await response.json();
                    buildable = !!body.buildable;
                } catch (e) {   }
                if (buildable && attempt < MAP_FETCH_MAX_RETRIES) {
                    setTimeout(() => fetchTrackMap(attempt + 1), MAP_FETCH_RETRY_MS);
                } else {
                    reportMapStatus('mapMissing');
                }
                return;
            }
            if (!response.ok) {
                reportMapStatus('mapMissing');
                return;
            }
            applyTrackSvg(await response.text());
            if (!state.trackMetadata) await fetchTrackMetadataFromUrl(`${base}/metadata`);
        } catch (e) {
            F1Unleashed.log.warn('Failed to load track SVG:', e);
            reportMapStatus('mapMissing');
        } finally {
            state.mapFetchInFlight = false;
        }
    }

    async function fetchTrackMetadataFromUrl(url) {
        try {
            const response = await fetch(url);
            if (!response.ok) return;
            state.trackMetadata = await response.json();
            reportMapStatus('storedCalibration', state.trackMetadata && state.trackMetadata.calibration);
        } catch (e) {
            F1Unleashed.log.warn('Failed to load track metadata:', e);
        }
    }

    function cacheCentrelineGeometry(svgElement) {
        const g = svgElement.querySelector('g.track');
        state.centrelineMatrix = (g && g.transform.baseVal.numberOfItems)
            ? g.transform.baseVal.consolidate().matrix : null;
    }

    function metadataCentreline() {
        const meta = state.trackMetadata;
        if (!meta || !Array.isArray(meta.centreline_points_pdf)) return null;
        if (state.centrelineSource === meta) return state.centrelineStations;
        const pts = meta.centreline_points_pdf;
        const n = pts.length;
        if (n < 2) return null;
        const cum = new Float64Array(n + 1);
        for (let i = 0; i < n; i++) {
            const a = pts[i], b = pts[(i + 1) % n];
            cum[i + 1] = cum[i] + Math.hypot(b[0] - a[0], b[1] - a[1]);
        }
        state.centrelineSource = meta;
        state.centrelineStations = { pts, cum, total: cum[n] };
        return state.centrelineStations;
    }

    function dpToXY(dp) {
        const cl = metadataCentreline();
        if (!cl || !cl.total) return null;
        const target = ((((dp % 100) + 100) % 100) / 100) * cl.total;
        let lo = 0, hi = cl.pts.length - 1;
        while (lo < hi) {
            const mid = (lo + hi + 1) >> 1;
            if (cl.cum[mid] <= target) lo = mid; else hi = mid - 1;
        }
        const a = cl.pts[lo], b = cl.pts[(lo + 1) % cl.pts.length];
        const seg = cl.cum[lo + 1] - cl.cum[lo];
        const t = seg > 0 ? (target - cl.cum[lo]) / seg : 0;
        const x = a[0] + t * (b[0] - a[0]), y = a[1] + t * (b[1] - a[1]);
        const m = state.centrelineMatrix;
        if (!m) return { x, y };
        return { x: m.a * x + m.c * y + m.e, y: m.b * x + m.d * y + m.f };
    }

    function carToXY(x, y) {
        const cal = state.calibration, meta = state.trackMetadata;
        if (!cal || !meta || !meta.svg_to_meters || !Number.isFinite(x) || !Number.isFinite(y)) return null;
        const a = cal.rotation_deg * Math.PI / 180;
        const cos = Math.cos(a), sin = Math.sin(a), px = x / 10, py = y / 10;
        const mx = cal.scale * (cos * px - sin * py) + cal.tx;
        const my = cal.scale * (sin * px + cos * py) + cal.ty;
        const ux = mx / meta.svg_to_meters, uy = my / meta.svg_to_meters;
        const m = state.centrelineMatrix;
        if (!m) return { x: ux, y: uy };
        return { x: m.a * ux + m.c * uy + m.e, y: m.b * ux + m.d * uy + m.f };
    }

    function getContrastColor(hex) {
        const r = parseInt(hex.slice(1, 3), 16);
        const g = parseInt(hex.slice(3, 5), 16);
        const b = parseInt(hex.slice(5, 7), 16);
        return (0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.5 ? '#000' : '#fff';
    }

    function removeCarMarker(num) {
        const marker = state.carMarkers[num];
        if (marker) {
            marker.remove();
            delete state.carMarkers[num];
        }
    }

    const _SVGNS = 'http://www.w3.org/2000/svg';

    function makeAlignedLayer(trackSvg, className, groupId) {
        const svg = document.createElementNS(_SVGNS, 'svg');
        svg.setAttribute('viewBox', trackSvg.getAttribute('viewBox') || '0 0 100 100');
        svg.setAttribute('class', className);
        if (className === 'track-rain-layer') {

            svg.setAttribute('preserveAspectRatio', 'none');
        }
        const group = document.createElementNS(_SVGNS, 'g');
        group.setAttribute('id', groupId);
        svg.appendChild(group);
        return { svg, group };
    }

    function buildTrackOverlays(container, trackSvg) {
        const rain = makeAlignedLayer(trackSvg, 'track-rain-layer', 'weather-contours');
        const mark = makeAlignedLayer(trackSvg, 'track-marker-layer', 'car-markers-overlay');
        container.appendChild(rain.svg);
        container.appendChild(mark.svg);
        state.rainOverlay = rain.svg;
        buildRainRenderer(container);
        state.markerOverlay = mark.svg; state.carMarkersGroup = mark.group;
        state.carMarkers = {};
        mark.group.addEventListener('click', (e) => {
            const mk = e.target.closest('.car-marker');
            if (mk && F1Unleashed.tiles.dashboard) F1Unleashed.tiles.dashboard.focus(mk.dataset.driver);
        });
        syncOverlayBoxes();
        if (state.overlayRO) state.overlayRO.disconnect();
        state.overlayRO = new ResizeObserver(syncOverlayBoxes);
        state.overlayRO.observe(container);
    }

    function syncOverlayBoxes() {
        const trk = state.trackSvg, cont = document.getElementById('trackMap');
        if (!trk || !cont) return;
        const cr = cont.getBoundingClientRect(), tr = trk.getBoundingClientRect();

        if (state.markerOverlay) {
            state.markerOverlay.style.setProperty('--ov-left', (tr.left - cr.left).toFixed(1) + 'px');
            state.markerOverlay.style.setProperty('--ov-top', (tr.top - cr.top).toFixed(1) + 'px');
            state.markerOverlay.style.setProperty('--ov-w', tr.width.toFixed(1) + 'px');
            state.markerOverlay.style.setProperty('--ov-h', tr.height.toFixed(1) + 'px');
        }
        if (state.rainOverlay) {
            const tileEl = cont.closest('.track-map-content') || cont;
            const tr2 = tileEl.getBoundingClientRect();
            state.rainOverlay.style.setProperty('--ov-left', (tr2.left - cr.left).toFixed(1) + 'px');
            state.rainOverlay.style.setProperty('--ov-top', (tr2.top - cr.top).toFixed(1) + 'px');
            state.rainOverlay.style.setProperty('--ov-w', tr2.width.toFixed(1) + 'px');
            state.rainOverlay.style.setProperty('--ov-h', tr2.height.toFixed(1) + 'px');
            const vb = (trk.getAttribute('viewBox') || '').split(/\s+/).map(Number);
            let rainBox = null;
            if (vb.length === 4 && tr.width > 0) {
                const s = tr.width / vb[2];
                rainBox = [vb[0] - (tr.left - tr2.left) / s, vb[1] - (tr.top - tr2.top) / s, tr2.width / s, tr2.height / s];
                state.rainOverlay.setAttribute('viewBox', rainBox.join(' '));
            }
            if (state.rainCanvas) {
                for (const [k, v] of [['--ov-left', tr2.left - cr.left], ['--ov-top', tr2.top - cr.top],
                                      ['--ov-w', tr2.width], ['--ov-h', tr2.height]]) {
                    state.rainCanvas.style.setProperty(k, v.toFixed(1) + 'px');
                }
            }
            if (state.rainRenderer) {
                state.rainRenderer.setView(rainBox ? {
                    width: tr2.width, height: tr2.height, viewBox: rainBox, matrix: state.centrelineMatrix,
                } : null);
            }
        }
    }

    function trackMapVisible() {
        if (typeof document !== 'undefined' && document.hidden) return false;
        const cont = document.getElementById('trackMap');
        if (!cont) return false;
        const tileEl = cont.closest('.track-map-content') || cont;
        const r = tileEl.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }

    function buildRainRenderer(container) {
        if (state.rainRenderer) state.rainRenderer.destroy();
        state.rainRenderer = null;
        state.rainCanvas = null;
        const RD = window.RainDroplets;
        if (!RD || typeof requestAnimationFrame !== 'function') return;
        const canvas = document.createElement('canvas');
        canvas.setAttribute('class', 'track-rain-canvas');
        canvas.setAttribute('aria-hidden', 'true');
        container.appendChild(canvas);
        state.rainCanvas = canvas;
        state.rainRenderer = RD.createRenderer({
            canvas,
            raf: (fn) => requestAnimationFrame(fn),
            caf: (h) => cancelAnimationFrame(h),
            isVisible: trackMapVisible,
            dpr: window.devicePixelRatio || 1,
        });
        state.rainRenderer.setRain(state.trackRain);
    }

    function setTrackRain(trackRain) {
        state.trackRain = trackRain && typeof trackRain === 'object' ? trackRain : null;
        if (state.rainRenderer) state.rainRenderer.setRain(state.trackRain);
    }

    if (typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('visibilitychange', () => {
            if (state.rainRenderer) state.rainRenderer.refresh();
        });
    }
    if (typeof window !== 'undefined' && window.addEventListener) {
        window.addEventListener('pagehide', () => {
            if (state.rainRenderer) state.rainRenderer.destroy();
            state.rainRenderer = null;
        });
    }

    function updateCarMarker(num, x, y) {
        const status = state.driverStatus[num];
        if (status === 'RET' || status === 'STOP') {
            removeCarMarker(num);
            return;
        }
        const info = state.driverInfo[num] || {};
        const color = info.color || F1Unleashed.colors.defaultCar;
        const tla = info.tla || num;

        let marker = state.carMarkers[num];
        if (!marker && state.carMarkersGroup) {
            marker = createCarMarker(num, color, tla);
            state.carMarkers[num] = marker;
            state.carMarkersGroup.appendChild(marker);
        }
        if (marker) {
            marker.setAttribute('transform', `translate(${x.toFixed(1)}, ${y.toFixed(1)})`);
        }
    }

    function createCarMarker(num, color, tla) {
        const g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
        g.setAttribute('class', 'car-marker');
        g.setAttribute('data-driver', num);
        g.style.cursor = 'pointer';

        const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
        circle.setAttribute('r', state.markerRadius);
        circle.setAttribute('fill', color);
        circle.setAttribute('stroke', '#ffffff');
        circle.setAttribute('stroke-width', state.markerStrokeWidth);
        g.appendChild(circle);

        const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        text.setAttribute('fill', getContrastColor(color));
        text.setAttribute('font-size', state.markerFontSize);
        text.setAttribute('text-anchor', 'middle');
        text.setAttribute('dominant-baseline', 'central');
        text.textContent = tla;
        g.appendChild(text);

        return g;
    }

    const MINI_ZOOM = 10;
    const MINI_MARKER_STROKE_PX = 1;
    const MINI_SMOOTH = 0.18;
    const _mini = { container: null, pan: null, trackSvg: null, markerSvg: null, markerGroup: null,
                    markers: {}, focus: null, vb: null, s: 0, cw: 0, ch: 0,
                    pending: null, sm: {}, ro: null };

    const SVGNS = 'http://www.w3.org/2000/svg';

    function mountMini(container) {
        if (!container) return;
        if (!state.trackSvg) { _mini.pending = container; return; }
        _mini.pending = null;
        const vbStr = state.origViewBox || state.trackSvg.getAttribute('viewBox') || '0 0 100 100';
        const vb = vbStr.split(/\s+/).map(Number);

        const trackSvg = state.trackSvg.cloneNode(true);
        trackSvg.classList.add('mini-map', 'mini-track-layer');
        trackSvg.setAttribute('viewBox', vbStr);
        const oldMarkers = trackSvg.querySelector('#car-markers');
        if (oldMarkers) oldMarkers.remove();

        const markerSvg = document.createElementNS(SVGNS, 'svg');
        markerSvg.setAttribute('viewBox', vb.join(' '));
        markerSvg.setAttribute('class', 'mini-marker-layer');
        const markerGroup = document.createElementNS(SVGNS, 'g');
        markerSvg.appendChild(markerGroup);

        const pan = document.createElement('div');
        pan.className = 'mini-pan';
        pan.appendChild(trackSvg);
        pan.appendChild(markerSvg);
        container.innerHTML = ''; container.appendChild(pan);

        _mini.container = container; _mini.pan = pan; _mini.trackSvg = trackSvg;
        _mini.markerSvg = markerSvg; _mini.markerGroup = markerGroup; _mini.markers = {};
        _mini.vb = vb;

        layoutMini();
        if (_mini.ro) _mini.ro.disconnect();
        _mini.ro = new ResizeObserver(layoutMini);
        _mini.ro.observe(container);
    }

    function layoutMini() {
        if (!_mini.pan || !_mini.vb) return;
        const cw = _mini.container.clientWidth, ch = _mini.container.clientHeight;
        if (!cw || !ch) return;
        const vw = _mini.vb[2], vh = _mini.vb[3];
        const s = MINI_ZOOM * Math.min(cw / vw, ch / vh);
        _mini.cw = cw; _mini.ch = ch; _mini.s = s;
        const unit = 1 / s;
        setLineWidths(_mini.trackSvg, unit, true);
        for (const num in _mini.markers) styleMiniMarker(_mini.markers[num], unit);
        _mini.pan.style.setProperty('--mini-w', (vw * s).toFixed(1) + 'px');
        _mini.pan.style.setProperty('--mini-h', (vh * s).toFixed(1) + 'px');
    }

    function unmountMini() {
        if (_mini.ro) { _mini.ro.disconnect(); _mini.ro = null; }
        if (_mini.container) _mini.container.innerHTML = '';
        _mini.container = _mini.pan = _mini.trackSvg = _mini.markerSvg = _mini.markerGroup = null;
        _mini.vb = null; _mini.markers = {}; _mini.sm = {};
    }
    function setMiniFocus(num) {
        _mini.focus = num || null;
    }

    function createMiniMarker(color, tla) {
        const g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
        g.setAttribute('class', 'car-marker');
        const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
        circle.setAttribute('fill', color);
        circle.setAttribute('stroke', '#ffffff');
        g.appendChild(circle);
        const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        text.setAttribute('fill', getContrastColor(color));
        text.setAttribute('text-anchor', 'middle');
        text.setAttribute('dominant-baseline', 'central');
        text.textContent = tla;
        g.appendChild(text);
        styleMiniMarker(g, _mini.s ? 1 / _mini.s : 1);
        return g;
    }
    function styleMiniMarker(g, unit) {
        const circle = g.querySelector('circle'), text = g.querySelector('text');
        const radiusPx = cssPx('--mini-marker-radius-px', 15.625);
        circle.setAttribute('r', (radiusPx * unit).toFixed(3));
        circle.setAttribute('stroke-width', (MINI_MARKER_STROKE_PX * unit).toFixed(3));
        text.setAttribute('font-size', (radiusPx * 0.9 * unit).toFixed(3));
    }
    function removeMiniMarker(num) {
        const m = _mini.markers[num];
        if (m) { m.remove(); delete _mini.markers[num]; }
    }
    function updateMiniMarker(num, x, y) {
        const info = state.driverInfo[num] || {};
        let m = _mini.markers[num];
        if (!m && _mini.markerGroup) {
            m = createMiniMarker(info.color || F1Unleashed.colors.defaultCar, info.tla || num);
            _mini.markers[num] = m; _mini.markerGroup.appendChild(m);
        }
        if (m) m.setAttribute('transform', `translate(${x.toFixed(1)}, ${y.toFixed(1)})`);
    }

    function miniSmoothed(num, t) {
        const p = markerXYAt(posBuf[num], t);
        if (!p) return null;
        const s = _mini.sm[num];
        if (!s) { _mini.sm[num] = { x: p.x, y: p.y }; return _mini.sm[num]; }
        s.x += MINI_SMOOTH * (p.x - s.x);
        s.y += MINI_SMOOTH * (p.y - s.y);
        return s;
    }

    function renderMini(t) {
        if (!_mini.pan || !_mini.markerGroup) return;
        for (const num in posBuf) {
            const buf = posBuf[num]; if (!buf.length) continue;
            const st = state.driverStatus[num];
            if (st === 'RET' || st === 'STOP') { removeMiniMarker(num); delete _mini.sm[num]; continue; }
            const s = miniSmoothed(num, t);
            if (!s) continue;
            updateMiniMarker(num, s.x, s.y);
        }
        for (const num in _mini.markers) if (!posBuf[num]) { removeMiniMarker(num); delete _mini.sm[num]; }
        const fp = _mini.focus && _mini.sm[_mini.focus];
        if (fp && _mini.s) {
            const tx = _mini.cw / 2 - (fp.x - _mini.vb[0]) * _mini.s;
            const ty = _mini.ch / 2 - (fp.y - _mini.vb[1]) * _mini.s;
            _mini.pan.style.setProperty('--mtx', tx.toFixed(2) + 'px');
            _mini.pan.style.setProperty('--mty', ty.toFixed(2) + 'px');
        }
        syncMiniFlags();
    }

    function syncMiniFlags() {
        if (!_mini.trackSvg || !state.trackSvg) return;
        const a = state.trackSvg.querySelector('g.track'), b = _mini.trackSvg.querySelector('g.track');
        if (a && b) {
            b.classList.toggle('flag-blink', a.classList.contains('flag-blink'));
            b.classList.toggle('flag-solid', a.classList.contains('flag-solid'));
            const col = a.style.getPropertyValue('--flag-color');
            if (col) b.style.setProperty('--flag-color', col);
        }
        const yellowSectors = new Set();
        state.trackSvg.querySelectorAll('.marshall-sector-outline.sector-yellow-outline').forEach(p => {
            const label = p.getAttribute('data-sector');
            if (label) yellowSectors.add(label);
        });
        _mini.trackSvg.querySelectorAll('.marshall-sector-outline, .marshall-sector').forEach(p => {
            const on = yellowSectors.has(p.getAttribute('data-sector'));
            p.classList.toggle(p.classList.contains('marshall-sector') ? 'sector-yellow' : 'sector-yellow-outline', on);
        });
    }

    let _flashGen = 0;

    function clearTrackColour() {
        if (!state.trackSvg) return;
        const group = state.trackSvg.querySelector('g.track');
        if (group) group.classList.remove('flag-blink', 'flag-solid');
    }

    function flashTrack(color, pulses, onMs, offMs, holdSolid) {
        if (!state.trackSvg) return;
        const group = state.trackSvg.querySelector('g.track');
        const elements = [group].filter(Boolean);
        if (!elements.length) return;

        const gen = ++_flashGen;
        let remaining = pulses;
        const apply = () => {
            if (gen !== _flashGen) return;
            elements.forEach(el => {
                el.style.setProperty('--flag-color', color);
                el.classList.add('flag-blink');
            });
        };
        const applySolid = () => {
            if (gen !== _flashGen) return;
            elements.forEach(el => {
                el.style.setProperty('--flag-color', color);
                el.classList.remove('flag-blink');
                el.classList.add('flag-solid');
            });
        };
        const clear = () => {
            if (gen !== _flashGen) return;
            elements.forEach(el => el.classList.remove('flag-blink'));
        };
        function on() {
            if (gen !== _flashGen) return;
            if (remaining <= 0) { if (holdSolid) applySolid(); return; }
            apply();
            setTimeout(off, onMs);
        }
        function off() {
            if (gen !== _flashGen) return;
            clear();
            remaining--;
            if (remaining > 0) setTimeout(on, offMs);
            else if (holdSolid) setTimeout(applySolid, offMs);
        }
        on();
    }

    const POS_LAG_MS = 500;
    const posBuf = {};

    function handlePosition(topic, data, offsetMs) {
        if (!data || typeof data !== 'object' || offsetMs == null) return;
        const num = topic.split(':')[1];
        if (!num) return;
        const dp = Number.isFinite(data.dp) ? data.dp : data.mdp;
        if (data.valid === false || (!data.far && (typeof dp !== 'number' || !Number.isFinite(dp)))) {
            removeCarMarker(num);
            delete posBuf[num];
            return;
        }
        const buf = posBuf[num] || (posBuf[num] = []);
        if (buf.length && offsetMs <= buf[buf.length - 1].t) return;
        const sample = { t: offsetMs, x: data.x, y: data.y, dp };
        if (!Number.isFinite(data.dp)) sample.offBand = true;
        buf.push(sample);
    }

    let _clockAnchorWallMs = null, _clockAnchorVal = null;

    function renderNowMs() {
        const ct = messageBus.clockTime, st = messageBus.startTime;
        if (!ct || !st) return null;
        const ctMs = ct.getTime();
        if (ctMs !== _clockAnchorVal) {
            _clockAnchorVal = ctMs;
            _clockAnchorWallMs = performance.now();
        }
        let extrapolated = ctMs;
        if (messageBus.isPlaying) {
            extrapolated += (performance.now() - _clockAnchorWallMs) * (messageBus.speed || 1);
        }
        return (extrapolated - st.getTime()) - POS_LAG_MS;
    }

    function interpDpAt(buf, t) {
        if (t <= buf[0].t) return buf[0].dp;
        const last = buf[buf.length - 1];
        if (t >= last.t) return last.dp;
        for (let i = buf.length - 1; i > 0; i--) {
            const a = buf[i - 1], b = buf[i];
            if (a.t <= t) {
                const f = (t - a.t) / (b.t - a.t);
                let delta = b.dp - a.dp;
                if (delta > 50) delta -= 100;
                else if (delta < -50) delta += 100;
                return ((a.dp + delta * f) % 100 + 100) % 100;
            }
        }
        return buf[0].dp;
    }

    function sampleXY(sample) {
        const own = sample.offBand ? carToXY(sample.x, sample.y) : null;
        return own || (Number.isFinite(sample.dp) ? dpToXY(sample.dp) : null);
    }

    function markerXYAt(buf, t) {
        const next = buf.findIndex((s) => s.t > t);
        const a = buf[next < 0 ? buf.length - 1 : Math.max(next - 1, 0)];
        const b = next > 0 ? buf[next] : a;
        if (!a.offBand && !b.offBand) return dpToXY(interpDpAt(buf, t));
        const p = sampleXY(a), q = sampleXY(b);
        if (!p || !q) return null;
        const f = b.t > a.t ? (t - a.t) / (b.t - a.t) : 0;
        return { x: p.x + f * (q.x - p.x), y: p.y + f * (q.y - p.y) };
    }

    function animateMarkers() {
        const t = renderNowMs();
        if (t !== null) {
            for (const num in posBuf) {
                const buf = posBuf[num];
                if (!buf.length) continue;
                const xy = markerXYAt(buf, t);
                if (xy) updateCarMarker(num, xy.x, xy.y);
                while (buf.length >= 2 && buf[1].t <= t) buf.shift();
            }
            renderMini(t);
        }
        requestAnimationFrame(animateMarkers);
    }
    requestAnimationFrame(animateMarkers);

    function paintMarker(marker, { tla, color }) {
        marker.querySelector('circle').setAttribute('fill', color);
        const text = marker.querySelector('text');
        text.setAttribute('fill', getContrastColor(color));
        text.textContent = tla;
    }

    function handleDriverList(data) {
        if (!data || typeof data !== 'object') return;
        for (const [num, info] of Object.entries(data)) {
            state.driverInfo[num] = {
                tla: info.tla || num,
                color: info.color || F1Unleashed.colors.defaultCar,
            };
            for (const marker of [state.carMarkers[num], _mini.markers[num]]) {
                if (marker) paintMarker(marker, state.driverInfo[num]);
            }
        }
    }

    const FLASH_COLOUR = { green: 'green', red: 'red', sc: 'yellow', vsc: 'yellow' };

    function handleTrackStatus(data) {
        if (!data || typeof data !== 'object') return;
        const colour = FLASH_COLOUR[data.status] || null;
        if (colour === state.lastFlashColour) return;
        state.lastFlashColour = colour;
        _flashGen++;
        clearTrackColour();
        const blinkMs = cssPx('--flag-blink-ms', 500);
        const blinkCount = cssPx('--flag-blink-count', 2);
        if (messageBus.restoring) {
            if (data.status === 'red') flashTrack('var(--flag-red)', 0, blinkMs, blinkMs, true);
            else if (colour === 'yellow') flashTrack('var(--flag-yellow)', 0, blinkMs, blinkMs, true);
            return;
        }
        if (data.status === 'red') {
            flashTrack('var(--flag-red)', blinkCount, blinkMs, blinkMs, true);
        } else if (data.status === 'sc' || data.status === 'vsc') {
            flashTrack('var(--flag-yellow)', blinkCount, blinkMs, blinkMs, true);
        } else if (data.status === 'green') {
            flashTrack('#00ff00', 1, 1000, 0, false);
        }
    }

    function handleYellowFlag(data) {
        if (!state.trackSvg) return;
        const sectors = new Set(Array.isArray(data) ? data.map(n => String(n)) : []);
        state.trackSvg.querySelectorAll('.marshall-sector-outline, .marshall-sector').forEach(p => {
            const match = (p.getAttribute('data-sector') || '').match(/\d+/);
            p.classList.toggle(p.classList.contains('marshall-sector') ? 'sector-yellow' : 'sector-yellow-outline', !!match && sectors.has(match[0]));
        });
    }

    messageBus.on('session:loaded', (d) => {
        state.year = (d && d.year) || null;
        state.cacheKey = (d && d.cacheKey) || null;
    });

    messageBus.on('trackCircuit', (name) => {
        if (name && !state.location) {
            loadTrackSvg(name);
        }
    });

    messageBus.on('trackCalibration', (data) => {
        if (data && ['rotation_deg', 'scale', 'tx', 'ty'].every((k) => Number.isFinite(data[k]))) {
            state.calibration = data;
        }
        if (data && typeof data.northHeadingDeg === 'number') {
            state.northHeadingDeg = data.northHeadingDeg;
            updateCompassHeading(data.northHeadingDeg);
        }
    });

    messageBus.on('trackMapBuild', (data) => {
        if (!data || data.state !== 'idle') return;
        if (state.trackSvg || state.mapFetchInFlight || !state.location || !state.year || !state.cacheKey) return;
        fetchTrackMap(MAP_FETCH_MAX_RETRIES);
    });

    messageBus.on('trackGeometry', (data) => {
        if (data && data.url) fetchTrackMapFromUrl(data.url);
    });

    messageBus.on('trackMetadata', (data) => {
        if (data && data.url) fetchTrackMetadataFromUrl(data.url);
    });

    messageBus.on('livePosition:', handlePosition);
    messageBus.on('driverList', handleDriverList);
    messageBus.on('trackStatus', handleTrackStatus);
    messageBus.on('yellowFlag', handleYellowFlag);

    messageBus.on('driverStatus:', (topic, data) => {
        const num = topic.split(':')[1];
        if (!num) return;
        state.driverStatus[num] = data;
        if (data === 'RET' || data === 'STOP') { removeCarMarker(num); delete posBuf[num]; }
    });

    messageBus.on('state:reset', () => {
        if (state.carMarkersGroup) {
            state.carMarkersGroup.innerHTML = '';
            state.carMarkers = {};
        }
        for (const num in _mini.markers) removeMiniMarker(num);
        state.driverStatus = {};
        for (const k in posBuf) delete posBuf[k];
        _flashGen++;
        clearTrackColour();
        state.lastFlashColour = null;
        _mini.sm = {};
        if (state.trackSvg) {
            state.trackSvg.querySelectorAll('.marshall-sector-outline, .marshall-sector').forEach(p => {
                p.classList.remove('sector-yellow-outline', 'sector-yellow');
            });
        }
    });

    function repositionCompass() {
        if (typeof state.northHeadingDeg === 'number') updateCompassHeading(state.northHeadingDeg);
    }

    F1Unleashed.tiles.trackMap = { mountMini, setMiniFocus, unmountMini, setTrackRain, repositionCompass, positionBuffers: posBuf, getTrackMetadata: () => state.trackMetadata };

})();
