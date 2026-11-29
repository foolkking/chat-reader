// Snapshot the two actual controllers using only their checked-in, synthetic test harnesses.
const fs = require('node:fs'), path = require('node:path'), Module = require('node:module'), crypto = require('node:crypto'), assert = require('node:assert/strict');
const [oldRoot, newRoot, reader, output] = process.argv.slice(2), pw = require(path.join(reader, 'apps/web/node_modules/@playwright/test'));
(async () => {
    const browser = await pw.chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
    const reports = [];
    try {
        for (const [label, root] of [['before', oldRoot], ['after', newRoot]]) {
            const p = path.join(root, 'tests/reader-center-lifecycle.test.cjs'), source = fs.readFileSync(p, 'utf8').split('\ntest(')[0].replace('const {changes,locks,state}=shared;', `Object.defineProperty(w.navigator,'language',{value:'zh-CN'});const {changes,locks,state}=shared;`);
            const mod = new Module(p);
            mod.filename = p;
            mod.paths = Module._nodeModulePaths(path.dirname(p));
            mod._compile(source + '\nmodule.exports={fixture,old,key,until,sleep};', p);
            const h = mod.exports;
            const rows = ['实验记录', '阅读清单', '数据分析', '周会笔记', '新想法'].map((title, i) => ({ id: 'item' + i, title, group: 'unknown' }));
            const plan = { ...structuredClone(h.old), items: rows.slice(0, 2).map(r => ({ ...r, project: null, key: crypto.randomUUID(), cancelled: false })) };
            const f = await h.fixture({ plan, rows });
            try {
                const d = f.w.document, send = f.w.chrome.runtime.sendMessage;
                let submits = 0;
                f.w.chrome.runtime.sendMessage = async (m) => { const reply = await send(m); if (m.kind === 'panel-host' && m.op === 'check') {
                    const js = structuredClone(f.state.jobs), j = js.find(v => v.key === m.key);
                    if (j) {
                        submits++;
                        Object.assign(j, { active: false, packageReady: false, binding: null, iid: crypto.randomUUID(), phase: 'done', cid: crypto.randomUUID(), result: { action: 'created', completeness: 'complete' } });
                        await f.storage.set({ jobs: js });
                    }
                } return reply; };
                await f.choose([0, 1, 2, 3, 4]);
                await d.querySelector('#confirm-import').onclick();
                await h.sleep(180);
                const summary = { label, selectionVisible: !d.querySelector('#selection-step').hidden, taskVisible: !d.querySelector('#tasks-step').hidden, selected: d.querySelectorAll('#source-rows input:checked').length, skipped: f.state.batchPlan.items.filter(j => j.skipped).length, submitted: submits, receiptCount: f.state.jobs.filter(j => j.phase === 'done' && j.cid).length };
                console.log(summary);
                reports.push(summary);
                if (label === 'after' && process.env.READER_SYNTHETIC_KEY_OUTPUT) {
                    const keys = f.state.batchPlan.items.map((item, i) => { assert.equal(item.id, 'item' + i); return item.key; });
                    assert.equal(new Set(keys).size, 5);
                    fs.writeFileSync(process.env.READER_SYNTHETIC_KEY_OUTPUT, JSON.stringify(keys), { flag: 'wx' });
                }
                const snapshot = d.cloneNode(true);
                for (const n of snapshot.querySelectorAll('script,link'))
                    n.remove();
                const originals = [...d.querySelectorAll('input[type=checkbox]')];
                snapshot.querySelectorAll('input[type=checkbox]').forEach((i, n) => i.toggleAttribute('checked', originals[n].checked));
                const style = snapshot.createElement('style');
                style.textContent = ['panel.css', 'center.css'].map(n => fs.readFileSync(path.join(root, 'reader', n), 'utf8')).join('\n');
                snapshot.head.append(style);
                const page = await browser.newPage({ viewport: { width: 850, height: 620 }, locale: 'zh-CN' });
                await page.route('**/*', r => r.abort());
                await page.setContent('<!doctype html>' + snapshot.documentElement.outerHTML);
                await page.screenshot({ path: path.join(output, `picker-${label}.png`) });
                await page.close();
            }
            finally {
                f.close();
            }
        }
        fs.writeFileSync(path.join(output, 'picker-replay.json'), JSON.stringify(reports, null, 2) + '\n');
        assert.deepEqual(reports.map(r => [r.skipped, r.submitted, r.selectionVisible]), [[2, 3, false], [0, 5, true]]);
    }
    finally {
        await browser.close();
    }
})().catch(e => { console.error(e); process.exitCode = 1; });
