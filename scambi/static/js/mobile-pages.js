(function () {
    'use strict';

    const mobile = window.matchMedia('(max-width: 767.98px)');
    const all = (root, selector) => Array.from(root.querySelectorAll(selector));
    const csrf = form => form.querySelector('[name="csrfmiddlewaretoken"]')?.value || '';

    all(document, '[data-pg-chain-name]').forEach(editor => {
        const toggle = editor.querySelector('[data-pg-name-toggle]');
        const form = editor.querySelector('[data-pg-name-form]');
        function setOpen(open) {
            form.hidden = !open;
            toggle.setAttribute('aria-expanded', String(open));
            if (open) form.querySelector('input[name="nome"]').focus();
        }
        toggle.addEventListener('click', () => setOpen(form.hidden));
        editor.querySelector('[data-pg-name-cancel]').addEventListener('click', () => { form.reset(); setOpen(false); toggle.focus(); });
    });

    async function post(url, token, body) {
        const response = await fetch(url, {
            method: 'POST',
            mode: 'same-origin',
            headers: {
                'X-CSRFToken': token,
                'X-Requested-With': 'XMLHttpRequest',
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(body || {})
        });
        const data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error || 'Operazione non riuscita. Riprova.');
        return data;
    }

    document.addEventListener('change', event => {
        const field = event.target;
        if (field.matches('[data-pg-search-sort]') && field.form && mobile.matches) field.form.requestSubmit();
    });

    all(document, '[data-pg-mobile-tabs]').forEach(section => {
        const buttons = all(section, '[data-pg-tab]');
        const panels = all(section, '[data-pg-panel]');
        buttons.forEach(button => button.addEventListener('click', () => {
            for (const other of buttons) other.setAttribute('aria-pressed', String(other === button));
            for (const panel of panels) panel.hidden = panel.dataset.pgPanel !== button.dataset.pgTab;
        }));
    });

    // Shared controls for the chain lists using native details or Bootstrap
    // collapse panels. A filtered/removed card is not part of this action.
    all(document, '[data-pg-compact-scope]').forEach(scope => {
        const button = scope.querySelector('[data-pg-compact]');
        if (!button) return;
        const items = () => all(scope, '[data-pg-compact-item]').filter(item => !item.closest('[hidden]'));
        const open = item => item.matches('details') ? item.open : item.classList.contains('show');
        function update() {
            const available = items();
            const closed = available.every(item => !open(item));
            const label = closed ? 'Espandi tutte' : 'Compatta tutte';
            if (button.hidden !== !available.length) button.hidden = !available.length;
            if (button.textContent !== label) button.textContent = label;
            button.setAttribute('aria-pressed', String(closed));
        }
        button.addEventListener('click', () => {
            const available = items();
            const expand = available.every(item => !open(item));
            for (const item of available) {
                if (item.matches('details')) item.open = expand;
                else {
                    const collapse = bootstrap.Collapse.getOrCreateInstance(item, {toggle: false});
                    if (expand) collapse.show(); else collapse.hide();
                }
            }
            update();
        });
        scope.addEventListener('toggle', update, true);
        scope.addEventListener('shown.bs.collapse', update);
        scope.addEventListener('hidden.bs.collapse', update);
        new MutationObserver(update).observe(scope, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
        update();
    });

    const myChains = document.querySelector('[data-pg-my-chains]');
    if (myChains) {
        const filter = myChains.querySelector('[data-pg-chain-status]');
        filter?.addEventListener('change', () => {
            let count = 0;
            for (const row of all(myChains, '[data-pg-my-status]')) {
                row.hidden = Boolean(filter.value && row.dataset.pgMyStatus !== filter.value);
                if (!row.hidden) count++;
            }
            myChains.querySelector('[data-pg-my-count]').textContent = count + (count === 1 ? ' catena' : ' catene');
            myChains.querySelector('[data-pg-my-empty]').hidden = count !== 0;
        });
    }

    const notifications = document.querySelector('[data-pg-mobile-notifications]');
    if (notifications) {
        const error = notifications.querySelector('[data-pg-notification-error]');
        notifications.addEventListener('submit', async event => {
            const form = event.target;
            if (!form.matches('[data-pg-mark-notification]') || !mobile.matches) return;
            event.preventDefault();
            const button = form.querySelector('button');
            button.disabled = true;
            error.hidden = true;
            try {
                await post(form.action, csrf(form));
                const unread = form.dataset.pgMarkNotification === 'all'
                    ? all(notifications, '.pg-m-unread') : [form.closest('[data-pg-notification-row]')];
                for (const row of unread) {
                    row.classList.remove('pg-m-unread');
                    row.querySelector('[data-pg-mark-notification="one"]')?.remove();
                }
                const remaining = all(notifications, '.pg-m-unread').length;
                notifications.querySelector('[data-pg-notification-count]').textContent = remaining ? remaining + ' da leggere' : 'Tutte lette';
                if (!remaining) notifications.querySelector('[data-pg-mark-notification="all"]')?.remove();
            } catch (_) {
                error.textContent = 'Non siamo riusciti ad aggiornare le notifiche. Riprova.';
                error.hidden = false;
            } finally {
                button.disabled = false;
            }
        });
    }

    const hidden = document.querySelector('[data-pg-hidden-chains]');
    if (hidden) {
        const countLabel = hidden.querySelector('[data-pg-hidden-count]');
        const alert = hidden.querySelector('[data-pg-hidden-feedback]');
        const undo = hidden.querySelector('[data-pg-hidden-undo]');
        const text = alert.querySelector('p');
        let last = null;
        let count = Number(countLabel.dataset.total);
        function update() {
            countLabel.textContent = count + (count === 1 ? ' catena nascosta' : ' catene nascoste');
            countLabel.hidden = false;
            hidden.querySelector('[data-pg-hidden-empty]').hidden = count !== 0;
            const pagination = hidden.querySelector('[data-pg-hidden-pagination]');
            if (pagination) pagination.hidden = count === 0;
            undo.hidden = !last;
        }
        hidden.addEventListener('submit', async event => {
            const form = event.target;
            if (!form.matches('[data-pg-restore]')) return;
            event.preventDefault();
            const button = form.querySelector('button');
            const card = form.closest('[data-pg-hidden-entry]');
            button.disabled = true;
            try {
                await post(form.action, csrf(form));
                card.hidden = true;
                last = form.dataset.hideUrl ? {card, form} : null;
                count--;
                update();
                text.textContent = 'Catena ripristinata.';
                if (last) undo.focus({preventScroll: true});
            } catch (_) {
                text.textContent = 'Non siamo riusciti a ripristinare la catena. Riprova.';
            } finally {
                alert.hidden = false;
                button.disabled = false;
            }
        });
        undo.addEventListener('click', async () => {
            const snapshot = last;
            if (!snapshot) return;
            undo.disabled = true;
            try {
                await post(snapshot.form.dataset.hideUrl, csrf(snapshot.form));
                snapshot.card.hidden = false;
                if (last === snapshot) last = null;
                count++;
                update();
                text.textContent = 'Catena nascosta di nuovo.';
                snapshot.form.querySelector('button').focus({preventScroll: true});
            } catch (_) {
                text.textContent = 'Non siamo riusciti ad annullare il ripristino.';
            } finally {
                undo.disabled = false;
            }
        });
    }

    const favorites = document.querySelector('[data-pg-favorites-feedback]');
    if (favorites) {
        const root = favorites.closest('[data-pg-mobile-tabs]');
        const notice = favorites.querySelector('p');
        const undo = favorites.querySelector('[data-pg-favorite-undo]');
        let last = null;
        function update() {
            const chainCount = root.querySelectorAll('[data-saved-chain]:not([hidden])').length;
            const adCount = root.querySelectorAll('[data-pg-fav-ad]:not([hidden])').length;
            root.querySelector('[data-pg-count-saved]').textContent = chainCount;
            root.querySelector('[data-pg-tab="ads"] span').textContent = adCount;
            root.querySelector('[data-pg-saved-empty]').hidden = chainCount > 0;
            root.querySelector('[data-pg-ads-empty]').hidden = adCount > 0;
            undo.hidden = !last;
        }
        async function toggle(form, remove) {
            const chain = form.hasAttribute('data-chain-hash');
            const details = chain ? {
                catena_hash: remove ? form.dataset.chainHash : undefined,
                catena_data: {id_ciclo: Number(form.dataset.cycleId)}
            } : {};
            const result = await post(form.action, csrf(form), details);
            return result.action;
        }
        root.addEventListener('submit', async event => {
            const form = event.target;
            if (!form.matches('[data-pg-remove-fav]') || !mobile.matches) return;
            event.preventDefault();
            const button = form.querySelector('button');
            const card = form.closest('[data-pg-fav-ad],[data-saved-chain]');
            button.disabled = true;
            try {
                if (await toggle(form, true) !== 'removed') throw new Error();
                card.hidden = true;
                last = {form, card, button};
                update();
                notice.textContent = 'Rimosso dai preferiti.';
                favorites.hidden = false;
                undo.focus({preventScroll: true});
            } catch (_) {
                notice.textContent = 'Non siamo riusciti a rimuovere il preferito. Riprova.';
            } finally {
                favorites.hidden = false;
                button.disabled = false;
            }
        });
        undo.addEventListener('click', async () => {
            const snapshot = last;
            if (!snapshot) return;
            undo.disabled = true;
            try {
                if (await toggle(snapshot.form, false) !== 'added') throw new Error();
                snapshot.card.hidden = false;
                if (last === snapshot) last = null;
                update();
                notice.textContent = 'Di nuovo nei preferiti.';
                snapshot.button.focus({preventScroll: true});
            } catch (_) {
                notice.textContent = 'Non siamo riusciti a ripristinare il preferito. Riprova.';
            } finally {
                undo.disabled = false;
            }
        });
    }

    const community = document.querySelector('[data-pg-community-tabs]');
    if (community) {
        const sections = all(document, '[data-pg-community-category]');
        const main = community.closest('main');
        const cards = all(main, '.modern-chain-card[data-ciclo-id]');
        const compact = main.querySelector('[data-pg-community-compact]');
        const toolbar = main.querySelector('[data-pg-community-compact-toolbar]');
        function updateCompact() {
            if (!compact || !cards.length) return;
            const closed = cards.every(card => card.classList.contains('collapsed'));
            compact.setAttribute('aria-pressed', String(closed));
            compact.textContent = closed ? 'Espandi tutte' : 'Compatta tutte';
        }
        function setDetails(card, open) {
            card.classList.toggle('collapsed', !open);
            card.classList.toggle('pg-mobile-details-open', open);
            for (const button of card.querySelectorAll('[data-chain-detail-toggle]')) {
                button.setAttribute('aria-expanded', String(open));
                if (button.classList.contains('pg-phone-chain-detail')) button.textContent = open ? 'Chiudi' : 'Dettagli';
            }
        }
        window.setCommunityCardDetails = (card, open) => {
            setDetails(card, open);
            updateCompact();
        };
        cards.forEach(card => setDetails(card, !mobile.matches));
        if (compact && toolbar && cards.length) {
            toolbar.hidden = false;
            updateCompact();
            compact.addEventListener('click', () => {
                const open = compact.getAttribute('aria-pressed') === 'true';
                cards.forEach(card => setDetails(card, open));
                updateCompact();
            });
            mobile.addEventListener('change', () => {
                cards.forEach(card => setDetails(card, !mobile.matches));
                updateCompact();
            });
        }
        if (sections.length) {
            const buttons = ['Tutte', ...sections.map(section => section.dataset.pgCommunityCategory)].map((name, index) => {
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = name;
                button.setAttribute('aria-pressed', String(index === 0));
                button.addEventListener('click', () => {
                    for (const other of community.children) other.setAttribute('aria-pressed', String(button === other));
                    sections.forEach((section, i) => { section.hidden = Boolean(mobile.matches && index && index !== i + 1); });
                });
                community.append(button);
                return button;
            });
            community.hidden = false;
            mobile.addEventListener('change', () => buttons[0].click());
        }
        main.addEventListener('click', event => {
            const toggle = event.target.closest('[data-chain-detail-toggle]');
            if (!toggle) return;
            const card = toggle.closest('[data-ciclo-id]');
            if (!card) return;
            window.setCommunityCardDetails(card, card.classList.contains('collapsed'));
        });
    }

    all(document, '[data-pg-activate-id]').forEach(button => button.addEventListener('click', () => {
        if (typeof window.attivaCatena === 'function') window.attivaCatena(button.dataset.pgActivateId, button.dataset.pgActivateName);
    }));

    const register = document.querySelector('.pg-mpage-register');
    if (register && mobile.matches) for (const field of all(register, 'input[type="password"]')) {
        const wrap = document.createElement('div');
        wrap.className = 'position-relative pg-mobile-password-wrap';
        field.before(wrap);
        wrap.append(field);
        const button = document.createElement('button');
        const icon = document.createElement('i');
        button.type = 'button';
        button.className = 'pg-mobile-password-toggle d-md-none';
        button.setAttribute('aria-controls', field.id);
        button.setAttribute('aria-label', 'Mostra password');
        icon.className = 'fas fa-eye-slash';
        icon.setAttribute('aria-hidden', 'true');
        button.append(icon);
        wrap.append(button);
        button.addEventListener('click', () => {
            const reveal = field.type === 'password';
            field.type = reveal ? 'text' : 'password';
            icon.className = reveal ? 'fas fa-eye' : 'fas fa-eye-slash';
            button.setAttribute('aria-label', reveal ? 'Nascondi password' : 'Mostra password');
        });
    }
    all(document, '.pg-mpage-auth button[onclick^="togglePassword"]').forEach(button => {
        const field = button.parentElement.querySelector('input');
        if (!field) return;
        button.setAttribute('aria-label', 'Mostra password');
        button.addEventListener('click', () => {
            button.setAttribute('aria-label', field.type === 'password' ? 'Mostra password' : 'Nascondi password');
        });
    });
})();
