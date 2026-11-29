/** Compare released/candidate local builds. Only synthetic fixtures on loopback. */
import { createRequire } from 'node:module';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import assert from 'node:assert/strict';
const require = createRequire(new URL('../../apps/web/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const [before, after, output, only] = process.argv.slice(2);
for (const base of [before, after])
    assert.equal(new URL(base).hostname, '127.0.0.1');
const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH, headless: true });
const markdown = `## 1. **实验设计**\n\n2026-11-29 12:30 故障记录\n\nCompare ==加粗 **重点**== and \\==literal\\==.\n\n==🔴红== ==🟠橙== ==🟡黄== ==🟢绿== ==🔵蓝== ==🟣紫==\n\n> [!info|审阅]+ 核对步骤\n> Preserve units, then compare $x^2$.\n\n> [!info]nospace\n\n##### 7) 观察记录\n\nIt costs $ 5 or $5 and more.\n\nA note^[one *inline* note].\n\n###### 六、结果\n\n1. A real list\n2. Next item`;
const owner = await browser.newContext();
const results = [];
let id, share;
async function api(base, route, data, method = 'POST') {
    const response = await owner.request.fetch(base + '/api/' + route, { method, headers: { Origin: base }, data });
    if (!response.ok())
        throw Error(`Synthetic ${method} ${route.split('/')[0]}: HTTP ${response.status()}`);
    return response.status() === 204 ? null : response.json();
}
try {
    await api(after, 'auth/login', { email: 'reader-qa@example.test', password: process.env.READER_QA_PASSWORD });
    await api(after, 'preferences', { locale_mode: 'en-US', theme_mode: 'light' }, 'PATCH');
    id = (await api(after, 'conversations', { title: 'Markdown reading sample', messages: [{ role: 'user', content_markdown: 'Compare the source and the reading view.' }, { role: 'assistant', content_markdown: markdown }] })).conversation.id;
    share = await api(after, `conversations/${id}/shares`, { scope: 'conversation', include_toc: true, include_metadata: true });
    for (const [label, base] of [['before', before], ['after', after]]) {
        if (only && label !== only)
            continue;
        const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: 'en-US' });
        await ctx.addCookies(await owner.cookies());
        await ctx.addInitScript(() => { window.__chatReaderPerfProbe = { markdownParseTotal: 0 }; window.sampleLongTasks = []; if (PerformanceObserver.supportedEntryTypes.includes('longtask'))
            new PerformanceObserver(l => window.sampleLongTasks.push(...l.getEntries().map(e => e.duration))).observe({ type: 'longtask' }); });
        const page = await ctx.newPage();
        page.setDefaultTimeout(18000);
        for (const mode of ['reader', 'share', 'offline']) {
            await page.goto(base + (mode === 'reader' ? `/conversations/${id}` : mode === 'share' ? `/share/${share.token}` : `/library?conversationId=${id}`));
            if (mode === 'offline') {
                const download = page.getByRole('button', { name: /Download offline copy|下载离线副本/ });
                await download.click();
            }
            const article = page.locator('article[data-message-id]').last();
            await article.getByText(/实验设计/).first().waitFor();
            // Serve the actual retained package, not the HTTP copy of its source.
            if (mode === 'offline' && label === 'after') {
                await page.evaluate(() => navigator.serviceWorker.ready);
                await ctx.setOffline(true);
                await page.reload();
                await article.getByText(/实验设计/).first().waitFor();
            }
            const stats = await article.evaluate(el => ({ title: el.querySelector('h2.reader-heading')?.textContent ?? el.querySelector('h2')?.textContent, mark: el.querySelector('mark strong')?.textContent, colors: el.querySelectorAll('mark[data-reader-highlight]').length, notes: el.querySelectorAll('[data-footnote-ref]').length, links: [...el.querySelectorAll('[data-footnote-ref],[data-footnote-backref]')].map(a => !!document.getElementById(a.hash.slice(1))), money: el.textContent.includes('It costs $ 5 or $5 and more.'), date: el.textContent.includes('2026-11-29 12:30'), mount: document.querySelectorAll('article[data-message-id]').length, parses: window.__chatReaderPerfProbe.markdownParseTotal, longTasks: window.sampleLongTasks.length }));
            if (label === 'after') {
                assert.match(stats.title, /1\. 实验设计/);
                assert.equal(stats.mark, '重点');
                assert.equal(stats.colors, 6);
                assert.equal(stats.notes, 1);
                assert.ok(stats.links.length === 2 && stats.links.every(Boolean));
                assert.ok(stats.money && stats.date);
                const ref = article.locator('[data-footnote-ref]');
                await ref.focus();
                await ref.press('Enter');
                await page.waitForFunction(() => location.hash === document.querySelector('article [data-footnote-ref]')?.hash);
                const back = article.locator('[data-footnote-backref]');
                await back.focus();
                await back.press('Enter');
                await page.waitForFunction(() => location.hash === document.querySelector('article [data-footnote-backref]')?.hash);
            }
            results.push({ label, mode, ...stats, ...(label === 'after' ? {keyboardRoundTrip:true, networkDisabled:mode === 'offline'} : {}) });
            writeFileSync(join(output, `browser-reading-${only || 'both'}.json`), JSON.stringify(results, null, 2));
            if (mode === 'reader') {
                for (const [size, width, theme] of [['desktop', 1280, 'light'], ['narrow', 390, 'dark']]) {
                    await page.setViewportSize({ width, height: 900 });
                    await page.evaluate(theme => document.documentElement.dataset.theme = theme, theme);
                    await article.locator('h2').first().scrollIntoViewIfNeeded();
                    await page.screenshot({ path: join(output, `${label}-${size}.png`), animations: 'disabled' });
                }
                await page.setViewportSize({ width: 1280, height: 900 });
            }
        }
        if (label === 'after') {
            // A separate source document so these extra headings do not change the
            // inputs or parse counts of the shared before/after screenshot fixture.
            const inputs = ['01. **实验设计**', '7) 测试项目', '二、实验设计', '2026-11-29 12:30 故障记录',
                'v1.2.3 版本号', '[2. 链接](https://example.test) 与 $x^2$', '重复标题', '重复标题'];
            const data = inputs.map(x => `## ${x}\n\n正文。`).join('\n\n') + '\n\n3. Ordered item\n4. Second item';
            const paragraph = Array.from({length:100},(_,i)=>`阅读位置 ${i} · 🟢 Verify source offset. `).join('').trim();
            const cid = (await api(after, 'conversations', {title:'Synthetic heading matrix', messages:[{role:'user',content_markdown:'Check heading semantics.'},{role:'assistant',content_markdown:data}]})).conversation.id;
            let bookmarkConversation;
            try {
                await ctx.setOffline(false);
                await page.setViewportSize({width:1280,height:870});
                await page.goto(`${base}/conversations/${cid}`);
                const article = page.locator('article[data-message-id]').last(), headings=article.locator('h2.reader-heading');
                await headings.nth(7).waitFor();
                const texts = (await headings.allTextContents()).map(s=>s.trim());
                assert.deepEqual(texts.slice(0,5), ['01. 实验设计','7) 测试项目','二、实验设计','2026-11-29 12:30 故障记录','v1.2.3 版本号']);
                assert.deepEqual(texts.slice(6), ['重复标题','重复标题']);
                assert.equal(await headings.nth(5).locator('a,math').count(),2);
                assert.equal(await article.locator('ol li').count(),2);
                await page.evaluate(()=>{Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async value=>{window.syntheticCopy=value;}}});});
                await article.hover();
                await article.getByTestId('message-markdown-copy').filter({visible:true}).click();
                await page.waitForFunction(()=>typeof window.syntheticCopy==='string');
                assert.equal((await page.evaluate(()=>window.syntheticCopy)).trim(), data.trim());
                // An independent long paragraph: enumerating offscreen heading DOM
                // in this same document would be an invalid windowing assumption.
                bookmarkConversation=(await api(after,'conversations',{title:'Synthetic bookmark matrix',messages:[{role:'user',content_markdown:paragraph},{role:'assistant',content_markdown:'Verify the measured reading line.'}]})).conversation.id;
                await page.goto(`${base}/conversations/${bookmarkConversation}`);
                const block = page.locator('article[data-message-id]').first().locator('[data-block-index="0"]').first();
                await block.waitFor();
                await block.evaluate(el=>{const r=el.closest('[data-reader-scroll-root]'),rect=el.getBoundingClientRect();r.scrollTop+=rect.top-r.getBoundingClientRect().top+rect.height*.45-120;});
                await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
                const offset = await block.evaluate(el=>{
                    const line=el.closest('[data-reader-scroll-root]').getBoundingClientRect().top+120;
                    const w=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);let cp=0,nearest=-1,min=Infinity;
                    while(w.nextNode()){const n=w.currentNode;let unit=0;for(const c of n.textContent){
                        const range=document.createRange();range.setStart(n,unit);unit+=c.length;range.setEnd(n,unit);
                        const b=range.getBoundingClientRect(),d=Math.max(b.top-line,line-b.bottom,0);
                        if(b.width&&b.height&&d<min){min=d;nearest=cp;}cp++;
                    }}return nearest;
                });
                assert.ok(offset>100 && offset<Array.from(paragraph).length-160);
                const saved = page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/annotations'));
                let save=page.locator('[data-reader-header-action="save-position"]').filter({visible:true});
                if(!await save.count())await page.locator('[data-reader-more-actions=true],[data-reader-mobile-more-actions=true]').filter({visible:true}).click();
                const menu=page.locator('[data-reader-header-menu] [data-reader-header-action="save-position"]').filter({visible:true});
                if(await menu.count())save=menu;
                await save.click();assert.ok((await saved).ok());
                const [bookmark]=await api(after,`conversations/${bookmarkConversation}/annotations`,undefined,'GET');
                assert.equal(bookmark.start_offset,offset);assert.equal(bookmark.quote,Array.from(paragraph).slice(offset,offset+160).join(''));
                writeFileSync(join(output,'heading-matrix.json'),JSON.stringify({fixture:'synthetic',headings:8,matchingDuplicateHeadings:2,semanticFormulaAndLink:true,orderedListItems:2,sourceCopyExact:true,bookmarkCodePointOffset:offset,bookmarkQuoteLength:160,bookmarkMatchesReadingLine:true},null,2));
            } finally {
                if(bookmarkConversation)await api(after,'conversations/'+bookmarkConversation,undefined,'DELETE');
                await api(after,'conversations/'+cid,undefined,'DELETE');
            }
        }
        await ctx.close();
    }
}
finally {
    if (share)
        await api(after, 'shares/' + share.id + '/revoke', undefined).catch(() => { });
    if (id)
        await api(after, 'conversations/' + id, undefined, 'DELETE').catch(() => { });
    await browser.close();
}
