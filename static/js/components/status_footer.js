(function () {
    const messageBus = F1Unleashed.messageBus;
    const $ = (id) => document.getElementById(id);
    if (!$('statusFooter')) return;

    const INTERNAL = ['state:', 'session:', 'playback:', 'clock:', 'stream:', 'status:'];
    const isData = (t) => t && t !== 'heartbeat' && !INTERNAL.some((p) => t.startsWith(p));

    const HB_YELLOW_S = 30;
    const HB_RED_S = 60;
    let lastHeartbeatMs = null;

    let total = 0, windowCount = 0;
    let finished = false;
    let isLive = false;
    let streamAlive = true;
    let audioBitrate = null;
    let dataEdge = 0;
    let audioEdge = null;

    function fmtBytes(b) {
        if (!b) return '—';
        const u = ['B', 'KB', 'MB', 'GB'];
        let i = 0, v = b;
        while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
        return `${v.toFixed(v < 10 && i > 0 ? 1 : 0)} ${u[i]}`;
    }
    function fmtRate(bps) {
        if (!bps) return '0 KB/s';
        const kb = bps / 1024;
        return kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB/s` : `${kb.toFixed(kb < 10 ? 1 : 0)} KB/s`;
    }
    const light = (el, cls) => { if (el) el.className = 'sf-light ' + cls; };
    function fmtHMS(sec) {
        sec = Math.max(0, Math.floor(sec));
        const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
        const p = (n) => String(n).padStart(2, '0');
        return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
    }

    messageBus.on('session:loaded', (d) => {
        const live = !!(d && d.isLive);
        isLive = live;
        $('sfMode').textContent = live ? 'LIVE' : 'REPLAY';
        $('sfModeDot').className = 'sf-dot ' + (live ? 'live' : 'replay');
        $('sfCache').textContent = fmtBytes(d && d.cacheBytes);
        audioBitrate = (d && d.audioInfo && d.audioInfo.bitrateKbps) || null;
        dataEdge = (d && d.dataEdge) || 0;
        audioEdge = (d && d.audioEdge != null) ? d.audioEdge : null;
        $('sfAudio').textContent = audioBitrate ? `${audioBitrate} kbps` : '—';
        light($('sfAudioLight'), audioBitrate ? 'green' : 'grey');
        document.querySelectorAll('.sf-live-only').forEach((el) => el.classList.toggle('hidden', !live));
    });

    messageBus.on('publisherStatus', (d) => {
        if (!(d && d.keyRejected) || $('sfKey')) return;
        const el = document.createElement('span');
        el.id = 'sfKey';
        el.className = 'sf-item sf-key-rejected';
        el.setAttribute('role', 'alert');
        el.textContent = 'Access key rejected or missing';
        el.title = 'Set the access key in Settings, then load the session again';
        $('statusFooter').prepend(el);
    });

    messageBus.on('state:reset', () => { lastHeartbeatMs = null; finished = false; });
    messageBus.on('heartbeat', () => { lastHeartbeatMs = performance.now(); });
    messageBus.on('streamLive', (d) => { streamAlive = !!(d && d.alive); });
    messageBus.on('bufferEdges', (d) => {
        if (!d) return;
        dataEdge = d.dataEdge || 0;
        audioEdge = (d.audioEdge != null) ? d.audioEdge : null;
    });

    messageBus.on('playback:status', (d) => {
        finished = !!(d && d.finished);
    });

    messageBus.on('status:rates', (d) => {
        if (!d) return;
        if (d.cacheBytes != null) $('sfCache').textContent = fmtBytes(d.cacheBytes);
        if (finished) return;
        $('sfDlDataVal').textContent = fmtRate(d.dataBps);
        $('sfDlAudioVal').textContent = fmtRate(d.audioBps);
    });

    messageBus.on('*', (topic) => {
        if (!isData(topic)) return;
        total++;
        windowCount++;
    });

    let lastTick = performance.now();
    setInterval(() => {
        const now = performance.now();
        const dt = (now - lastTick) / 1000;
        lastTick = now;
        const rate = dt > 0 ? windowCount / dt : 0;
        windowCount = 0;

        $('sfMsgs').textContent = total.toLocaleString();

        const offNow = messageBus.getCurrentOffset();
        $('sfDataBuf').textContent = fmtHMS(dataEdge - offNow);
        $('sfAudioBuf').textContent = audioEdge != null ? fmtHMS(audioEdge - offNow) : '—';

        if (audioBitrate != null) {
            const audioOn = typeof F1Unleashed.audio.availableNow === 'function'
                && F1Unleashed.audio.availableNow();
            $('sfAudio').textContent = audioOn ? `${audioBitrate} kbps` : '0 kbps';
            light($('sfAudioLight'), audioOn ? 'green' : 'grey');
        }

        const streamLight = $('sfStreamLight');
        if (finished) {
            $('sfRate').textContent = '—';
            light(streamLight, 'grey');
            if (streamLight) streamLight.title = 'Session ended';
            const dd = $('sfDlDataVal'), da = $('sfDlAudioVal');
            if (dd) dd.textContent = '—';
            if (da) da.textContent = '—';
            return;
        }

        $('sfRate').textContent = `${rate.toFixed(rate < 10 ? 1 : 0)} msg/s`;

        if (isLive) {
            light(streamLight, streamAlive ? 'green' : 'red');
        } else {
            const playing = messageBus.isPlaying;
            const hbAge = lastHeartbeatMs === null ? null : (now - lastHeartbeatMs) / 1000;
            if (!playing || hbAge === null) light(streamLight, 'grey');
            else if (hbAge <= HB_YELLOW_S) light(streamLight, 'green');
            else if (hbAge <= HB_RED_S) light(streamLight, 'yellow');
            else light(streamLight, 'red');
        }
        if (streamLight) streamLight.removeAttribute('title');
    }, 1000);
})();
