const LIMIT = 3;
let counter = 0;
function used(a) {
    counter += 1;
    if (a > LIMIT) {
        return 'big';
    }
    return 'small';
}
function unused() {
    return 'never';
}
function readTimer() {
    return typeof setInterval + ':' + setInterval(() => {}, 1000);
}
function readInjected() {
    return injected;
}
