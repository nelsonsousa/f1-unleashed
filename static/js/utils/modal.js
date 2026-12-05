(function() {
    F1Unleashed.ui.ensureModal = function({ id, className, html, closeSelectors, close }) {
        if (document.getElementById(id)) return null;
        const m = document.createElement('div');
        m.id = id;
        m.className = `${className} hidden`;
        m.innerHTML = html;
        document.body.appendChild(m);
        closeSelectors.forEach((selector) => m.querySelector(selector).addEventListener('click', close));
        m.addEventListener('click', (e) => { if (e.target === m) close(); });
        return m;
    };
})();
