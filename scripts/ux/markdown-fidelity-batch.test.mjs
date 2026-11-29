import assert from 'node:assert/strict';
import test from 'node:test';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { loadTableFixtureModule } from './markdown-table-source-fixture.mjs';
const require = createRequire(new URL('../../apps/web/package.json', import.meta.url)), react = require('react'), { renderToStaticMarkup } = require('react-dom/server'), { default: Markdown } = await import(pathToFileURL(require.resolve('react-markdown')).href);
const { module: c } = await loadTableFixtureModule('../../apps/web/features/rich-markdown/rich-markdown-config.ts');
const html = (src, scope = 'synthetic') => renderToStaticMarkup(react.createElement(Markdown, { children: src, remarkPlugins: c.richMarkdownRemarkPlugins(), rehypePlugins: c.scopedRichMarkdownRehypePlugins(scope), remarkRehypeOptions: c.richMarkdownRehypeOptions(scope), skipHtml: true }));
test('literal delimiters and whitespace survive; formatted children remain inside the same mark', () => {
    for (const src of [String.raw `\==literal\==`, '&#61;=literal==', '```\n==code==\n```', '`==code==`', '===literal===', '== open =='])
        assert.doesNotMatch(html(src), /<mark/);
    assert.match(html('中文 ==加粗 **重点**== 保留'), /<mark>加粗 <strong>重点<\/strong><\/mark>/);
    assert.match(html('It costs $ 5 or $5 and more.'), /It costs \$ 5 or \$5 and more\./);
    assert.match(html('==🔵blue== and $x^2$'), /data-reader-highlight="blue"/);
    assert.match(html('$x^2$'), /<math/);
});
test('callout marker escapes, whitespace and metadata do not consume ordinary Chinese or English prose', () => {
    for (const src of ['> [!info]nospace', '> [!info]紧邻正文', String.raw `> \[!tip] literal`, '> [!info]**not spaced**'])
        assert.match(html(src), /<blockquote>/);
    const formatted = html('> [!tip|附注]+ 标题\n> Text\n> > [!note] Nested');
    assert.match(formatted, /<details[^>]+open/);
    assert.match(formatted, /标题 · 附注/);
    assert.match(formatted, /data-reader-callout="note"/);
});
test('inline notes, named notes and repeated refs have scoped return targets; literal brackets stay source', () => {
    const src = 'An ^[inline *note*, `]` and [link](https://example.test)]. Named[^reader-inline-1], again[^reader-inline-1].\n\n[^reader-inline-1]: Existing.';
    for (const scope of ['same-A', 'same-A!', '0'.repeat(85) + 'a']) {
        const output = html(src, scope);
        assert.match(output, /<em>note<\/em>/);
        const hrefs = [...output.matchAll(/href="#([^"]+)"/g)].map(m => m[1]);
        assert.equal(hrefs.length, 6);
        for (const id of hrefs)
            assert.ok(output.includes(`id="${id}"`));
    }
    assert.doesNotMatch(html(String.raw `\^[literal]`), /data-footnote-ref/);
    assert.doesNotMatch(html('`^[code]` ^[unclosed'), /data-footnote-ref/);
    assert.match(html('---\nname: ordinary text\n---\n\n%%not hidden%% [[Other]]'), /not hidden/);
});
