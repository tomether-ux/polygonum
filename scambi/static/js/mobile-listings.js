(function () {
    'use strict';

    document.addEventListener('change', function (event) {
        const field = event.target;
        if (field.matches('[data-pg-mobile-submit]') && field.form) {
            field.form.requestSubmit();
        }
    });

    document.querySelectorAll('[data-pg-profile-tabs]').forEach(function (section) {
        const buttons = Array.from(section.querySelectorAll('[data-pg-profile-tab]'));
        const panels = Array.from(section.querySelectorAll('[data-pg-profile-panel]'));
        buttons.forEach(function (button) {
            button.addEventListener('click', function () {
                const active = button.dataset.pgProfileTab;
                buttons.forEach(other => other.setAttribute('aria-pressed', String(other === button)));
                panels.forEach(panel => { panel.hidden = panel.dataset.pgProfilePanel !== active; });
            });
        });
    });
})();
