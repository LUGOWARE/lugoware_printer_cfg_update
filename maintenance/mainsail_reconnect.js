/* Retry the native Mainsail reconnect control without relying on Vue internals. */
(() => {
    if (window.lugowareReconnectInstalled) return;
    window.lugowareReconnectInstalled = true;
    let nextAttempt = 0;
    window.setInterval(() => {
        if (!navigator.onLine || Date.now() < nextAttempt) return;
        // Scope to the connection-failed dialog, never printer selection or print controls.
        const dialog = document.querySelector('.v-dialog--active .the-connection-dialog');
        if (!dialog || !dialog.getClientRects().length) return;
        // Mainsail displays protocol/authentication errors separately from an ordinary outage.
        if (dialog.querySelector('.red--text') || dialog.querySelector('a[href*="connection-"]')) return;
        const button = dialog.querySelector('button.primary--text');
        if (!button || button.disabled || !button.getClientRects().length) return;
        nextAttempt = Date.now() + 5000;
        button.click();
    }, 1000);
})();

// Optional Vue 2 integration. The server also sends a closable replay to older clients.
(() => {
    if (!document.addEventListener || window.lugowareDismissInstalled) return;
    window.lugowareDismissInstalled = true;
    const key = 'lugoware.dismissedRun.v1';
    const prefix = 'server/updateManager/';
    function attach(attempt) {
        const store = document.querySelector('#app')?.__vue__?.$store;
        if (typeof store?.subscribe !== 'function') {
            if (attempt < 120) window.setTimeout(() => attach(attempt + 1), 250);
            return;
        }
        let active;
        function remember() {
            try { window.sessionStorage.setItem(key, active.lugoware_run); }
            catch (_) { /* Storage disabled. Leave the ordinary dialog usable. */ }
        }
        store.subscribe(({type, payload}) => {
            if (type === prefix + 'resetUpdateResponse') {
                if (active) remember();
                active = null;
                return;
            }
            if (type !== prefix + 'addUpdateResponse') return;
            active = null;
            if (!payload?.complete || typeof payload.lugoware_run !== 'string' || !payload.lugoware_run) return;
            if (payload.lugoware_replay === true) {
                let dismissed;
                try { dismissed = window.sessionStorage.getItem(key); } catch (_) {}
                if (dismissed === payload.lugoware_run) {
                    store.commit(prefix + 'resetUpdateResponse');
                    return;
                }
            }
            active = payload;
        });
        // Full updates reload instead of committing reset. Observe the dialog
        // button before navigation, without cancelling Mainsail's own handler.
        document.addEventListener('click', event => {
            if (active?.application !== 'full') return;
            const button = event.target?.closest?.('button');
            if (!button || button.disabled) return;
            for (let vm = button.__vue__; vm; vm = vm.$parent) {
                if (vm.$store === store && vm.application === 'full' && vm.complete === true &&
                    typeof vm.close === 'function') {
                    remember();
                    return;
                }
            }
        }, true);
    }
    attach(0);
})();
