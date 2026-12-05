const MAP_STATUS_TEXT = {
    generating: 'Track map is being generated, this may take some time',
    none: 'no map available',
    calibrating: 'calibrating track map...',
    refresh: 'Track map is ready but calibration has not run. Refresh the page.',
};
const MAP_STATUS_HOSTS = ['#trackMap', '.dm-map', '#telemetryChartWrapper', '#dashboardContainer'];
const MAP_BUILD_STATES = ['building', 'failed', 'idle'];

function initialMapStatus() {
    return { build: null, previous: null, mapLoaded: false, mapMissing: false, calibrated: false, ended: false, storedCalibration: false };
}

function reduceMapStatus(status, event, data) {
    if (event === 'trackMapBuild') {
        const build = data && data.state;
        if (!MAP_BUILD_STATES.includes(build) || build === status.build) return status;
        return {
            ...status, build, previous: status.build,
            mapMissing: build === 'building' ? false : status.mapMissing,
        };
    }
    if (event === 'mapLoaded') {
        return status.mapLoaded ? status : { ...status, mapLoaded: true };
    }
    if (event === 'mapMissing') {
        if (status.mapLoaded || status.mapMissing || status.build === 'building') return status;
        return { ...status, mapMissing: true };
    }
    if (event === 'storedCalibration') {
        const valid = data !== null && typeof data === 'object' && !Array.isArray(data);
        return valid && !status.storedCalibration ? { ...status, storedCalibration: true } : status;
    }
    if (event === 'trackCalibration' || event === 'liveRow') {
        return status.calibrated ? status : { ...status, calibrated: true, ended: false };
    }
    if (event === 'playbackStatus') {
        if (!(data && data.finished) || status.calibrated || status.ended) return status;
        return { ...status, ended: true };
    }
    if (event === 'state:reset') {
        return status.calibrated ? { ...status, calibrated: false } : status;
    }
    return status;
}

function mapStatusView(status) {
    if (status.calibrated) return 'ready';
    if (status.mapLoaded) {
        if (status.storedCalibration) return 'ready';
        return status.ended ? 'refresh' : 'calibrating';
    }
    if (status.mapMissing) return 'none';
    const build = status.build === 'idle' ? status.previous : status.build;
    if (build === 'building') return 'generating';
    if (build === 'failed') return 'none';
    return 'unknown';
}

function renderMapStatusInto(doc, host, view) {
    const text = MAP_STATUS_TEXT[view];
    let el = Array.from(host.children).find((c) => c.classList.contains('map-status')) || null;
    if (!text) {
        if (el) el.hidden = true;
        return;
    }
    if (!el) {
        el = doc.createElement('div');
        el.className = 'calibrating map-status';
        el.setAttribute('role', 'status');
        host.appendChild(el);
    }
    el.dataset.state = view;
    el.textContent = text;
    el.hidden = false;
}

function renderMapStatus(doc, view) {
    for (const selector of MAP_STATUS_HOSTS) {
        for (const host of doc.querySelectorAll(selector)) renderMapStatusInto(doc, host, view);
    }
}

function createMapStatus(doc) {
    let status = initialMapStatus();
    const refresh = () => renderMapStatus(doc, mapStatusView(status));
    function report(event, data) {
        const next = reduceMapStatus(status, event, data);
        if (next === status) return;
        status = next;
        refresh();
    }
    return { report, refresh, view: () => mapStatusView(status) };
}

(function initMapStatus() {
    if (typeof document === 'undefined' || !F1Unleashed.messageBus) return;
    const messageBus = F1Unleashed.messageBus;
    const controller = createMapStatus(document);
    messageBus.on('trackMapBuild', (data) => controller.report('trackMapBuild', data));
    messageBus.on('trackCalibration', () => controller.report('trackCalibration'));
    messageBus.on('livePosition:', (topic, data) => {
        if (data && typeof data.dp === 'number' && Number.isFinite(data.dp)) controller.report('liveRow');
    });
    messageBus.on('state:reset', () => controller.report('state:reset'));
    messageBus.on('playback:status', (data) => controller.report('playbackStatus', data));
    F1Unleashed.tiles.mapStatus = controller;
})();
