const API_BASE = '/api/v1';

function buildSessionUrl({ page, year, event, session, mode }) {
    const q = new URLSearchParams({
        year: String(year),
        event: String(event || ''),
        session: String(session || ''),
    });
    if (mode) q.set('mode', mode);
    return `/${page}?${q.toString()}`;
}

function sessionHref(page, year, ev, s, entry, mode) {
    const event = entry ? entry.event : ev.cache_key;
    if (!event) return null;
    return buildSessionUrl({
        page,
        year: entry ? entry.year : year,
        event,
        session: entry ? entry.session : s.name,
        mode,
    });
}

function openTimingWindow(url, sessionKey) {
    window.location.href = url;
}

function bindTimingWindow(elementId, url, sessionKey) {
    const el = document.getElementById(elementId);
    if (!el) return;
    el.href = url;
    el.onclick = (e) => {
        e.preventDefault();
        openTimingWindow(url, sessionKey);
    };
}

let authState = {
    isAuthenticated: false,
    subscriptionStatus: null,
    expiresAt: null,
};

let nextSession = null;
let liveSession = null;
let countdownInterval = null;
let liveCheckInterval = null;

F1Unleashed.home.tokenState = {
    lastAuthStatus: null,
    expiredFor: null,
    refetchInFlight: false,
    evalInterval: null,
    EVAL_INTERVAL_MS: 60 * 60 * 1000,
    UNKNOWN_EXPIRY_TEXT: 'unknown expiry date',
};

document.addEventListener('DOMContentLoaded', async () => {
    await checkAuthStatus();
    F1Unleashed.home.tokenState.evalInterval = setInterval(() => F1Unleashed.home.renderAuthIndicator(true), F1Unleashed.home.tokenState.EVAL_INTERVAL_MS);
    await checkForLiveSession();
    startLiveCheck();
    await setupYearDropdown();
    await F1Unleashed.home.refreshCache();
    loadVersionInfo();
});

async function loadVersionInfo() {
    try {
        const data = await fetchJSON(`${API_BASE}/version`);
        const vEl = document.getElementById('appVersion');
        if (vEl && data.version) vEl.textContent = `v${data.version}`;
        if (data.update_available) {
            const up = document.getElementById('updateAvailable');
            if (up) {
                up.textContent = `· Update available${data.latest ? ` (${data.latest})` : ''}`;
                if (data.release_url) up.href = data.release_url;
                up.classList.remove('hidden');
            }
        }
    } catch (e) { }
}

F1Unleashed.home.openCacheFolder = async function() {
    try {
        const resp = await fetch(`${API_BASE}/livetiming/open-cache-folder`, { method: 'POST' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    } catch (e) {
        F1Unleashed.log.error(e);
        alert('Could not open the cache folder.');
    }
};

async function checkAuthStatus() {
    try {
        const data = await fetchJSON(`${API_BASE}/auth/status`);
        authState.isAuthenticated = data.is_authenticated;
        authState.subscriptionStatus = data.subscription_status;
        authState.expiresAt = data.expires_at;
        updateAuthUI(data);
    } catch (error) {
        F1Unleashed.log.error('Error checking auth status:', error);
        updateAuthUI({ is_authenticated: false, error: 'Failed to check status' });
    }
}

F1Unleashed.home.estimateSessionEnd = function(sessionName, startMs) {
    const n = String(sessionName || '').toLowerCase();
    const isRace = (n.includes('race') || /grand\s+prix/.test(n)) && !n.includes('sprint');
    return startMs + (isRace ? 180 : 90) * 60 * 1000;
};

F1Unleashed.home.formatTokenExpiry = function(date) {
    return date.toLocaleString('en-US', {
        weekday: 'long',
        year: 'numeric',
        month: 'long',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        timeZoneName: 'short'
    });
};

F1Unleashed.home.evaluateTokenIndicator = function({ isAuthenticated, expiresAt, session, now, knownExpired }) {
    if (!isAuthenticated) return { colour: 'red', expired: false, unknownExpiry: false, expiryDate: null };
    const nowMs = now instanceof Date ? now.getTime() : Number(now);
    const expiryMs = expiresAt ? new Date(expiresAt).getTime() : NaN;
    if (Number.isNaN(expiryMs)) return { colour: 'yellow', expired: false, unknownExpiry: true, expiryDate: null };
    const expiryDate = new Date(expiryMs);
    if (knownExpired || nowMs > expiryMs) return { colour: 'red', expired: true, unknownExpiry: false, expiryDate };
    const startMs = session && session.session_date ? new Date(session.session_date).getTime() : NaN;
    if (Number.isNaN(startMs)) return { colour: 'green', expired: false, unknownExpiry: false, expiryDate };
    if (startMs - nowMs > 24 * 60 * 60 * 1000) return { colour: 'green', expired: false, unknownExpiry: false, expiryDate };
    const colour = expiryMs >= F1Unleashed.home.estimateSessionEnd(session.session_name, startMs) ? 'green' : 'yellow';
    return { colour, expired: false, unknownExpiry: false, expiryDate };
};

function updateAuthUI(status) {
    F1Unleashed.home.tokenState.lastAuthStatus = status;
    F1Unleashed.home.renderAuthIndicator(false);
}

F1Unleashed.home.renderAuthIndicator = function(allowRefetch) {
    const ts = F1Unleashed.home.tokenState;
    const status = ts.lastAuthStatus;
    if (!status) return;
    const authStatus = document.getElementById('authStatus');
    const loginBtn = document.getElementById('loginBtn');
    const indicator = authStatus.querySelector('.auth-indicator');
    const text = authStatus.querySelector('.auth-text');

    if (!status.is_authenticated) {
        ts.expiredFor = null;
        indicator.className = 'auth-indicator not-logged-in';
        text.textContent = status.error || 'Not logged in';
        authStatus.title = '';
        loginBtn.textContent = 'Login to F1';
        loginBtn.className = 'btn-login';
        return;
    }

    const result = F1Unleashed.home.evaluateTokenIndicator({
        isAuthenticated: true,
        expiresAt: status.expires_at,
        session: liveSession ? liveSession : nextSession,
        now: Date.now(),
        knownExpired: ts.expiredFor !== null && ts.expiredFor === status.expires_at,
    });
    if (result.unknownExpiry && status.expires_at) {
        F1Unleashed.log.warn('Unparseable token expiry date');
    }

    loginBtn.textContent = 'Logout';
    loginBtn.className = 'btn-login logged-in';

    if (result.expired) {
        ts.expiredFor = status.expires_at;
        indicator.className = 'auth-indicator not-logged-in';
        text.textContent = 'Token expired';
        authStatus.title = '';
        if (allowRefetch && !ts.refetchInFlight) {
            ts.refetchInFlight = true;
            checkAuthStatus().finally(() => { ts.refetchInFlight = false; });
        }
        return;
    }

    indicator.className = `auth-indicator logged-in ${result.colour}`;
    if (result.unknownExpiry) {
        text.textContent = `Logged in, ${ts.UNKNOWN_EXPIRY_TEXT}`;
        authStatus.title = 'Token expiry date could not be determined';
    } else {
        text.textContent = `Logged in, token expires ${F1Unleashed.home.formatTokenExpiry(result.expiryDate)}`;
        authStatus.title = result.colour === 'yellow' ? 'Token expires before the end of the next session' : '';
    }
};

async function handleLogin() {
    if (authState.isAuthenticated) {
        try {
            await fetch(`${API_BASE}/auth/logout`, { method: 'POST' });
            await checkAuthStatus();
        } catch (error) {
            F1Unleashed.log.error('Error logging out:', error);
        }
    } else {
        try {
            const response = await fetch(`${API_BASE}/auth/browser-login`, { method: 'POST' });
            const data = await response.json();

            if (data.success) {
                startLoginAttempt(data.novnc_url, data.attempt_id);
            } else {
                showLoginError(data.error || 'Failed to open login window', response.status === 409);
            }
        } catch (error) {
            showLoginError(error.message);
        }
    }
}

async function replaceLoginWindow() {
    try {
        await fetch(`${API_BASE}/auth/browser-login`, { method: 'DELETE' });
    } catch (error) {
        F1Unleashed.log.error('Error closing the login window:', error);
    }
    await handleLogin();
}

let loginPollTimer = null;
let loginAttemptId = null;
let loginNovncUrl = null;
let loginVncRevealed = false;

const LOGIN_POLL_INTERVAL_MS = 1500;
const LOGIN_SILENT_GRACE_MS = 10000;

function startLoginAttempt(novncUrl, attemptId) {
    const modal = document.getElementById('loginModal');
    const content = modal.querySelector('.modal-content');
    const body = document.getElementById('loginModalBody');

    loginAttemptId = attemptId;
    loginNovncUrl = novncUrl;
    loginVncRevealed = false;
    content.classList.remove('modal-content--vnc');
    body.innerHTML = `<p>Checking for an existing F1 session...</p>`;
    modal.classList.add('active');

    const deadline = Date.now() + LOGIN_SILENT_GRACE_MS;
    clearInterval(loginPollTimer);
    loginPollTimer = setInterval(() => pollLoginStatus(attemptId, deadline), LOGIN_POLL_INTERVAL_MS);
}

const VNC_SPLASH_TIMEOUT_MS = 15000;
const VNC_CONNECT_POLL_MS = 300;
let vncConnectTimer = null;
let vncTimeoutTimer = null;

function vncChromeCss() {
    return [
        'html, body { background: #0a0a0a !important; }',
        '.noVNC_logo, #noVNC_control_bar hr, #noVNC_status, #noVNC_transition, #noVNC_view_drag_button, #noVNC_mobile_buttons, #noVNC_toggle_extra_keys_button, #noVNC_power_button, #noVNC_fullscreen_button, #noVNC_settings_button, #noVNC_disconnect_button { display: none !important; }',
        '#noVNC_container { background: #0a0a0a !important; }',
    ].join('\n');
}

function vncSplashHtml(message) {
    const text = String(message).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    return `<div class="vnc-splash-title">F1 Unleashed</div><div class="vnc-splash-spinner"></div><div class="vnc-splash-text">${text}</div>`;
}

function vncIsConnected(doc) {
    try {
        return !!(doc && doc.documentElement && doc.documentElement.classList.contains('noVNC_connected'));
    } catch (e) {
        return false;
    }
}

function stopVncWatch() {
    clearInterval(vncConnectTimer);
    clearTimeout(vncTimeoutTimer);
    vncConnectTimer = null;
    vncTimeoutTimer = null;
}

function watchVncFrame(frame, splash) {
    stopVncWatch();
    const dropSplash = () => {
        stopVncWatch();
        splash.remove();
    };
    frame.addEventListener('load', () => {
        let doc = null;
        try {
            doc = frame.contentDocument;
            if (doc && doc.head) {
                const style = doc.createElement('style');
                style.textContent = vncChromeCss();
                doc.head.appendChild(style);
                frame.style.background = '#0a0a0a';
            }
        } catch (e) {
            doc = null;
        }
        if (!doc) {
            dropSplash();
            return;
        }
        clearInterval(vncConnectTimer);
        vncConnectTimer = setInterval(() => {
            let current = null;
            try { current = frame.contentDocument; } catch (e) { dropSplash(); return; }
            if (vncIsConnected(current)) dropSplash();
        }, VNC_CONNECT_POLL_MS);
    });
    vncTimeoutTimer = setTimeout(() => {
        const text = splash.querySelector('.vnc-splash-text');
        if (text) text.textContent = 'Still connecting. Close this window and try again if nothing appears.';
        splash.classList.add('vnc-splash--timeout');
    }, VNC_SPLASH_TIMEOUT_MS);
}

function revealLoginVnc() {
    const modal = document.getElementById('loginModal');
    const content = modal.querySelector('.modal-content');
    const body = document.getElementById('loginModalBody');

    loginVncRevealed = true;
    content.classList.add('modal-content--vnc');
    body.innerHTML = `<div class="vnc-stage"><iframe class="vnc-frame" src="${F1Unleashed.ui.escapeHtml(loginNovncUrl)}" allow="clipboard-read; clipboard-write"></iframe><div class="vnc-splash">${vncSplashHtml('Connecting to the F1 login window...')}</div></div>`;
    const frame = body.querySelector('.vnc-frame');
    const splash = body.querySelector('.vnc-splash');
    if (frame && splash) watchVncFrame(frame, splash);
}

async function pollLoginStatus(attemptId, deadline) {
    try {
        const response = await fetch(`${API_BASE}/auth/browser-login/${attemptId}/status`);
        if (!response.ok) return;
        const data = await response.json();
        if (data.is_authenticated) {
            clearInterval(loginPollTimer);
            loginPollTimer = null;
            loginAttemptId = null;
            closeLoginModal();
            await checkAuthStatus();
        } else if (data.error || ['failed', 'error', 'not_found'].includes(data.status)) {
            clearInterval(loginPollTimer);
            loginPollTimer = null;
            loginAttemptId = null;
            showLoginError(data.error || 'Login attempt failed');
        } else if (!loginVncRevealed && Date.now() >= deadline) {
            revealLoginVnc();
        }
    } catch (error) {
    }
}

function showLoginError(error, canReplace = false) {
    stopVncWatch();
    const modal = document.getElementById('loginModal');
    const content = modal.querySelector('.modal-content');
    const body = document.getElementById('loginModalBody');

    content.classList.remove('modal-content--vnc');
    body.innerHTML = `
        <p class="login-error-text">Login failed: ${F1Unleashed.ui.escapeHtml(error)}</p>
        <div class="modal-actions">
            ${canReplace ? '<button type="button" class="btn-secondary btn-replace-login">Close it and log in</button>' : ''}
            <button onclick="F1Unleashed.home.closeLoginModal()" class="btn-secondary">Close</button>
        </div>
    `;
    if (canReplace) body.querySelector('.btn-replace-login')?.addEventListener('click', replaceLoginWindow);

    modal.classList.add('active');
}

function closeLoginModal() {
    stopVncWatch();
    const modal = document.getElementById('loginModal');
    modal.classList.remove('active');
    modal.querySelector('.modal-content')?.classList.remove('modal-content--vnc');

    if (loginPollTimer) {
        clearInterval(loginPollTimer);
        loginPollTimer = null;
    }
    if (loginAttemptId) {
        fetch(`${API_BASE}/auth/browser-login/${loginAttemptId}`, { method: 'DELETE' }).catch(() => {});
        loginAttemptId = null;
    }
    loginNovncUrl = null;
    loginVncRevealed = false;
}

F1Unleashed.home.handleLogin = handleLogin;
F1Unleashed.home.closeLoginModal = closeLoginModal;
F1Unleashed.home.vncChromeCss = vncChromeCss;
F1Unleashed.home.vncSplashHtml = vncSplashHtml;
F1Unleashed.home.vncIsConnected = vncIsConnected;

document.getElementById('loginModal')?.addEventListener('click', (e) => {
    if (e.target.id === 'loginModal') closeLoginModal();
});

F1Unleashed.home.checkNowVisible = function(status) {
    return !status || !String(status).trim();
};

F1Unleashed.home.applyConnectionStatus = function(status) {
    const statusEl = document.getElementById('connectionStatus');
    if (statusEl) statusEl.textContent = status || '';
    const panel = document.getElementById('checkNowPanel');
    if (panel) panel.hidden = !F1Unleashed.home.checkNowVisible(status);
};

async function checkForLiveSession() {
    try {
        const r = await fetch(`${API_BASE}/schedule/connection-status`);
        const d = r.ok ? await r.json() : null;
        F1Unleashed.home.applyConnectionStatus((d && d.status) || '');
    } catch (e) {
        F1Unleashed.home.applyConnectionStatus('');
    }
    try {
        const response = await fetch(`${API_BASE}/schedule/live-capture`);

        if (response.status === 204) {
            await setLiveSession(null);
            if (!nextSession || sessionHasStarted(nextSession)) {
                nextSession = null;
                await loadNextSession();
            }
            return;
        }

        if (!response.ok) {
            if (!nextSession || sessionHasStarted(nextSession)) {
                nextSession = null;
                await loadNextSession();
            }
            return;
        }

        const data = await response.json();
        showLiveSession(data);
        await setLiveSession(data);
        startLiveCheck();

    } catch (error) {
        F1Unleashed.log.error('Error checking live session:', error);
        if (!nextSession || sessionHasStarted(nextSession)) {
            nextSession = null;
            await loadNextSession();
        }
    }
}

F1Unleashed.home.checkForLiveSession = checkForLiveSession;

F1Unleashed.home.checkNowMessage = function(result) {
    if (!result) return 'Check failed';
    if (result.capturing && result.available) return `Connected: ${result.reason}`;
    if (result.capturing) return `Connecting: ${result.reason}`;
    return `Not started: ${result.reason || 'unknown'}`;
};

async function checkSignalrNow() {
    const btn = document.getElementById('checkNowBtn');
    const out = document.getElementById('checkNowResult');
    if (btn) btn.disabled = true;
    if (out) out.textContent = 'Checking...';
    try {
        const response = await fetch(`${API_BASE}/schedule/check-now`, { method: 'POST' });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const result = await response.json();
        if (out) out.textContent = F1Unleashed.home.checkNowMessage(result);
        if (result.capturing) await checkForLiveSession();
    } catch (error) {
        if (out) out.textContent = `Check failed: ${error.message}`;
    } finally {
        if (btn) btn.disabled = false;
    }
}
F1Unleashed.home.checkSignalrNow = checkSignalrNow;

function sessionHasStarted(s) {
    return !!(s && s.session_date && new Date(s.session_date) <= new Date());
}

function startLiveCheck() {
    if (liveCheckInterval) return;
    liveCheckInterval = setInterval(checkForLiveSession, 30000);
}

function showLiveSession(data) {
    if (countdownInterval) {
        clearInterval(countdownInterval);
        countdownInterval = null;
    }

    document.getElementById('nextEventName').textContent = data.event_name;
    document.getElementById('nextSessionName').textContent = data.session_name;
    document.getElementById('countdownTimer').classList.add('hidden');
    document.getElementById('liveIndicator').classList.remove('hidden');
    document.getElementById('countdownDate').classList.add('hidden');

    const liveBadge = document.querySelector('.live-badge');
    liveBadge.textContent = 'LIVE';
    liveBadge.classList.remove('pre-session');

    document.getElementById('liveMessage').textContent =
        `${data.event_name} - ${data.session_name} is live`;

    const year = new Date().getFullYear();
    const target = {
        page: data.page,
        year,
        event: data.cache_key,
        session: data.session_name || data.session_type,
    };
    const linkable = !!target.event;
    for (const id of ['btnLive', 'btnFromStart']) {
        const btn = document.getElementById(id);
        if (btn) btn.classList[linkable ? 'remove' : 'add']('hidden');
    }
    const reason = document.getElementById('liveUnavailable');
    if (reason) {
        reason.textContent = linkable ? '' : 'No link: this event is not in the calendar yet';
        reason.classList[linkable ? 'add' : 'remove']('hidden');
    }
    if (linkable) {
        const liveUrl = buildSessionUrl({ ...target, mode: 'live' });
        const startUrl = buildSessionUrl({ ...target, mode: 'start' });
        bindTimingWindow('btnLive', liveUrl, liveUrl);
        bindTimingWindow('btnFromStart', startUrl, startUrl);
    }

    document.getElementById('countdownSection').classList.add('is-live');
    document.getElementById('countdownSection').classList.remove('past-event');
}

function sanitizeLocation(location) {
    const folded = String(location || '').normalize('NFKD').replace(/[̀-ͯ]/g, '');
    return folded.replace(/[^A-Za-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
}
const _norm = (x) => String(x || '').toLowerCase().replace(/[\s_]+/g, '');
function liveKey(s) {
    return s ? `${s.meeting_key || 0}|${_norm(s.session_name || s.session_type)}` : '';
}
function isEventLive(ev) {
    return !!(liveSession && ev && _norm(liveSession.location) === _norm(ev.location));
}
function isSessionLive(ev, s) {
    if (!isEventLive(ev)) return false;
    return _norm(liveSession.session_name) === _norm(s.name)
        || _norm(liveSession.session_type) === _norm(s.name);
}
function liveActionHtml(liveHref, key) {
    if (liveHref) return `<a class="ses-btn live" href="${liveHref}" target="_self">Watch live</a>`;
    const id = `liveReason-${String(key || 'x').replace(/[^A-Za-z0-9]+/g, '-')}`;
    return `<button type="button" class="ses-btn live" aria-disabled="true" aria-describedby="${id}">Watch live</button>`
        + `<span class="ses-reason" id="${id}">Not in the calendar yet</span>`;
}
function liveHrefFor(year, ev, s, sessionType, entry) {
    return sessionHref(sessionType, year, ev, s, entry, 'live');
}
async function setLiveSession(data) {
    if (liveKey(data) === liveKey(liveSession)) return;
    liveSession = data;
    F1Unleashed.home.renderAuthIndicator(true);
    await onLiveStateChange();
}
async function onLiveStateChange() {
    try { await loadCachedKeys(); } catch (e) {}
    const pop = document.querySelector('.session-popover');
    if (pop) {
        markLiveCards();
        const round = pop.dataset.round;
        const ev = currentEvents.find(e => e.round === round);
        if (ev) pop.innerHTML = renderSessionPopoverHtml(currentYear, ev);
    } else if (currentEvents.length) {
        renderScheduleCards(currentYear, currentEvents);
    }
}
function markLiveCards() {
    document.querySelectorAll('.gp-card').forEach((card) => {
        const round = card.dataset.round;
        const ev = currentEvents.find(e => e.round === round);
        card.classList.toggle('live', !!(ev && isEventLive(ev)));
    });
}

async function loadNextSession() {
    try {
        const data = await fetchJSON(`${API_BASE}/schedule/next-session`);
        if (!data || !data.event_name || !data.session_date) {
            throw new Error('empty next-session');
        }
        nextSession = data;
        F1Unleashed.home.renderAuthIndicator(true);
        updateCountdownDisplay();
        showCountdown();
        startCountdown();
    } catch (error) {
        F1Unleashed.log.error('Error loading next session:', error);
        F1Unleashed.home.renderAuthIndicator(true);
        document.getElementById('nextEventName').textContent = 'No upcoming sessions';
        document.getElementById('nextSessionName').textContent = '';
        document.getElementById('countdownTimer').classList.add('hidden');
        document.getElementById('liveIndicator').classList.add('hidden');
    }
}

function showCountdown() {
    document.getElementById('countdownTimer').classList.remove('hidden');
    document.getElementById('liveIndicator').classList.add('hidden');
    document.getElementById('countdownDate').classList.remove('hidden');
    document.getElementById('countdownSection').classList.remove('is-live');
}

function updateCountdownDisplay() {
    if (!nextSession) return;

    document.getElementById('nextEventName').textContent = nextSession.event_name;
    document.getElementById('nextSessionName').textContent = nextSession.session_name;

    const sessionDate = new Date(nextSession.session_date);
    document.getElementById('countdownDate').textContent = sessionDate.toLocaleString('en-US', {
        weekday: 'long',
        year: 'numeric',
        month: 'long',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        timeZoneName: 'short'
    });
}

function startCountdown() {
    if (countdownInterval) {
        clearInterval(countdownInterval);
    }

    updateCountdownTimer();
    countdownInterval = setInterval(updateCountdownTimer, 1000);
}

function updateCountdownTimer() {
    if (!nextSession) return;

    const now = new Date();
    const sessionDate = new Date(nextSession.session_date);
    const diff = sessionDate - now;

    if (diff <= 0) {
        clearInterval(countdownInterval);
        countdownInterval = null;

        document.getElementById('countdownTimer').classList.add('hidden');
        const liveBadge = document.querySelector('.live-badge');
        liveBadge.textContent = 'STARTING';
        liveBadge.classList.add('pre-session');
        document.getElementById('liveIndicator').classList.remove('hidden');
        document.getElementById('liveMessage').textContent =
            `${nextSession.event_name} - ${nextSession.session_name} starting soon...`;

        checkForLiveSession();
        startLiveCheck();
        return;
    }

    const days = Math.floor(diff / (1000 * 60 * 60 * 24));
    const hours = Math.floor((diff % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60));
    const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
    const seconds = Math.floor((diff % (1000 * 60)) / 1000);

    document.getElementById('days').textContent = days;
    document.getElementById('hours').textContent = hours.toString().padStart(2, '0');
    document.getElementById('minutes').textContent = minutes.toString().padStart(2, '0');
    document.getElementById('seconds').textContent = seconds.toString().padStart(2, '0');
}

async function fetchJSON(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
}

let cachedKeysByLocation = {};
let currentYear = null;
let currentEvents = [];

async function setupYearDropdown() {
    const sel = document.getElementById('yearSelect');
    if (!sel) return;
    let years = [];
    try {
        const data = await fetchJSON(`${API_BASE}/years`);
        years = data.years || [];
    } catch (e) {
        const current = new Date().getFullYear();
        years = [current, current - 1, current - 2];
    }
    sel.innerHTML = years
        .map(y => `<option value="${y}">${y}</option>`)
        .join('');
    const calendarYear = String(new Date().getFullYear());
    sel.value = years.includes(parseInt(calendarYear, 10)) ? calendarYear : String(years[0]);
    sel.addEventListener('change', () => loadSchedule(parseInt(sel.value, 10)));
    await loadSchedule(parseInt(sel.value, 10));
}

async function loadSchedule(year) {
    const grid = document.getElementById('scheduleGrid');
    if (!grid) return;
    currentYear = year;
    grid.innerHTML = '<div class="loading">Loading…</div>';
    try {
        const data = await fetchJSON(`${API_BASE}/schedule/${year}`);
        const events = data.events || [];
        currentEvents = events;
        await loadCachedKeys();
        renderScheduleCards(year, events);
    } catch (e) {
        grid.innerHTML = `<div class="loading error">Failed to load ${year} schedule.</div>`;
    }
}

async function loadCachedKeys() {
    try {
        const sessions = await fetchJSON(`${API_BASE}/livetiming/cached`);
        cachedKeysByLocation = {};
        for (const s of sessions) {
            const key = `${s.year || ''}|${sanitizeLocation(s.location || '').toLowerCase()}`;
            if (!cachedKeysByLocation[key]) cachedKeysByLocation[key] = {};
            const cleanName = String(s.session || '')
                .replace(/^\d+\s+/, '')
                .toLowerCase();
            cachedKeysByLocation[key][cleanName] = s;
        }
    } catch (e) { }
}

function eventCacheKey(ev) {
    return `${currentYear || ''}|${sanitizeLocation(ev.location || '').toLowerCase()}`;
}
function eventHasAnyCached(ev) {
    const map = cachedKeysByLocation[eventCacheKey(ev)];
    return !!(map && Object.keys(map).length > 0);
}

const SESSION_NAME_ALIASES = {
    fp1: 'practice1', fp2: 'practice2', fp3: 'practice3',
    q: 'qualifying', sq: 'sprintqualifying', s: 'sprint', r: 'race',
    grandprix: 'race',
};

function canonicalSessionName(name) {
    const key = String(name || '').toLowerCase().replace(/\s+/g, '');
    return SESSION_NAME_ALIASES[key] || key;
}

function sessionCachedEntry(ev, sessionName) {
    const map = cachedKeysByLocation[eventCacheKey(ev)];
    return map ? map[canonicalSessionName(sessionName)] : null;
}

function sessionIsCached(ev, sessionName) {
    return !!sessionCachedEntry(ev, sessionName);
}

function eventAllCached(ev) {
    const ss = ev.sessions || [];
    if (ss.length === 0) return false;
    return ss.every(s => sessionIsCached(ev, s.name));
}

function eventIsOpenable(ev, now, cached, live) {
    if (cached || live) return true;
    const raceDate = new Date(ev.date);
    if (!isNaN(raceDate) && raceDate < now) return true;
    return (ev.sessions || []).some(s => {
        const sd = s.date_utc ? new Date(s.date_utc) : null;
        return sd && !isNaN(sd) && sd <= now;
    });
}

const trackMapCache = new Map();
const trackMapInflight = new Map();

const MISSING_THUMB_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M21 16l-5-5-8 8"/><path d="M3 3l18 18"/></svg>';

function trackMapKey(year, ev) {
    return `${year}|${ev.cache_key}`;
}

function sanitizeTrackSvg(text, parser) {
    const SVG_NS = 'http://www.w3.org/2000/svg';
    const doc = (parser || new DOMParser()).parseFromString(String(text || ''), 'image/svg+xml');
    const root = doc.documentElement;
    if (!root || root.localName !== 'svg' || root.namespaceURI !== SVG_NS) return null;
    if (doc.getElementsByTagName('parsererror').length) return null;
    const viewBox = root.getAttribute('viewBox') || '';
    if (!/^[-\d.eE+\s,]+$/.test(viewBox)) return null;
    const allowed = {
        d: /^[-\dMmLlHhVvCcSsQqTtAaZz.eE+,\s]*$/,
        transform: /^[\w\s().,+-]*$/,
    };
    let paths = 0;
    const attrs = (el) => {
        let out = '';
        for (const key of Object.keys(allowed)) {
            const v = el.getAttribute(key);
            if (v !== null && allowed[key].test(v)) out += ` ${key}="${v}"`;
        }
        return out;
    };
    const isOutline = (el) => /(^|\s)track-outline(\s|$)/.test(el.getAttribute('class') || '');
    const walk = (node) => {
        let out = '';
        for (const child of node.children) {
            if (child.namespaceURI !== SVG_NS) continue;
            const name = child.localName;
            if (name === 'g') {
                out += `<g${attrs(child)}>${walk(child)}</g>`;
            } else if (name === 'path' && isOutline(child)) {
                paths += 1;
                out += `<path class="track-outline"${attrs(child)}/>`;
            }
        }
        return out;
    };
    const body = walk(root);
    if (!paths) return null;
    return `<svg xmlns="${SVG_NS}" viewBox="${viewBox}">${body}</svg>`;
}

function trackThumbHtml(year, ev, fetched) {
    const missing = '<div class="gp-thumb gp-thumb-missing" role="img" aria-label="Track map not available" title="Track map not available">' + MISSING_THUMB_SVG + '</div>';
    if (!ev.track_map || !ev.cache_key) return missing;
    const entry = fetched || trackMapCache.get(trackMapKey(year, ev));
    if (!entry) return '<div class="gp-thumb gp-thumb-loading"></div>';
    if (!entry.svg) return missing;
    const cls = ev.calibrated ? 'gp-track-solid' : 'gp-track-dotted';
    const label = ev.calibrated ? 'Track map, calibrated' : 'Track map, not calibrated';
    return `<div class="gp-thumb gp-thumb-map" role="img" aria-label="${label}" title="${label}">${entry.svg.replace('<svg ', `<svg class="${cls}" aria-hidden="true" `)}</div>`;
}

async function fetchTrackMap(year, ev, sanitize = sanitizeTrackSvg) {
    const key = trackMapKey(year, ev);
    if (trackMapCache.has(key)) return trackMapCache.get(key);
    if (trackMapInflight.has(key)) return trackMapInflight.get(key);
    const job = (async () => {
        let svg = null;
        try {
            const res = await fetch(`${API_BASE}/tracks/${year}/${encodeURIComponent(ev.cache_key)}/map`);
            if (res.ok) svg = sanitize(await res.text());
        } catch (e) { svg = null; }
        const entry = { svg };
        if (svg) trackMapCache.set(key, entry);
        trackMapInflight.delete(key);
        return entry;
    })();
    trackMapInflight.set(key, job);
    return job;
}

async function loadTrackMaps(year, events, sanitize) {
    const wanted = events.filter(e => e.track_map && e.cache_key && !trackMapCache.has(trackMapKey(year, e)));
    await Promise.all(wanted.map(async (e) => {
        const entry = await fetchTrackMap(year, e, sanitize);
        if (currentYear !== year) return;
        const thumb = document.querySelector(`.gp-card[data-round="${e.round}"] .gp-thumb`);
        if (thumb) thumb.outerHTML = trackThumbHtml(year, e, entry);
    }));
}

function renderScheduleCards(year, events) {
    const grid = document.getElementById('scheduleGrid');
    if (!grid) return;
    if (events.length === 0) {
        grid.innerHTML = '<div class="loading">No events for this season.</div>';
        return;
    }
    const now = new Date();
    let html = '';
    for (const e of events) {
        const cached = eventHasAnyCached(e);
        const live = isEventLive(e);
        const past = eventIsOpenable(e, now, cached, live);
        const cardCls = [
            'gp-card',
            past ? '' : 'upcoming',
            cached ? 'cached' : '',
            live ? 'live' : '',
        ].filter(Boolean).join(' ');
        const onclick = past ? `onclick="F1Unleashed.home.toggleEvent(event, '${e.round}')"` : '';
        const badge = live
            ? '<span class="gp-badge live" title="Session live now">LIVE</span>'
            : cached
                ? '<span class="gp-badge cached" title="Sessions cached locally">✓</span>'
                : (past ? '<span class="gp-badge missing" title="Not cached">·</span>' : '');
        html += `
            <div class="${cardCls}" data-round="${e.round}" ${onclick}>
                <div class="gp-row1">
                    <span class="gp-round">${e.round}</span>
                    ${badge}
                </div>
                <div class="gp-name">${F1Unleashed.ui.escapeHtml(e.name)}</div>
                <div class="gp-loc">${F1Unleashed.ui.escapeHtml(e.location)}, ${F1Unleashed.ui.escapeHtml(e.country)}</div>
                <div class="gp-date">${F1Unleashed.ui.escapeHtml(eventDateRange(e))}</div>
                ${trackThumbHtml(year, e)}
            </div>
        `;
    }
    grid.innerHTML = html;
    loadTrackMaps(year, events);
}

function eventDateRange(ev) {
    const fmt = d => d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
    const ss = ev.sessions || [];
    const dates = ss.map(s => s.date_utc ? new Date(s.date_utc) : null).filter(d => d && !isNaN(d));
    if (dates.length >= 2) {
        const lo = new Date(Math.min(...dates.map(d => d.getTime())));
        const hi = new Date(Math.max(...dates.map(d => d.getTime())));
        const a = fmt(lo), b = fmt(hi);
        return a === b ? a : `${a} – ${b}`;
    }
    return fmt(new Date(ev.date));
}

function renderSessionPopoverHtml(year, ev) {
    const sessions = ev.sessions || [];
    let cards = '';
    for (const s of sessions) {
        const entry = sessionCachedEntry(ev, s.name);
        const cached = !!entry;
        const sd = s.date_utc ? new Date(s.date_utc) : null;
        const dlabel = sd ? sd.toLocaleString('en-GB', {
            weekday: 'short', day: 'numeric', month: 'short',
            hour: '2-digit', minute: '2-digit', hour12: false,
        }) : '';
        const sessionType = sessionTypeFromName(s.name);
        const openUrl = cached ? sessionHref(sessionType, year, ev, s, entry) : '';
        const isLive = isSessionLive(ev, s);
        const future = !!(sd && sd > new Date() && !cached && !isLive);
        const liveHref = isLive ? liveHrefFor(year, ev, s, sessionType, entry) : null;
        const action = isLive
            ? liveActionHtml(liveHref, `${ev.cache_key || ev.name}-${s.name}`)
            : cached
                ? `<a class="ses-btn open" href="${openUrl}" target="_self">Replay</a>`
                : future
                    ? `<button class="ses-btn download" disabled title="Session hasn't started yet">Download</button>`
                    : `<button class="ses-btn download" onclick="F1Unleashed.home.downloadSession(${year}, '${F1Unleashed.ui.escapeHtml(ev.name)}', '${F1Unleashed.ui.escapeHtml(s.name)}', this)">Download</button>`;
        cards += `
            <div class="session-card${cached ? ' cached' : ''}${future ? ' future' : ''}">
                <div class="ses-name">${F1Unleashed.ui.escapeHtml(s.name)}</div>
                <div class="ses-when">${F1Unleashed.ui.escapeHtml(dlabel)}</div>
                ${renderSessionStatusIcons(entry, year, ev, s)}
                ${action}
            </div>
        `;
    }
    const now = new Date();
    const pastSessions = (ev.sessions || []).filter(s => {
        const sd = s.date_utc ? new Date(s.date_utc) : null;
        return sd && sd <= now && !isSessionLive(ev, s);
    });
    const pastCachedN = pastSessions.filter(s => sessionIsCached(ev, s.name)).length;
    const dlAll = (label, extra, title) =>
        `<button class="ses-btn download-all" onclick="F1Unleashed.home.downloadAllSessions(${year}, '${F1Unleashed.ui.escapeHtml(ev.name)}', this${extra})" title="${title}">${label}</button>`;
    let downloadAllBtn;
    if (pastSessions.length === 0) {
        downloadAllBtn = `<button class="ses-btn download-all" disabled title="No finished sessions yet">Download all</button>`;
    } else if (pastCachedN === pastSessions.length) {
        downloadAllBtn = dlAll('Re-download all', ', true', 'Re-download all timing data');
    } else if (pastCachedN > 0) {
        downloadAllBtn = dlAll('Download missing', '', 'Download the sessions not yet on disk');
    } else {
        downloadAllBtn = dlAll('Download all', '', 'Download all sessions');
    }
    cards += `
        <div class="session-card actions">
            ${downloadAllBtn}
        </div>
    `;
    return cards;
}

function statusClass(status) {
    return status === 'present' ? 'st-ok' : 'st-absent';
}

function renderSessionStatusIcons(entry, year, ev, s) {
    const dataS  = (entry && entry.data_status)
        || (entry && entry.has_jsonl ? 'present' : 'absent');
    const audioS = (entry && entry.audio_status)
        || (entry && entry.has_audio ? 'present' : 'absent');
    const wxS    = (entry && entry.weather_status) || 'absent';

    const fileSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>`;
    const audioSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" stroke="none"><path d="M3 9v6h4l5 5V4L7 9H3z"/><path d="M16.5 12c0-1.77-1.02-3.29-2.5-4.03v8.05c1.48-.73 2.5-2.25 2.5-4.02z"/></svg>`;
    const wxSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17.5 19a4.5 4.5 0 0 0 0-9 6 6 0 0 0-11.6 1.5A3.5 3.5 0 0 0 6.5 19z"/></svg>`;

    const tip = (label, st) => `${label} ${st === 'present' ? 'present' : 'absent'}`;
    const dlBtn = entry
        ? `<button class="ses-redl" title="Re-download timing data" onclick="F1Unleashed.home.redownloadSession(${year}, '${F1Unleashed.ui.escapeHtml(ev.name)}', '${F1Unleashed.ui.escapeHtml(s.name)}', this)">&#8595;</button>`
        : '';

    return `
        <div class="ses-icons">
            <div class="ses-ico-col">
                <span class="ses-ico ${statusClass(dataS)}" title="${F1Unleashed.ui.escapeHtml(tip('Timing data', dataS))}">${fileSvg}</span>
                ${dlBtn}
            </div>
            <div class="ses-ico-col">
                <span class="ses-ico ${statusClass(audioS)}" title="${F1Unleashed.ui.escapeHtml(tip('Audio', audioS))}">${audioSvg}</span>
            </div>
            <div class="ses-ico-col">
                <span class="ses-ico ${statusClass(wxS)}" title="${F1Unleashed.ui.escapeHtml(tip('Weather data', wxS))}">${wxSvg}</span>
            </div>
        </div>
    `;
}

function sessionTypeFromName(name) {
    const n = (name || '').toLowerCase();
    if ((n.includes('race') || /grand\s+prix/.test(n)) && !n.includes('sprint')) return 'race';
    if (n.includes('sprint qualifying') || n.includes('sprint shootout')) return 'qualifying';
    if (n.includes('sprint')) return 'race';
    if (n.includes('qualifying')) return 'qualifying';
    return 'practice';
}

F1Unleashed.home.toggleEvent = function(evt, round) {
    const existing = document.querySelector('.session-popover');
    const existingBackdrop = document.querySelector('.session-popover-backdrop');
    const currentRound = existing ? existing.dataset.round : null;
    if (existing) existing.remove();
    if (existingBackdrop) existingBackdrop.remove();
    if (currentRound === round) return;

    const ev = currentEvents.find(e => e.round === round);
    if (!ev) return;
    const card = (evt && evt.currentTarget) || document.querySelector(`.gp-card[data-round="${round}"]`);
    if (!card) return;

    const backdrop = document.createElement('div');
    backdrop.className = 'session-popover-backdrop';
    backdrop.onclick = closeSessionPopover;
    document.body.appendChild(backdrop);

    const pop = document.createElement('div');
    pop.className = 'session-popover';
    pop.dataset.round = String(round);
    pop.innerHTML = renderSessionPopoverHtml(currentYear, ev);
    const grid = document.getElementById('scheduleGrid');
    grid.appendChild(pop);

    const gridRect = grid.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    const top = (cardRect.bottom - gridRect.top) + 6;
    let left = cardRect.left - gridRect.left;
    const maxLeft = grid.clientWidth - pop.offsetWidth;
    if (left > maxLeft) left = Math.max(0, maxLeft);
    pop.style.top = `${top}px`;
    pop.style.left = `${left}px`;
};

function closeSessionPopover() {
    const p = document.querySelector('.session-popover');
    const b = document.querySelector('.session-popover-backdrop');
    if (p) p.remove();
    if (b) b.remove();
}
F1Unleashed.home.closeSessionPopover = closeSessionPopover;

F1Unleashed.home.downloadSession = async function(year, eventName, sessionName, btn) {
    btn.disabled = true;
    btn.textContent = 'Downloading…';
    try {
        const resp = await fetch(`${API_BASE}/livetiming/fetch`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                year, meeting_name: eventName,
                session_type: sessionName,
            }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        await loadCachedKeys();
        renderScheduleCards(currentYear, currentEvents);
        F1Unleashed.home.refreshCache();
    } catch (e) {
        btn.disabled = false;
        btn.textContent = 'Retry';
        F1Unleashed.log.error(e);
    }
};

F1Unleashed.home.redownloadSession = async function(year, eventName, sessionName, btn) {
    btn.disabled = true;
    const prev = btn.innerHTML;
    btn.innerHTML = '…';
    try {
        const resp = await fetch(`${API_BASE}/livetiming/fetch`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                year, meeting_name: eventName,
                session_type: sessionName, force: true,
            }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        await loadCachedKeys();
        renderScheduleCards(currentYear, currentEvents);
        F1Unleashed.home.refreshCache();
        closeSessionPopover();
    } catch (e) {
        btn.disabled = false;
        btn.innerHTML = prev;
        F1Unleashed.log.error(e);
        alert(`Re-download failed: ${e.message}`);
    }
};

F1Unleashed.home.downloadAllSessions = async function(year, eventName, btn, force) {
    btn.disabled = true;
    btn.textContent = 'Downloading…';
    const ev = currentEvents.find(e => e.name === eventName);
    if (!ev) { btn.disabled = false; btn.textContent = 'Download all'; return; }
    const now = new Date();
    const failed = [];
    for (const s of (ev.sessions || [])) {
        const sd = s.date_utc ? new Date(s.date_utc) : null;
        if (sd && sd > now) continue;
        if (isSessionLive(ev, s)) continue;
        if (!force && sessionIsCached(ev, s.name)) continue;
        try {
            const res = await fetch(`${API_BASE}/livetiming/fetch`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    year, meeting_name: eventName,
                    session_type: s.name,
                    force: !!force,
                }),
            });
            if (!res.ok) {
                let detail = `HTTP ${res.status}`;
                try { detail = (await res.json()).detail || detail; } catch (_) {}
                failed.push(`${s.name}: ${detail}`);
            }
        } catch (e) {
            F1Unleashed.log.error(e);
            failed.push(`${s.name}: ${e.message}`);
        }
    }
    await loadCachedKeys();
    renderScheduleCards(currentYear, currentEvents);
    F1Unleashed.home.refreshCache();
    if (failed.length) alert(`Download failed for:\n${failed.join('\n')}`);
};

F1Unleashed.home.refreshCache = async function() {
    const listEl = document.getElementById('cachedList');
    const countEl = document.getElementById('cachedCount');
    const sizeEl = document.getElementById('cachedSize');
    if (!listEl) return;
    try {
        const sessions = await fetchJSON(`${API_BASE}/livetiming/cached`);
        countEl.textContent = sessions.length;
        let totalBytes = 0;
        const byEvent = {};
        for (const s of sessions) {
            const mb = s.size_mb || 0;
            totalBytes += mb * 1024 * 1024;
            const loc = s.location || s.meeting || '?';
            if (!byEvent[loc]) byEvent[loc] = [];
            byEvent[loc].push(s);
        }
        sizeEl.textContent = formatBytes(totalBytes);
        const eventsByRecency = Object.keys(byEvent).map(loc => {
            const ss = byEvent[loc];
            const latest = ss.map(s => s.modified || '').sort().slice(-1)[0] || '';
            return { loc, sessions: ss, latest };
        }).sort((a, b) => b.latest.localeCompare(a.latest));

        const html = eventsByRecency.map(g => {
            const sorted = g.sessions
                .slice()
                .sort((a, b) => (b.modified || '').localeCompare(a.modified || ''));
            const items = sorted.map(s => {
                const fullName = String(s.session || '').replace(/^\d+\s+/, '');
                const shortName = sessionShortName(fullName);
                const size = formatBytes((s.size_mb || 0) * 1024 * 1024);
                return `
                    <li title="${F1Unleashed.ui.escapeHtml(fullName)}">
                        <span class="cache-li-name">${F1Unleashed.ui.escapeHtml(shortName)}</span>
                        <span class="cache-li-size">${F1Unleashed.ui.escapeHtml(size)}</span>
                        <button class="cache-li-del" title="Delete this session from disk"
                                onclick="F1Unleashed.home.deleteCachedSession('${F1Unleashed.ui.escapeHtml(s.name)}', this)">×</button>
                    </li>
                `;
            }).join('');
            const keys = sorted.map(s => s.name);
            const keysAttr = F1Unleashed.ui.escapeHtml(JSON.stringify(keys));
            return `
                <div class="cache-event">
                    <div class="cache-event-label">
                        <span>${F1Unleashed.ui.escapeHtml(g.loc)}</span>
                        <button class="cache-event-del" title="Delete ALL sessions of this event"
                                onclick='F1Unleashed.home.deleteCachedEvent("${F1Unleashed.ui.escapeHtml(g.loc)}", ${keysAttr}, this)'>×</button>
                    </div>
                    <ul>${items}</ul>
                </div>
            `;
        }).join('');
        listEl.innerHTML = html || '<div class="loading">No cached sessions.</div>';
    } catch (e) {
        listEl.innerHTML = '<div class="loading error">Failed to load cache info.</div>';
    }
};

function formatBytes(n) {
    if (!n) return '0 B';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(n < 10 ? 1 : 0)} ${u[i]}`;
}

function sessionShortName(name) {
    const n = (name || '').toLowerCase();
    if (n.includes('practice 1')) return 'FP1';
    if (n.includes('practice 2')) return 'FP2';
    if (n.includes('practice 3')) return 'FP3';
    if (n.includes('sprint qualifying') || n.includes('sprint shootout')) return 'SQ';
    if (n.includes('sprint')) return 'S';
    if (n.includes('qualifying')) return 'Q';
    if (n.includes('race')) return 'R';
    return name || '?';
}

F1Unleashed.home.deleteCachedSession = async function(sessionName, btn) {
    if (!confirm(`Delete ${sessionName} from disk?\n\n`
                 + `Audio and team radio cannot be re-downloaded later.`)) return;
    btn.disabled = true;
    try {
        const resp = await fetch(
            `${API_BASE}/livetiming/cached/${encodeURIComponent(sessionName)}`,
            { method: 'DELETE' }
        );
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        await loadCachedKeys();
        renderScheduleCards(currentYear, currentEvents);
        await F1Unleashed.home.refreshCache();
    } catch (e) {
        btn.disabled = false;
        F1Unleashed.log.error(e);
        alert(`Delete failed: ${e.message}`);
    }
};

F1Unleashed.home.deleteCachedEvent = async function(label, sessionKeys, btn) {
    if (!Array.isArray(sessionKeys) || !sessionKeys.length) return;
    if (!confirm(`Delete ALL ${sessionKeys.length} cached session(s) for ${label}?\n\n`
                 + `Audio and team radio cannot be re-downloaded later.`)) return;
    btn.disabled = true;
    try {
        for (const key of sessionKeys) {
            await fetch(`${API_BASE}/livetiming/cached/${encodeURIComponent(key)}`,
                        { method: 'DELETE' });
        }
        await loadCachedKeys();
        renderScheduleCards(currentYear, currentEvents);
        await F1Unleashed.home.refreshCache();
    } catch (e) {
        btn.disabled = false;
        F1Unleashed.log.error(e);
        alert(`Delete failed: ${e.message}`);
    }
};
