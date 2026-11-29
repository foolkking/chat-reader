// Two exact local builds, one canonical, synthetic 102-turn Reader fixture.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {join} from 'node:path';
const req = createRequire(new URL('../../apps/web/package.json', import.meta.url)), { chromium } = req('@playwright/test');
const [before, after, out, screenshotDir] = process.argv.slice(2);
for (const b of [before, after])
    assert.equal(new URL(b).hostname, '127.0.0.1');
const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
const owner = await browser.newContext(), api = owner.request;
let cid;
const fixture = Array.from({ length: 102 }, (_, i) => [{ role: 'Prompt', say: `Synthetic reading turn ${i + 1}` }, { role: 'Response', say: `## ${i + 1}. Reading scale\n\nA synthetic paragraph with **emphasis** and \\==literal\\==.\n\n` + Array.from({ length: 4 }, (_, j) => `Paragraph ${j + 1}: a measured unit equals $x^2$.`).join('\n\n') }]).flat();
try {
    const login = await api.post(after + '/api/auth/login', { data: { email: 'reader-qa@example.test', password: process.env.READER_QA_PASSWORD }, headers: { Origin: after } });
    assert.ok(login.ok());
    const preview = await api.post(after + '/api/imports/preview', { headers: { Origin: after }, multipart: { files: { name: 'synthetic-reading.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ metadata: { title: 'Reading scale fixture', powered_by: 'ChatGPT Exporter' }, messages: fixture })) } } });
    assert.ok(preview.ok(), `preview ${preview.status()}`);
    const iid = (await preview.json()).import_id;
    assert.ok((await api.post(`${after}/api/imports/${iid}/commit`, { headers: { Origin: after } })).ok());
    const end = Date.now() + 120000;
    while (!cid && Date.now() < end) {
        const s = await (await api.get(`${after}/api/imports/${iid}/status`)).json();
        assert.notEqual(s.status, 'failed');
        if (s.status === 'committed')
            cid = s.conversation_ids[0];
        else
            await new Promise(r => setTimeout(r, 450));
    }
    assert.ok(cid);
    const evidence = [];
    for (const [label, base] of [['before', before], ['after', after]]) {
        const context = await browser.newContext({ viewport: { width: 1200, height: 860 } });
        await context.addCookies(await owner.cookies());
        await context.addInitScript(() => { window.__chatReaderPerfProbe = { markdownParseTotal: 0 }; window.readLong = []; new PerformanceObserver(l => window.readLong.push(...l.getEntries().map(e => e.duration))).observe({ type: 'longtask' }); });
        const p = await context.newPage();
        await p.goto(`${base}/conversations/${cid}`);
        const root = p.locator('[data-reader-scroll-root="true"]');
        await root.waitFor();
        await p.locator('article[data-message-id]').first().waitFor();
        const snap = () => p.evaluate(() => { const r = document.querySelector('[data-reader-scroll-root="true"]'), rr = r.getBoundingClientRect(), row = [...document.querySelectorAll('article[data-message-id]')].find(n => n.getBoundingClientRect().bottom > rr.top + 60 && n.getBoundingClientRect().top < rr.bottom); return { mounted: document.querySelectorAll('article[data-message-id]').length, parses: window.__chatReaderPerfProbe.markdownParseTotal, longTasks: window.readLong.length, maxLongTaskMs: Math.max(0, ...window.readLong), scroll: r.scrollTop, anchor: row?.dataset.messageId }; });
        await p.waitForTimeout(900);
        const first = await snap();
        await p.waitForTimeout(600);
        const idle = await snap();
        assert.equal(idle.parses, first.parses, 'no idle parses outside the reading window');
        await root.hover();
        await p.mouse.wheel(0, 1130);
        await p.waitForTimeout(1600);
        const moved = await snap();
        await p.reload();
        await root.waitFor();
        await p.locator('article[data-message-id]').first().waitFor();
        await p.waitForTimeout(1600);
        const restored = await snap();
        for (const x of [first, idle, moved, restored])
            assert.ok(x.mounted > 0 && x.mounted < 204);
        const stripped = x => { const { anchor, ...safe } = x; return safe; };
        evidence.push({ label, turns: 102, initial: stripped(first), idle: stripped(idle), scrolled: stripped(moved), restored: stripped(restored), sameRestoredMessage: !!moved.anchor && moved.anchor === restored.anchor });
        fs.writeFileSync(out, JSON.stringify(evidence, null, 2));
        assert.ok(moved.anchor && moved.anchor === restored.anchor, 'restore the same real message');
        assert.ok(Math.abs(moved.scroll - restored.scroll) <= 2, 'reading line restored within 2 CSS pixels');
        if (label === 'after') for (const phase of ['initial','idle','scrolled']) {
            assert.ok(evidence[1][phase].mounted <= evidence[0][phase].mounted, `${phase}: do not expand mount window`);
            assert.ok(evidence[1][phase].parses <= evidence[0][phase].parses, `${phase}: no extra Markdown passes`);
        }
        // Take theme/width samples only AFTER the timed observation.
        if (screenshotDir) for (const [width, size] of [[1280, 'desktop'], [390, 'narrow']]) {
            await p.setViewportSize({width, height: 860});
            for (const theme of ['light', 'dark']) {
                await p.evaluate(t => document.documentElement.dataset.theme = t, theme);
                await p.screenshot({path: join(screenshotDir, `long-${label}-${size}-${theme}.png`), animations:'disabled'});
            }
        }
        await context.close();
    }
}
finally {
    if (cid)
        await api.delete(`${after}/api/conversations/${cid}`, { headers: { Origin: after } });
    await browser.close();
}
