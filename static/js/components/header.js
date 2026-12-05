

(function() {
    const messageBus = F1Unleashed.messageBus;

    const state = {

        meetingName: '',
        sessionName: '',
        sessionType: '',

        baseBadge: '--',
        raceCurrentLap: null,
        raceTotalLaps: null,
        raceStarted: false,
        scheduledStartMs: null,
        gmtOffset: null,
        gmtOffsetStr: null,
        qualifyingPart: 0,
        isSprintQuali: false,

        utc: null,
        sessionTimeStr: null,
        sessionTimeMs: null,
        sessionTimeFormat: null,
        clockStatus: 'pause',
        firstNonZeroSeen: false,

        trackStatusText: '--',
        trackStatusColor: 'white',

        duration: 0,
        offset: 0,
        events: [],

        audio: {
            element: null,
            startUtc: null,
            isReady: false,

            isMuted: true,
            volume: parseFloat(localStorage.getItem('audioVolume') ?? '80') / 100,
            offsetSeconds: 0,
            mse: false,
            mseSeek: null,
        },

        clockAnimId: null,
    };

    const _lapOffset = {};

    F1Unleashed.playback.syncSeek = function () {
        const btn = document.getElementById('syncBtn');
        if (btn && btn._syncOffset != null && typeof F1Unleashed.playback.seekToOffset === 'function') {
            F1Unleashed.playback.seekToOffset(btn._syncOffset);
        }
    };

    function handleSessionInfo(data) {
        if (!data || typeof data !== 'object') return;
        if (data.gmtOffset) {
            state.gmtOffsetStr = data.gmtOffset;
            state.gmtOffset = parseGmtOffset(data.gmtOffset);
        }

        if (data.startDate && state.gmtOffset != null) {
            const t = Date.parse(data.startDate.replace(/Z$/, '') + 'Z');
            if (!isNaN(t)) state.scheduledStartMs = t - state.gmtOffset;
        }

        if (data.sessionStatus === 'Started' && !state.raceStarted) {
            state.raceStarted = true;
            renderSessionBadge();
        }
    }

    function handleMeetingName(name) {
        const titleEl = document.getElementById('sessionTitle');
        if (titleEl) titleEl.textContent = name || 'Loading...';
    }

    function handleSessionBadge(badge) {
        state.baseBadge = badge || '--';
        renderSessionBadge();
    }

    function renderSessionBadge() {
        const badgeEl = document.getElementById('sessionBadge');
        if (!badgeEl) return;
        const sType = (F1Unleashed.config && F1Unleashed.config.sessionType) || '';
        const isRaceLike = (sType === 'race' || sType === 'sprint');
        if (isRaceLike && state.raceStarted && state.raceTotalLaps) {
            badgeEl.textContent = `L${state.raceCurrentLap || 0}/${state.raceTotalLaps}`;
        } else {
            badgeEl.textContent = state.baseBadge || '--';
        }
    }

    function parseGmtOffset(offsetStr) {
        if (!offsetStr) return null;
        const match = offsetStr.match(/^(-?)(\d+):(\d+):(\d+)$/);
        if (!match) return null;
        const sign = match[1] === '-' ? -1 : 1;
        return sign * (parseInt(match[2]) * 3600 + parseInt(match[3]) * 60) * 1000;
    }

    function handleClock(data, offset_ms) {
        if (!data || typeof data !== 'object') return;

        if (data.clockStatus) {
            state.clockStatus = data.clockStatus;
        }

        if (data.utc && (state.clockStatus === 'play' || !state.utc)) {
            const utcStr = data.utc.replace('Z', '+00:00');
            state.utc = new Date(utcStr);
        }

        if (data.sessionTime) {
            const ms = parseTimeToMs(data.sessionTime);
            if (ms !== null) {
                if (ms === 0 && !state.firstNonZeroSeen) {
                } else {
                    if (!state.firstNonZeroSeen && ms > 0) {
                        state.firstNonZeroSeen = true;
                        state.sessionTimeFormat = ms > 3600000 ? 'hms' : 'ms';
                    }

                    state.sessionTimeMs = ms;
                    state.sessionTimeAnchorMs = (offset_ms !== undefined) ? offset_ms : null;
                }
            }
        }

        if (state.gmtOffsetStr) {
            messageBus.gmtOffset = state.gmtOffsetStr;
        }

        startClockAnimation();
    }

    function parseTimeToMs(timeStr) {
        if (!timeStr) return null;
        const parts = timeStr.split(':');
        if (parts.length === 3) {
            return (parseInt(parts[0]) * 3600 + parseInt(parts[1]) * 60 + parseInt(parts[2])) * 1000;
        }
        if (parts.length === 2) {
            return (parseInt(parts[0]) * 60 + parseInt(parts[1])) * 1000;
        }
        return null;
    }

    function startClockAnimation() {
        if (state.clockAnimId) return;
        state.clockAnimId = requestAnimationFrame(updateClocks);
    }

    function fmtHHMM(ms) { return new Date(ms).toUTCString().slice(17, 22); }
    function fmtMMSS(sec) {
        sec = Math.max(0, Math.round(sec));
        const m = Math.floor(sec / 60), s = sec % 60;
        return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }
    function updateSyncButtons() {
        const btn = document.getElementById('syncBtn');
        const modeEl = document.getElementById('syncToMode');
        if (!btn || !messageBus.clockTime || !messageBus.startTime) return;

        const sType = (F1Unleashed.config && F1Unleashed.config.sessionType) || '';
        const isRaceLike = (sType === 'race' || sType === 'sprint');
        const startMs = messageBus.startTime.getTime();
        const curOffset = messageBus.getCurrentOffset();

        let mode = 'CLOCK', label = null, offset = null, allowForward = false;

        let lightsOutSec = null;
        if (isRaceLike && state.events) {
            const green = state.events.find((ev) => typeof ev.offset_ms === 'number'
                && String(typeof ev.data === 'string' ? ev.data
                          : (ev.data && ev.data.event) || '').toUpperCase() === 'GREEN');
            if (green) lightsOutSec = green.offset_ms / 1000;
        }
        const preRaceLap1 = isRaceLike && !state.raceStarted && state.scheduledStartMs != null
            && messageBus.clockTime.getTime() >= state.scheduledStartMs + 60000;
        const racingLap1 = isRaceLike && state.raceStarted
            && (state.raceCurrentLap == null || state.raceCurrentLap <= 1);

        if (preRaceLap1 || racingLap1) {

            mode = 'LAP';
            label = 'Lap 1';
            offset = lightsOutSec;
            allowForward = true;
        } else if (isRaceLike && state.raceStarted && state.raceCurrentLap) {
            mode = 'LAP';
            const cl = state.raceCurrentLap;
            label = `Lap ${cl}`;
            offset = _lapOffset[cl] != null ? _lapOffset[cl] / 1000 : null;
        } else if (state.clockStatus === 'play' && state.firstNonZeroSeen
                   && state.sessionTimeMs != null) {

            mode = 'SESSION';
            let remMs = state.sessionTimeMs;
            if (state.sessionTimeAnchorMs != null) {
                remMs = state.sessionTimeMs - (curOffset * 1000 - state.sessionTimeAnchorMs);
            }
            const remSec = Math.max(0, remMs / 1000);
            const markSec = Math.ceil(remSec / 60) * 60;
            label = fmtMMSS(markSec);
            offset = curOffset + (remSec - markSec);
        } else {

            mode = 'CLOCK';
            const floorMs = Math.floor(messageBus.clockTime.getTime() / 60000) * 60000;
            label = fmtHHMM(floorMs + (state.gmtOffset || 0));
            offset = (floorMs - startMs) / 1000;
        }

        if (modeEl) modeEl.textContent = mode;

        const maxOffset = allowForward ? Infinity : curOffset + 0.5;
        const ok = label != null && offset != null && offset >= 0 && offset <= maxOffset;
        btn.textContent = label != null ? label : '--';
        btn.disabled = !ok;
        btn._syncOffset = ok ? offset : null;
    }

    function updateClocks() {

        const trackTimeEl = document.getElementById('trackTime');
        if (trackTimeEl && state.gmtOffset !== null) {
            let localMs;
            if (messageBus.clockTime) {
                localMs = messageBus.clockTime.getTime() + state.gmtOffset;
            } else if (state.utc) {
                localMs = state.utc.getTime() + state.gmtOffset;
            }
            if (localMs !== undefined) {
                trackTimeEl.textContent = new Date(localMs).toUTCString().slice(17, 25);
            }
        }

        const sessionClockEl = document.getElementById('sessionClock');
        if (sessionClockEl && state.sessionTimeMs !== null && state.firstNonZeroSeen) {
            let remaining = state.sessionTimeMs;
            if (state.clockStatus === 'play'
                    && state.sessionTimeAnchorMs !== null
                    && messageBus.clockTime) {
                const currentOffsetMs = messageBus.getCurrentOffset() * 1000;
                remaining = state.sessionTimeMs - (currentOffsetMs - state.sessionTimeAnchorMs);
            }
            remaining = Math.max(0, remaining);
            sessionClockEl.textContent = formatSessionTime(remaining, state.sessionTimeFormat);
        }

        updateAudioStatusLight();

        updateSyncButtons();

        state.clockAnimId = requestAnimationFrame(updateClocks);
    }

    function formatSessionTime(ms, format) {
        const totalSec = Math.floor(ms / 1000);
        const h = Math.floor(totalSec / 3600);
        const m = Math.floor((totalSec % 3600) / 60);
        const s = totalSec % 60;

        if (format === 'hms') {
            return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
        }

        const totalMin = h * 60 + m;
        return `${totalMin}:${String(s).padStart(2, '0')}`;
    }

    const TRACK_STATUS_COLOR = {
        green: 'green',
        red: 'red',
        sc: 'yellow',
        vsc: 'yellow',
        inactive: 'white',
        finished: 'white',
    };

    let _inactiveLogoSvgPromise = null;
    function loadInactiveLogoSvg() {
        if (!_inactiveLogoSvgPromise) {
            _inactiveLogoSvgPromise = fetch('/static/images/icons/logo_light.svg')
                .then(r => r.ok ? r.text() : Promise.reject(new Error(`logo fetch failed: ${r.status}`)))
                .then(svgText => {
                    const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
                    const svgEl = doc.querySelector('svg');
                    if (!svgEl) throw new Error('logo SVG has no <svg> root');
                    svgEl.classList.add('track-status-logo');
                    svgEl.removeAttribute('width');
                    svgEl.removeAttribute('height');
                    return svgEl;
                });
        }
        return _inactiveLogoSvgPromise;
    }

    let _tsRestoring = false;
    function handleTrackStatus(data) {
        if (!data || typeof data !== 'object') return;

        const color = TRACK_STATUS_COLOR[data.status] || 'white';
        const text = data.message || '--';
        const isInactive = data.status === 'inactive';
        const changed = (text !== state.trackStatusText || color !== state.trackStatusColor);

        state.trackStatusText = text;
        state.trackStatusColor = color;

        const el = document.getElementById('trackStatus');
        const textEl = document.getElementById('trackStatusText');
        if (el) el.className = `track-status ${color}`;
        if (textEl) {
            if (isInactive) {
                textEl.textContent = '';
                loadInactiveLogoSvg().then(svgEl => {

                    if (state.trackStatusText !== text || !document.getElementById('trackStatusText')) return;
                    const liveTextEl = document.getElementById('trackStatusText');
                    liveTextEl.textContent = '';
                    liveTextEl.appendChild(svgEl.cloneNode(true));
                }).catch(() => { textEl.textContent = text; });
            } else {
                textEl.textContent = text;
            }
        }

        if (el && changed && !_tsRestoring) {
            void el.offsetWidth;
            el.classList.add('ts-blink');
        }
    }
    messageBus.on('state:reset', () => { _tsRestoring = true; });
    messageBus.on('state:seek-complete', () => { _tsRestoring = false; });

    function handlePlaybackStatus(data) {
        const playBtn = document.getElementById('playPauseBtn');
        const playIcon = document.getElementById('playIcon');
        if (playIcon) {
            playIcon.innerHTML = data.isPlaying ? '&#10074;&#10074;' : '&#9658;';
        }
        if (playBtn) {
            playBtn.classList.toggle('playing', data.isPlaying);
        }

        startClockAnimation();
    }

    function handleClockUpdate(data) {
        const prevDuration = state.duration;
        state.offset = data.offset || 0;
        state.duration = data.duration || state.duration;
        updateScrubberPosition();
        updateGoLiveButton();

        if (state.events && state.duration !== prevDuration) {
            renderEventMarkers(state.events);
        }
        startClockAnimation();
    }

    function updateGoLiveButton() {
        const btn = document.getElementById('goLiveBtn');
        const speedBtn = document.getElementById('speedBtn');
        const isLive = !!messageBus.isLive;
        if (speedBtn) speedBtn.classList.toggle('hidden', isLive);
        if (!btn) return;
        if (!isLive) {
            btn.classList.add('hidden');
            return;
        }
        btn.classList.remove('hidden');

        const lag = state.duration - state.offset;
        btn.classList.toggle('at-live', lag < 15);
    }

    const SPEEDS = [1, 2, 5, 10];

    function setPlaybackSpeed(v) {
        v = Number(v);
        if (!isFinite(v)) return;
        v = Math.max(0.1, Math.min(v, 10));
        messageBus.send({ cmd: 'speed', value: v });
        messageBus.speed = v;
        const btn = document.getElementById('speedBtn');
        if (btn) btn.textContent = `${v}x`;
    }
    F1Unleashed.dev.setSpeed = setPlaybackSpeed;

    function cycleSpeed() {
        const idx = SPEEDS.indexOf(messageBus.speed || 1);
        setPlaybackSpeed(SPEEDS[(idx + 1) % SPEEDS.length]);
    }

    function offsetToPct(offset_ms) {
        const end = state.duration * 1000;
        if (end <= 0) return 0;
        return Math.max(0, Math.min(100, (offset_ms / end) * 100));
    }

    function updateScrubberPosition() {
        const dot = document.getElementById('scrubberDot');
        if (!dot || state.duration <= 0) return;
        dot.style.left = `${offsetToPct(state.offset * 1000)}%`;
    }

    function initScrubber() {
        const scrubber = document.getElementById('scrubber');
        if (!scrubber) return;

        function offsetAtClientX(clientX) {
            const rect = scrubber.getBoundingClientRect();
            const frac = rect.width > 0 ? Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)) : 0;
            return frac * state.duration;
        }

        scrubber.addEventListener('click', (e) => {
            const flag = e.target.closest('[data-seek-offset]');
            if (flag) {
                e.stopPropagation();
                const target = parseInt(flag.dataset.seekOffset, 10);
                if (!isNaN(target)) {
                    F1Unleashed.playback.seekToOffset(target / 1000);
                }
                return;
            }
            F1Unleashed.playback.seekToOffset(offsetAtClientX(e.clientX));
        });

        scrubber.addEventListener('mousemove', (e) => {
            const tooltip = document.getElementById('scrubberTooltip');
            if (!tooltip || state.duration <= 0) return;
            const rect = scrubber.getBoundingClientRect();
            const offset = offsetAtClientX(e.clientX);
            const h = Math.floor(offset / 3600);
            const m = Math.floor((offset % 3600) / 60);
            const s = Math.floor(offset % 60);
            tooltip.textContent = `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
            tooltip.style.left = `${e.clientX - rect.left}px`;
            tooltip.style.display = 'block';
        });

        scrubber.addEventListener('mouseleave', () => {
            const tooltip = document.getElementById('scrubberTooltip');
            if (tooltip) tooltip.style.display = 'none';
        });

        window.addEventListener('resize', () => {
            updateScrubberPosition();
            if (state.events) renderEventMarkers(state.events);
        });
    }

    function renderEventMarkers(events) {
        const container = document.getElementById('scrubberEvents');
        if (!container || state.duration <= 0) return;

        let html = '';

        for (const ev of events) {
            const pct = offsetToPct(ev.offset_ms);
            if (pct < 0 || pct > 100) continue;
            const d = typeof ev.data === 'string' ? ev.data : (ev.data?.event || ev.data || '');
            const upper = String(d).toUpperCase();

            const seekOffset = Math.max(0, ev.offset_ms - 60000);
            const dataAttrs = `data-seek-offset="${seekOffset}"`;

            let marker = '';
            let title = `${d} — click to skip to 60 s before`;

            const flagSvg = `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" stroke="rgba(0,0,0,0.7)" stroke-width="0.5">`
                          + `<path d="M1 3 Q4 1 8 3 T15 3 V13 Q12 15 8 13 T1 13 Z"/>`
                          + `</svg>`;
            if (upper === 'CHEQUERED') {
                marker = `<div class="scrubber-flag chequered" style="left:${pct}%" title="${title}" ${dataAttrs}>&#127937;</div>`;
            } else if (upper === 'RED' || upper === 'RED FLAG') {
                marker = `<div class="scrubber-flag red" style="left:${pct}%" title="${title}" ${dataAttrs}>${flagSvg}</div>`;
            } else if (upper.includes('SC') || upper.includes('VSC') || upper.includes('SAFETY')) {
                marker = `<div class="scrubber-flag yellow" style="left:${pct}%" title="${title}" ${dataAttrs}>${flagSvg}</div>`;
            } else if (upper === 'GREEN') {
                marker = `<div class="scrubber-flag green" style="left:${pct}%" title="${title}" ${dataAttrs}>${flagSvg}</div>`;
            } else {
                marker = `<div class="scrubber-event" style="left:${pct}%;background:#888" title="${title}" ${dataAttrs}></div>`;
            }

            html += marker;
        }

        container.innerHTML = html;
    }

    state.liveInterval = null;
    function startLiveTracking() {
        if (state.liveInterval) return;
        state.liveInterval = setInterval(() => {

            const hasEnd = state.events.some(e => {
                const d = typeof e.data === 'string' ? e.data : (e.data?.event || '');
                return String(d).toUpperCase() === 'CHEQUERED';
            });
            if (hasEnd) {
                clearInterval(state.liveInterval);
                state.liveInterval = null;
                renderEventMarkers(state.events);
                return;
            }

            if (state.maxReceivedOffset > state.duration) {
                state.duration = state.maxReceivedOffset;
                renderEventMarkers(state.events);
            }
        }, 3000);
    }

    state.scrubberHeartbeat = null;
    function startScrubberHeartbeat() {
        if (state.scrubberHeartbeat) return;
        state.scrubberHeartbeat = setInterval(() => {
            renderEventMarkers(state.events);
            updateScrubberPosition();
        }, 1000);
    }
    state.maxReceivedOffset = 0;

    function initAudio(audioInfo) {
        const controls = document.getElementById('audioControls');

        if (!audioInfo || !audioInfo.file) {
            if (controls) controls.classList.add('disabled');
            return;
        }

        const sessionName = (F1Unleashed.config || {}).sessionId;
        if (!sessionName) {
            if (controls) controls.classList.add('disabled');
            return;
        }

        if (state.audio.element) {
            if (audioInfo.start_utc) {
                state.audio.startUtc = new Date(audioInfo.start_utc.replace('Z', '+00:00'));
            }
            state.audio.segments = (audioInfo.segments || [])
                .filter(s => s.start_utc && s.duration > 0)
                .map(s => ({ startMs: new Date(s.start_utc.replace('Z', '+00:00')).getTime(),
                             duration: s.duration }));
            return;
        }

        const audioUrl = `/api/v1/livetiming/audio/${encodeURIComponent(sessionName)}`;
        const audio = new Audio();
        audio.preload = 'auto';
        audio.loop = false;
        state.audio.element = audio;
        ['play', 'playing', 'pause', 'waiting', 'stalled', 'seeking', 'seeked',
         'ended', 'error', 'ratechange', 'suspend'].forEach(function (evt) {
            audio.addEventListener(evt, function () { atel('el:' + evt, bufSnap(audio)); });
        });

        function setAudioOffset(sec) {
            if (!state.audio.isReady || !isFinite(sec)) { updateAudioDelayInput(); return; }
            state.audio.offsetSeconds = sec;
            updateAudioDelayInput();

            if (messageBus.clockTime) placeAudioAtClock(messageBus.clockTime.getTime(), true);
            syncAudio();
        }

        F1Unleashed.audio.applyAudioDelay = function(raw) { setAudioOffset(parseFloat(raw)); };
        F1Unleashed.audio.adjustAudioOffset = function(deltaSec) { setAudioOffset((state.audio.offsetSeconds || 0) + deltaSec); };

        if (audioInfo.start_utc) {
            state.audio.startUtc = new Date(audioInfo.start_utc.replace('Z', '+00:00'));
        }
        state.audio.offsetSeconds = audioInfo.offset_seconds || 0;
        updateAudioDelayInput();

        state.audio.segments = (audioInfo.segments || [])
            .filter(s => s.start_utc && s.duration > 0)
            .map(s => ({ startMs: new Date(s.start_utc.replace('Z', '+00:00')).getTime(),
                         duration: s.duration }));

        state.audio.totalAudioSec = null;

        audio.volume = state.audio.isMuted ? 0 : state.audio.volume;
        state.audio.isReady = true;

        if (controls) controls.classList.remove('disabled');

        updateMuteButton();

        const slider = document.getElementById('volumeSlider');
        if (slider) slider.value = String(Math.round(state.audio.volume * 100));

        state.audio.mse = mseAudioSupported();
        state.audio.mseSeek = null;
        if (state.audio.mse) startMseAudio(audio, audioUrl);
        else audio.src = audioUrl;

        const _alignOnce = () => { if (messageBus.clockTime) placeAudioAtClock(messageBus.clockTime.getTime(), true); };
        audio.addEventListener('loadedmetadata', _alignOnce, { once: true });

        setTimeout(_alignOnce, 500);

        window.addEventListener('pagehide', function (event) {
            if (event.persisted) return;
            if (!audio.paused) audio.pause();
            if (typeof state.audio.stopPoll === 'function') state.audio.stopPoll();
            if (state.audio.sb && state.audio.sb.updating) {
                try { state.audio.sb.abort(); } catch (e) {}
            }
            if (state.audio.blobUrl) {
                URL.revokeObjectURL(state.audio.blobUrl);
                state.audio.blobUrl = null;
            }
        });
    }

    function atel() {}

    function bufSnap(a) {
        const o = { curr: null, bufEnd: null, headroom: null,
                    ready: a && a.readyState, paused: a && a.paused };
        try {
            o.curr = a.currentTime;
            const b = a.buffered;
            if (b && b.length) { o.bufEnd = b.end(b.length - 1); o.headroom = o.bufEnd - a.currentTime; }
        } catch (e) {}
        return o;
    }

    const MSE_MIME = 'audio/mp4; codecs="mp4a.40.2"';
    function mseAudioSupported() {
        try {
            return typeof MediaSource !== 'undefined'
                && MediaSource.isTypeSupported(MSE_MIME)
                && typeof AacFmp4 !== 'undefined' && !!AacFmp4;
        } catch (e) { return false; }
    }

    function startMseAudio(audio, audioUrl) {
        const url = audioUrl + (audioUrl.indexOf('?') >= 0 ? '&' : '?') + 'seekable=1';
        const ms = new MediaSource();
        const blobUrl = URL.createObjectURL(ms);
        audio.src = blobUrl;
        state.audio.ms = ms;
        state.audio.blobUrl = blobUrl;
        ms.addEventListener('sourceopen', function onOpen() {
            ms.removeEventListener('sourceopen', onOpen);
            let sb;
            try { sb = ms.addSourceBuffer(MSE_MIME); }
            catch (e) {
                adbg('MSE addSourceBuffer failed — fallback to stream URL', e);
                state.audio.mse = false; state.audio.mseSeek = null;
                URL.revokeObjectURL(blobUrl); state.audio.blobUrl = null;
                audio.src = audioUrl; return;
            }
            state.audio.sb = sb;
            const mux = AacFmp4.create();
            const FETCH = 4 * 1024 * 1024;
            const AHEAD_S = 300, BEHIND_S = 45;
            const SEG_FRAMES = 1024;
            const LIVE_POLL_MS = 200, LIVE_POLL_WAIT_S = 15;
            let fetched = 0, pollTimer = null, initDone = false;
            state.audio.stopPoll = function () {
                if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
            };
            let haveFrom = 0, haveTo = 0;
            let wantFrom = 0, wantTo = 0, rebuildAt = 0, clearing = false;

            function framesPer(sec) { return Math.round(sec * mux.sampleRate() / 1024); }

            function reconcile() {
                if (!sb || sb.updating || !mux.ready()) return;
                if (clearing) {
                    if (sb.buffered.length) { try { sb.remove(sb.buffered.start(0), sb.buffered.end(sb.buffered.length - 1) + 1); } catch (_) {} return; }
                    clearing = false; haveFrom = haveTo = rebuildAt;
                }
                if (!initDone) { try { sb.appendBuffer(mux.init()); initDone = true; } catch (e) { adbg('MSE init append err', e); } return; }
                if (wantFrom > haveFrom && sb.buffered.length) {
                    try { sb.remove(0, mux.frameTime(wantFrom)); haveFrom = wantFrom; } catch (_) {}
                    return;
                }
                const target = Math.min(wantTo, mux.frameCount());
                if (target > haveTo) {
                    const i1 = Math.min(haveTo + SEG_FRAMES, target);
                    try { sb.appendBuffer(mux.segment(haveTo, i1)); haveTo = i1; }
                    catch (e) { if (!(e && e.name === 'QuotaExceededError')) adbg('MSE seg append err', e); }
                }
            }
            sb.addEventListener('updateend', reconcile);
            sb.addEventListener('error', () => adbg('MSE SourceBuffer "error" event'));
            audio.addEventListener('error', () => adbg('MSE audio element error, code', audio.error && audio.error.code));
            adbg('MSE SourceBuffer created for', MSE_MIME);

            function setWindow(centerSec) {
                if (!mux.ready()) return;
                const i = mux.frameAt(centerSec);
                const lo = Math.max(0, i - framesPer(BEHIND_S)), hi = i + framesPer(AHEAD_S);
                const empty = (haveFrom === haveTo);
                if (!empty && (i < haveFrom || i > haveTo)) {
                    clearing = true; rebuildAt = i;
                } else if (empty) {
                    haveFrom = haveTo = i;
                }
                wantFrom = lo; wantTo = hi;
                reconcile();
            }

            async function poll() {
                let again = 3000;
                const t0 = performance.now();
                try {
                    const waitQ = messageBus.isLive ? '&wait=' + LIVE_POLL_WAIT_S : '';
                    const resp = await fetch(url + waitQ, { headers: { Range: 'bytes=' + fetched + '-' + (fetched + FETCH - 1) } });
                    if (resp.status === 206 || resp.status === 200) {
                        const buf = new Uint8Array(await resp.arrayBuffer());
                        if (buf.length) { mux.feed(buf); fetched += buf.length; }
                        if (mux.ready()) state.audio.totalAudioSec = mux.duration();
                        if (buf.length >= FETCH) again = 0;
                        setWindow(audio.currentTime);
                        atel('fetch', { status: resp.status, bytes: buf.length, fetched: fetched, ms: Math.round(performance.now() - t0) });
                    } else {
                        atel('fetch', { status: resp.status, bytes: 0, fetched: fetched, ms: Math.round(performance.now() - t0) });
                        if (!messageBus.isLive && resp.status === 416) {
                            adbg('MSE poll: replay fully fetched (416) — stopping poll loop');
                            pollTimer = null;
                            return;
                        }
                    }
                } catch (e) { adbg('MSE fetch error', e); atel('fetch:error', { fetched: fetched, err: String((e && e.message) || e) }); }
                if (again && messageBus.isLive) again = Math.max(0, LIVE_POLL_MS - (performance.now() - t0));
                pollTimer = setTimeout(poll, again);
            }

            state.audio.mseSeek = function (targetSec) { setWindow(targetSec); };
            let _telTick = 0;
            audio.addEventListener('timeupdate', function () {
                setWindow(audio.currentTime);
                const now = performance.now();
                if (now - _telTick >= 1000) { _telTick = now; atel('tick', bufSnap(audio)); }
            });

            poll();
        });
    }

    function adbg() {}

    function clockToAudioSec(clockMs) {
        const off = state.audio.offsetSeconds || 0;
        const segs = state.audio.segments;
        if (!segs || !segs.length) {
            if (!state.audio.startUtc) return null;
            return (clockMs - state.audio.startUtc.getTime()) / 1000 - off;
        }
        let cum = 0;
        for (let k = 0; k < segs.length; k++) {
            const s = segs[k];
            if (clockMs < s.startMs) return null;

            let dur = s.duration;
            if (k === segs.length - 1 && state.audio.totalAudioSec != null) {
                dur = Math.max(dur, state.audio.totalAudioSec - cum);
            }
            if (clockMs < s.startMs + dur * 1000) {
                return cum + (clockMs - s.startMs) / 1000 - off;
            }
            cum += dur;
        }
        return null;
    }

    function targetWithinBuffered(audio, t) {
        for (let i = 0; i < audio.buffered.length; i++) {
            if (t >= audio.buffered.start(i) - 0.1 && t <= audio.buffered.end(i) + 0.1) return true;
        }
        return false;
    }

    function placeAudioAtClock(clockMs, hard) {
        const audio = state.audio.element;
        if (!audio || !state.audio.startUtc) return 'unready';
        let targetSec = clockToAudioSec(clockMs);

        if (targetSec === null) { if (!audio.paused) audio.pause(); return 'gap'; }

        if (targetSec < 0) targetSec = 0;
        const seekable = audio.seekable && audio.seekable.length > 0
            && audio.seekable.end(audio.seekable.length - 1) > 0;

        if (seekable && isFinite(audio.duration) && targetSec > audio.duration) {
            if (!audio.paused) audio.pause();
            return 'gap';
        }

        if (state.audio.mse && state.audio.mseSeek && !targetWithinBuffered(audio, targetSec)) {
            adbg('place: target unbuffered → MSE re-window', targetSec.toFixed(1));
            state.audio.mseSeek(targetSec);
        }

        if (!seekable) return audio.readyState < 1 ? 'unready' : 'ok';
        const threshold = hard ? 0.1 : AUDIO_NUDGE_S;
        if (Math.abs(audio.currentTime - targetSec) > threshold) {
            adbg('place:', hard ? 'SEEK' : 'nudge', audio.currentTime.toFixed(2), '→', targetSec.toFixed(2));
            audio.currentTime = targetSec;
        }
        return 'ok';
    }

    F1Unleashed.dev.placeAudio = placeAudioAtClock;

    function audioSyncDrift() {
        const audio = state.audio.element;
        if (!audio || !state.audio.startUtc || !messageBus.clockTime) return null;
        const targetSec = clockToAudioSec(messageBus.clockTime.getTime());
        if (targetSec === null) return null;
        return audio.currentTime - targetSec;
    }
    F1Unleashed.dev.syncDrift = audioSyncDrift;

    F1Unleashed.audio.availableNow = function () {
        if (!state.audio.element || !state.audio.isReady || !state.audio.startUtc
                || !messageBus.clockTime) return false;
        return clockToAudioSec(messageBus.clockTime.getTime()) !== null;
    };

    const AUDIO_NUDGE_S = 0.75;
    const END_HOLD_MS = 5000;
    const END_EDGE_S = 1;
    const endHold = { offset: null, since: 0, stopped: false };

    function trackEndOfStream(data) {
        const off = data && data.offset, dur = data && data.duration;
        if (typeof off !== 'number' || !(dur > 0)) return;
        const now = performance.now();
        if (off !== endHold.offset || off < dur - END_EDGE_S) {
            endHold.offset = off;
            endHold.since = now;
            endHold.stopped = false;
        } else if (now - endHold.since >= END_HOLD_MS || messageBus.finished) {
            endHold.stopped = true;
        }
    }

    function audioShouldPlay() {
        return !!messageBus.isPlaying;
    }

    function syncAudio() {
        const audio = state.audio.element;
        if (!audio || !state.audio.isReady) return;
        adbg('sync: enter shouldPlay=', audioShouldPlay());

        if (!audioShouldPlay()) {
            if (!audio.paused) audio.pause();
            return;
        }

        if (endHold.stopped) {
            if (!audio.paused) audio.pause();
            return;
        }

        const speed = messageBus.speed || 1;
        if (speed !== 1) {

            if (!audio.paused) audio.pause();
            return;
        }

        if (state.audio.startUtc && messageBus.clockTime) {
            if (placeAudioAtClock(messageBus.clockTime.getTime(), false) === 'gap') {
                return;
            }
        }

        if (audio.paused) {
            audio.play().catch(e => {
                if (e.name === 'NotAllowedError') {

                    armAudioUnlock();
                } else if (e.name !== 'AbortError') {
                    F1Unleashed.log.info('Audio play blocked:', e.name);
                }
            });
        }
    }

    function updateAudioDelayInput() {
        const el = document.getElementById('audioDelayInput');
        if (!el || el === document.activeElement) return;
        el.value = (state.audio.offsetSeconds || 0).toFixed(3);
    }

    const SYNC_DRIFT_S = 5;
    function updateAudioStatusLight() {
        const light = document.getElementById('audioStatusLight');
        if (!light) return;
        const audio = state.audio.element;
        let cls = '';

        if (!audioShouldPlay() || endHold.stopped) {
            cls = '';
        } else if (!audio || !state.audio.isReady || !state.audio.startUtc
                   || !messageBus.clockTime) {
            cls = 'red';
        } else if (clockToAudioSec(messageBus.clockTime.getTime()) === null) {

            cls = '';
        } else if (audio.paused || audio.seeking || audio.readyState < 3  ) {
            cls = 'yellow';
        } else {
            const drift = audioSyncDrift();
            const inSync = drift !== null && Math.abs(drift) <= SYNC_DRIFT_S;
            cls = inSync ? 'green' : 'yellow';
        }
        if (light.dataset.cls !== cls) {
            light.classList.remove('green', 'yellow', 'red');
            if (cls) light.classList.add(cls);
            light.dataset.cls = cls;
            F1Unleashed.log.verbose('Audio status:', cls || 'off');
        }
    }

    F1Unleashed.audio.resetAudioToSync = function() {
        syncAudio();
    };

    F1Unleashed.audio.toggleMute = function() {
        state.audio.isMuted = !state.audio.isMuted;
        F1Unleashed.log.verbose(state.audio.isMuted ? 'Audio muted' : 'Audio unmuted');

        if (state.audio.element) {
            state.audio.element.volume = state.audio.isMuted ? 0 : state.audio.volume;
        }
        updateMuteButton();
    };

    F1Unleashed.audio.handleVolumeChange = function(val) {
        const v = Math.max(0, Math.min(100, parseInt(val, 10) || 0));
        state.audio.volume = v / 100;
        localStorage.setItem('audioVolume', String(v));
        if (state.audio.element && !state.audio.isMuted) {
            state.audio.element.volume = state.audio.volume;
        }
    };

    function updateMuteButton() {
        const btn = document.getElementById('muteBtn');
        if (btn) {
            btn.classList.toggle('muted', state.audio.isMuted);
        }
    }

    updateMuteButton();

    function handleSessionLoaded(data) {
        if (data.duration) {
            state.duration = data.duration;
        }
        if (data.audioInfo) {
            initAudio(data.audioInfo);
        }
        if (data.events) {
            state.events = data.events;
        }

        updateGoLiveButton();

        startLiveTracking();
        startScrubberHeartbeat();
    }

    function handleSessionEvents(events) {
        if (!Array.isArray(events)) return;
        state.events = events;

        messageBus.scheduleRender('eventMarkers', () => renderEventMarkers(state.events));
    }

    function handleStreamProgress(data) {
        if (data.duration) {
            state.duration = data.duration;
            renderEventMarkers(state.events);
            updateScrubberPosition();
        }
    }

    messageBus.on('sessionInfo', handleSessionInfo);
    messageBus.on('meetingName', handleMeetingName);
    messageBus.on('sessionBadge', handleSessionBadge);
    messageBus.on('raceLaps', (data, offset_ms) => {
        if (!data) return;
        if (data.currentLap != null) {
            state.raceCurrentLap = data.currentLap;

            if (offset_ms != null && data.currentLap >= 2
                    && _lapOffset[data.currentLap] == null) {
                _lapOffset[data.currentLap] = offset_ms;
            }
        }
        if (data.totalLaps != null) state.raceTotalLaps = data.totalLaps;
        renderSessionBadge();
    });
    messageBus.on('clock', handleClock);
    messageBus.on('trackStatus', handleTrackStatus);
    messageBus.on('session:loaded', handleSessionLoaded);

    messageBus.on('session:audio', (data) => { if (data) initAudio(data); });
    messageBus.on('session:events', handleSessionEvents);
    messageBus.on('stream:progress', handleStreamProgress);
    messageBus.on('playback:status', handlePlaybackStatus);
    messageBus.on('clock:update', handleClockUpdate);

    messageBus.on('clock:update', (data) => {
        if (data.offset > state.maxReceivedOffset) {
            state.maxReceivedOffset = data.offset;
        }
    });

    function addLiveEvent(topic, data, payloadOffsetMs) {

        const offset_ms = (typeof payloadOffsetMs === 'number')
            ? payloadOffsetMs
            : Math.round(messageBus.getCurrentOffset() * 1000);
        const maxOffset = state.events.length > 0
            ? Math.max(...state.events.map(e => e.offset_ms))
            : -1;
        if (offset_ms <= maxOffset) return;
        state.events.push({ offset_ms, topic, data });
        messageBus.scheduleRender('eventMarkers', () => renderEventMarkers(state.events));
    }

    messageBus.on('event', (data, offset_ms) => addLiveEvent('event', data, offset_ms));

    messageBus.on('clock:update', trackEndOfStream);
    messageBus.on('clock:update', syncAudio);
    messageBus.on('playback:status', syncAudio);
    messageBus.on('state:reset', () => { endHold.offset = null; endHold.stopped = false; });

    let audioUnlockArmed = false;
    function armAudioUnlock() {
        if (audioUnlockArmed) return;
        audioUnlockArmed = true;
        const handler = () => {
            audioUnlockArmed = false;
            if (!state.audio.element) return;
            state.audio.element.play().then(() => {
                if (!messageBus.isPlaying) {
                    state.audio.element.pause();
                } else {

                    syncAudio();
                }
            }).catch(() => {});
        };

        document.addEventListener('click', handler, { once: true, capture: true });
        document.addEventListener('keydown', handler, { once: true, capture: true });
    }

    function tryUnlockAudio() {
        if (!state.audio.element || endHold.stopped) return;
        state.audio.element.play().then(() => {
            if (!messageBus.isPlaying) state.audio.element.pause();
        }).catch(() => {
            armAudioUnlock();
        });
    }

    messageBus.on('playback:status', (data) => {
        if (data.isPlaying) tryUnlockAudio();
    });

    messageBus.on('state:seek-complete', () => {
        let placed = 'unready';
        if (state.audio.isReady && messageBus.clockTime) {
            placed = placeAudioAtClock(messageBus.clockTime.getTime(), true);
        }
        syncAudio();
        messageBus.emit(placed === 'gap' ? 'seek:failed' : 'seek:finished', {});
    });

    messageBus.on('state:reset', () => {

        state.raceStarted = false;
        state.raceCurrentLap = null;
        state.raceTotalLaps = null;
        renderSessionBadge();
    });

    let _radioEl = null;
    function _restoreCommentary() {
        const comm = state.audio.element;
        if (comm) comm.volume = state.audio.isMuted ? 0 : state.audio.volume;
    }
    function playTeamRadio(file) {
        if (!file) return;
        const sess = (F1Unleashed.config || {}).sessionId;
        if (!sess) return;
        if (!_radioEl) { _radioEl = new Audio(); _radioEl.preload = 'auto'; }
        const comm = state.audio.element;
        if (comm) comm.volume = 0;
        _radioEl.src = `/api/v1/livetiming/teamradio/${encodeURIComponent(sess)}/${encodeURIComponent(file)}`;
        _radioEl.volume = state.audio.isMuted ? 0 : 1.0;
        _radioEl.onended = _restoreCommentary;
        _radioEl.onerror = _restoreCommentary;
        _radioEl.play().catch(_restoreCommentary);
    }
    function stopTeamRadio() {
        if (_radioEl) { _radioEl.pause(); try { _radioEl.currentTime = 0; } catch (e) {   } }
        _restoreCommentary();
    }
    F1Unleashed.audio.playTeamRadio = playTeamRadio;
    F1Unleashed.audio.stopTeamRadio = stopTeamRadio;

    let _radioRestoring = false;

    messageBus.on('state:reset', () => { _radioRestoring = true; stopTeamRadio(); });

    messageBus.on('state:restore-done', () => { _radioRestoring = false; });
    messageBus.on('teamRadio', (data) => {
        if (_radioRestoring || !data || !data.file) return;
        if (!messageBus.isPlaying || (messageBus.speed && messageBus.speed !== 1)) return;
        const autoplay = !!(F1Unleashed.settings && F1Unleashed.settings.teamRadioAutoplay);
        if (autoplay) playTeamRadio(data.file);
    });

    document.addEventListener('DOMContentLoaded', () => {
        const speedBtn = document.getElementById('speedBtn');
        if (speedBtn) {
            speedBtn.addEventListener('click', cycleSpeed);
        }
        initScrubber();
    });

})();
