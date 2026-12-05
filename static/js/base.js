F1Unleashed.colors = { team: {}, defaultCar: '#888888' };

async function loadTeamColors() {
    try {
        const response = await fetch('/api/v1/team-colors');
        if (!response.ok) return;
        const data = await response.json();
        if (data && typeof data === 'object') {
            F1Unleashed.colors.team = data.byCarNumber || {};
            F1Unleashed.colors.defaultCar = data.default || '#888888';
        }
    } catch (e) {
        F1Unleashed.log.warn('Failed to load team colors:', e);
    }
}

F1Unleashed.colors.loadTeamColors = loadTeamColors;

F1Unleashed.messageBus = {
    listeners: {},

    clockTime: null,
    startTime: null,
    endTime: null,
    duration: 0,
    gmtOffset: null,

    isPlaying: false,
    finished: false,
    speed: 1,

    streamComplete: false,
    isLive: false,

    restoring: false,
    _pendingRenders: null,
    _renderRaf: null,

    _ws: null,

    _prefixListeners: [],

    _debugStats: F1Unleashed.log.enabled('debug'),
    _statsWindow: null,
    _pendingSeek: null,

    _stats() {
        const now = performance.now();
        let stats = this._statsWindow;
        if (stats && now - stats.start >= 5000) {
            this._reportStats(stats, (now - stats.start) / 1000);
            stats = null;
        }
        if (!stats) stats = this._statsWindow = { start: now, topics: new Map(), flushes: 0, slowest: null };
        return stats;
    },

    _reportStats(stats, seconds) {
        const topics = [...stats.topics].map(([name, n]) => `${name}=${n}`).join(', ');
        F1Unleashed.log.debug(`Messages per topic in ${seconds.toFixed(1)} s: ${topics || 'none'}`);
        const slowest = stats.slowest ? `, slowest ${stats.slowest.id} ${stats.slowest.ms.toFixed(1)} ms` : '';
        F1Unleashed.log.debug(`Render flushes in ${seconds.toFixed(1)} s: ${stats.flushes}${slowest}`);
    },

    _metrics(name, a, b) {
        const m = F1Unleashed.metrics;
        if (!m || typeof m[name] !== 'function') return undefined;
        try { return m[name](a, b); } catch (e) { return undefined; }
    },

    on(topic, callback) {
        if (topic.endsWith(':')) {
            this._prefixListeners.push({ prefix: topic, cb: callback });
            return;
        }
        if (!this.listeners[topic]) {
            this.listeners[topic] = [];
        }
        this.listeners[topic].push(callback);
    },

    off(topic, callback) {
        if (topic.endsWith(':')) {
            this._prefixListeners = this._prefixListeners.filter(
                p => !(p.prefix === topic && p.cb === callback)
            );
            return;
        }
        if (this.listeners[topic]) {
            this.listeners[topic] = this.listeners[topic].filter(cb => cb !== callback);
        }
    },

    emit(topic, data, offset_ms) {
        if (this._debugStats) {
            const topics = this._stats().topics;
            const family = topic.split(':')[0];
            topics.set(family, (topics.get(family) || 0) + 1);
        }
        if (this.listeners[topic]) {
            this.listeners[topic].forEach(cb => cb(data, offset_ms));
        }
        for (const p of this._prefixListeners) {
            if (topic.startsWith(p.prefix)) {
                p.cb(topic, data, offset_ms);
            }
        }
        if (this.listeners['*']) {
            this.listeners['*'].forEach(cb => cb(topic, data, offset_ms));
        }
    },

    scheduleRender(id, fn) {
        if (!this._pendingRenders) this._pendingRenders = new Map();
        this._pendingRenders.set(id, fn);
        if (this.restoring) return;
        if (this._renderRaf != null) return;
        this._renderRaf = requestAnimationFrame(() => {
            this._renderRaf = null;
            this._flushRenders();
        });
    },

    _flushRenders() {
        if (!this._pendingRenders || this._pendingRenders.size === 0) return;
        const fns = this._pendingRenders;
        this._pendingRenders = new Map();
        const flushStarted = this._metrics('flushStart');
        const stats = this._debugStats ? this._stats() : null;
        if (stats) stats.flushes += 1;
        for (const [id, fn] of fns) {
            const renderStarted = this._metrics('renderStart');
            const timed = stats ? performance.now() : 0;
            try { fn(); } catch (e) { F1Unleashed.log.error('scheduled render failed', e); }
            this._metrics('renderEnd', id, renderStarted);
            if (stats) {
                const ms = performance.now() - timed;
                if (!stats.slowest || ms > stats.slowest.ms) stats.slowest = { id, ms };
            }
        }
        this._metrics('flushEnd', flushStarted);
    },

    getLocalTime() {
        if (!this.clockTime) return null;
        if (!this.gmtOffset) return this.clockTime;

        const match = this.gmtOffset.match(/^(-?)(\d+):(\d+):(\d+)$/);
        if (!match) return this.clockTime;

        const sign = match[1] === '-' ? -1 : 1;
        const hours = parseInt(match[2]);
        const minutes = parseInt(match[3]);
        const offsetMs = sign * (hours * 3600 + minutes * 60) * 1000;

        return new Date(this.clockTime.getTime() + offsetMs);
    },

    getCurrentOffset() {
        if (!this.clockTime || !this.startTime) return 0;
        return Math.max(0, (this.clockTime.getTime() - this.startTime.getTime()) / 1000);
    },

    applyDuration(duration) {
        if (typeof duration === 'number' && duration > 0) this.duration = duration;
    },

    getDuration() {
        if (!this.startTime || !this.endTime) return 0;
        return (this.endTime.getTime() - this.startTime.getTime()) / 1000;
    },

    async connect(sessionName) {
        this.emit('session:loading', { sessionName });

        this.streamComplete = false;
        this.startTime = null;
        this.endTime = null;
        this.clockTime = null;

        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const urlMode = new URLSearchParams(window.location.search).get('mode');
        const modeParam = urlMode ? `?mode=${urlMode}` : '';
        const wsUrl = `${protocol}//${window.location.host}/api/v1/livetiming/ws/${encodeURIComponent(sessionName)}${modeParam}`;

        const ws = new WebSocket(wsUrl);
        this._ws = ws;
        this._sessionName = sessionName;

        ws.onopen = () => {
            this._reconnectAttempts = 0;
            this._metrics('connectionOpened');
            F1Unleashed.log.verbose('WebSocket open');
        };

        const handleMessage = (event) => {
            let msg;
            try {
                msg = JSON.parse(event.data);
            } catch (e) {
                F1Unleashed.log.warn('Dropping malformed WS message', e);
                F1Unleashed.log.debug(`Malformed WS message: ${typeof event.data} of length ${String(event.data).length}`);
                return;
            }
            const topic = msg.topic;
            const data = msg.data;

            if (topic === 'state:full') {
                this.isLive = !!data.isLive;
                if (data.startTime) {
                    this.startTime = new Date(data.startTime);
                }
                if (data.endTime) {
                    this.endTime = new Date(data.endTime);
                }
                this.applyDuration(data.duration);
                F1Unleashed.log.verbose('Session loaded');

                this.emit('session:loaded', {
                    sessionType: data.sessionType,
                    isLive: this.isLive,
                    audioInfo: data.audioInfo || null,
                    duration: data.duration,
                    cacheBytes: data.cacheBytes || 0,
                    events: data.events || [],
                    year: data.year,
                    cacheKey: data.cacheKey,
                });

                if (this.startTime && this.endTime) {
                    this.emit('stream:progress', {
                        duration: this.getDuration(),
                    });
                }

                if (data.events && data.events.length > 0) {
                    this.emit('session:events', data.events);
                }

                this.isPlaying = data.isPlaying || false;
                this.speed = data.speed || 1;
                this.finished = !!data.finished;
                this.emit('playback:status', {
                    status: this.isPlaying ? 'playing' : 'paused',
                    isPlaying: this.isPlaying,
                    finished: this.finished,
                });

                if (data.offset !== undefined && this.startTime) {
                    const displayTime = new Date(this.startTime.getTime() + data.offset * 1000);
                    this.clockTime = displayTime;
                    this.emit('clock:update', {
                        time: displayTime,
                        localTime: this.getLocalTime(),
                        offset: data.offset,
                        duration: data.duration,
                    });
                }

            } else if (topic === 'state:restore') {
                this.restoring = true;
                F1Unleashed.log.verbose(`Restore start at ${msg.offset_ms} ms`);
                F1Unleashed.log.debug(`Restore carries ${data.length} messages`);
                this.emit('state:reset', {});
                for (const m of data) {
                    this.emit(m.topic, m.data, m.offset_ms);
                }
                if (this.startTime && msg.offset_ms != null) {
                    this.clockTime = new Date(this.startTime.getTime() + msg.offset_ms);
                }
                this.emit('state:seek-complete', {
                    offset_ms: msg.offset_ms,
                });
                if (this._pendingSeek) {
                    const { offset, started } = this._pendingSeek;
                    this._pendingSeek = null;
                    F1Unleashed.log.verbose(`Seek complete: offset ${offset} s, ${Math.round(performance.now() - started)} ms`);
                }

            } else if (topic === 'state:clock') {
                if (this.restoring) { this.restoring = false; this._flushRenders(); }
                this.applyDuration(data.duration);
                if (this.startTime) {
                    const displayTime = new Date(this.startTime.getTime() + data.offset * 1000);
                    this.clockTime = displayTime;

                    this.emit('clock:update', {
                        time: displayTime,
                        localTime: this.getLocalTime(),
                        offset: data.offset,
                        duration: data.duration,
                    });
                }

            } else if (topic === 'state:status') {
                this.isPlaying = data.isPlaying;
                this.speed = data.speed || 1;
                this.finished = !!data.finished;
                this.emit('playback:status', {
                    status: data.isPlaying ? 'playing' : 'paused',
                    isPlaying: data.isPlaying,
                    finished: this.finished,
                });

            } else if (topic === 'state:stream-progress') {
                if (data.complete) {
                    this.streamComplete = true;
                }
                this.applyDuration(data.duration);
                this.emit('stream:progress', {
                    buffered: data.buffered,
                    duration: data.duration,
                });

            } else if (topic === 'state:events') {
                this.emit('session:events', data || []);

            } else if (topic === 'state:restore-done') {
                F1Unleashed.log.verbose('Restore end');
                this.emit('state:restore-done', data);
                this.restoring = false;
                this._flushRenders();

            } else if (topic === 'error') {
                this.emit('error', data);

            } else if (topic === 'batch') {
                for (const m of data) {
                    this.emit(m.topic, m.data, m.offset_ms);
                }

            } else {
                this.emit(topic, data, msg.offset_ms);
            }
        };

        ws.onmessage = (event) => {
            const started = this._metrics('messageStart', event);
            try {
                handleMessage(event);
            } finally {
                this._metrics('messageEnd', started);
            }
        };

        ws.onclose = () => {
            F1Unleashed.log.info('WebSocket closed');
            if (this._ws === ws) this._ws = null;
            if (this._intentionalClose) { this._intentionalClose = false; return; }
            if (this._reconnectTimer) return;
            const n = this._reconnectAttempts || 0;
            const delay = Math.min(1000 * Math.pow(2, n), 8000);
            this._reconnectAttempts = n + 1;
            this._metrics('connectionClosed');
            F1Unleashed.log.verbose(`WebSocket reconnecting in ${delay} ms (attempt ${n + 1})`);
            this.emit('session:reconnecting', { attempt: n + 1 });
            this._reconnectTimer = setTimeout(() => {
                this._reconnectTimer = null;
                this.connect(this._sessionName);
            }, delay);
        };

        ws.onerror = (error) => {
            F1Unleashed.log.error('WebSocket error:', error);
        };
    },

    send(cmd) {
        if (this._ws && this._ws.readyState === WebSocket.OPEN) {
            this._ws.send(JSON.stringify(cmd));
        }
    },

    reset() {
        this._intentionalClose = true;
        if (this._reconnectTimer) { clearTimeout(this._reconnectTimer); this._reconnectTimer = null; }
        if (this._ws) {
            this._ws.close();
            this._ws = null;
        }
        this.clockTime = null;
        this.startTime = null;
        this.endTime = null;
        this.streamComplete = false;
        this.isLive = false;
    },
};

function togglePlayPause() {
    F1Unleashed.messageBus.send({ cmd: F1Unleashed.messageBus.isPlaying ? 'pause' : 'play' });
    if (typeof F1Unleashed.audio.resetAudioToSync === 'function') {
        F1Unleashed.audio.resetAudioToSync();
    }
}

function seekToOffset(offset) {
    if (F1Unleashed.log.enabled('verbose')) {
        F1Unleashed.messageBus._pendingSeek = { offset, started: performance.now() };
    }
    F1Unleashed.messageBus._metrics('seekStart');
    F1Unleashed.messageBus.emit('seek:start', { offset });
    F1Unleashed.messageBus.send({ cmd: 'seek', offset: offset });
}

function seekLive() {
    seekToOffset(F1Unleashed.messageBus.duration || 0);
}

F1Unleashed.playback.togglePlayPause = togglePlayPause;
F1Unleashed.playback.seekToOffset = seekToOffset;
F1Unleashed.playback.seekLive = seekLive;

document.addEventListener('keydown', (e) => {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;

    if (e.key === ' ') {
        e.preventDefault();
        togglePlayPause();
    } else if (e.key === 'Enter') {
        e.preventDefault();
        const btn = document.getElementById('syncBtn');
        if (btn && btn._syncOffset != null) {
            seekToOffset(btn._syncOffset);
            F1Unleashed.messageBus.send({ cmd: 'play' });
        }
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        const step = e.shiftKey ? 60 : 10;
        const delta = e.key === 'ArrowLeft' ? -step : step;
        seekToOffset(Math.max(0, F1Unleashed.messageBus.getCurrentOffset() + delta));
    } else if ((e.key === '+' || e.key === '=') && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        seekToOffset(F1Unleashed.messageBus.getCurrentOffset() + 1);
    } else if (e.key === '-' && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        F1Unleashed.messageBus.send({ cmd: 'pause' });
        setTimeout(() => F1Unleashed.messageBus.send({ cmd: 'play' }), 100);
    } else if ((e.key === 'm' || e.key === 'M') && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        if (typeof F1Unleashed.audio.toggleMute === 'function') F1Unleashed.audio.toggleMute();
    }
});

document.addEventListener('DOMContentLoaded', async () => {
    await loadTeamColors();

    const params = new URLSearchParams(window.location.search);
    const mode = params.get('mode');

    const targetSession = F1Unleashed.config.sessionId;

    if (targetSession) {
        try {
            let _autoplayed = false;
            F1Unleashed.messageBus.on('session:loaded', () => {
                if (_autoplayed) return;
                _autoplayed = true;
                setTimeout(() => F1Unleashed.messageBus.send({ cmd: 'play' }), 100);
            });
            await F1Unleashed.messageBus.connect(targetSession);
        } catch (error) {
        }
    } else {
        F1Unleashed.messageBus.emit('error', { message: 'No session specified. Use ?year=YEAR&event=EVENT&session=SESSION' });
    }
});
