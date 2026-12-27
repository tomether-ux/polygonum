const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

test('favorite toast renders punctuation in an announcement title as text', () => {
    const template = fs.readFileSync(path.join(
        __dirname, '../scambi/templates/scambi/dettaglio_annuncio.html',
    ), 'utf8');
    const source = template.match(/^function showToast\(message, type\) \{[\s\S]*?^\}/m)[0];
    const message = 'Annuncio "Pedale <Limited> & accessori" aggiunto ai preferiti';
    const body = {};
    const toast = {};
    let displayed = false;
    const container = {
        querySelector(selector) {
            return { '.toast-body': body, '.toast': toast }[selector];
        },
    };
    const bootstrap = {
        Toast: class {
            constructor(element) { assert.equal(element, toast); }
            show() { displayed = true; }
        },
    };
    vm.runInNewContext(source + '\nshowToast(message, "success");', {
        message, bootstrap, document: { getElementById: () => container },
    });
    assert.ok(displayed);
    assert.equal(body.textContent, message);
    assert.ok(!container.innerHTML.includes(message));
});
