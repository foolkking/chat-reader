// Read committed blobs (never a mutable checkout); run from the Reader repository.
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { decisions } from './ofm-review-decisions.mjs';
import { loadTableFixtureModule } from './markdown-table-source-fixture.mjs';
const revision = '1e5657aaec1b74a4341950b97ce227e6a7d34feb', [repo, out, phase] = process.argv.slice(2);
if (!repo || !out || !['before', 'after'].includes(phase))
    throw Error('Require reference checkout, evidence directory and before/after');
const git = (...args) => execFileSync('git', ['-C', repo, ...args], { maxBuffer: 16 << 20 }), req = createRequire(new URL('../../apps/web/package.json', import.meta.url));
const ts = req('typescript'), React = req('react'), postcss = createRequire(req.resolve('next/package.json'))('postcss');
const { renderToStaticMarkup } = req('react-dom/server'), { default: MD } = await import(pathToFileURL(req.resolve('react-markdown')).href), { module: cfg } = await loadTableFixtureModule('../../apps/web/features/rich-markdown/rich-markdown-config.ts');
const sha = v => createHash('sha256').update(v).digest('hex'), table = (name, rows) => fs.writeFileSync(path.join(out, name), rows.map(row => row.map(v => String(v ?? '').replace(/[\r\n\t]+/g, ' ')).join('\t')).join('\n') + '\n');
const files = git('ls-tree', '-rz', '--name-only', revision).toString().split('\0').filter(Boolean);
if (files.length !== 49)
    throw Error('Reference tree changed');
const caps = [['common', 'Paragraphs, headings, inline text, line breaks, lists and quotes', 'CommonMark/GFM + preserved chat soft breaks; no second renderer'], ['time', 'Author timestamps and literal numbering', 'Fix content, do not synthesize numbering'], ['mark', 'Escaped, formatted, colored highlights', 'Repair delimiter parsing; add six marked swatches'], ['callout', 'Callout marker, fold, nesting, metadata', 'Fix boundary; keep native disclosures and render metadata as text'], ['tasks', 'Nested task lists and alternate checkbox marks', 'Keep source-offset editing; nonstandard markers remain literal'], ['table', 'Wide tables and escaped cells', 'Keep scrollable table and source-projected editing'], ['code', 'Inline/fenced and highlighted code', 'Keep Shiki, fenced source copy and allowances'], ['math', 'Inline/display formula and currency', 'Keep KaTeX; preserve demoted source spans'], ['graph', 'Mermaid diagrams', 'Keep deferred safe Mermaid renderer'], ['links', 'Links, autolinks and schemes', 'Keep scoped URL policy; no resolver by filename'], ['image', 'Images, dimensions and attachments', 'Use explicit occurrences; never infer attachment identity by file name'], ['fn', 'Named, repeated and inline footnotes', 'Use render-scoped footnote IDs and keyboard backlinks'], ['html', 'Raw HTML', 'Keep Reader safe subset; never enable unrestricted upstream HTML'], ['yaml', 'YAML properties and property editing', 'Do not strip chat text or introduce note-property editing'], ['comments', 'Obsidian comments', 'Preserve literal source rather than hiding chat text'], ['tag', 'Hashtags and note tags', 'No inferred vault/tag routes in chats'], ['blockid', 'Block IDs and headings as vault targets', 'Keep canonical message/block anchors instead of replacing identity'], ['wiki', 'Wiki/vault links and subpaths', 'No cross-conversation lookup by note name'], ['embed', 'Nested vault embeds and lookup', 'No vault; do not auto-open or recursively load other conversations'], ['theme', 'Theme rules, icons and fonts', 'Adapt local H5/H6 hierarchy and mark contrast; keep Reader tokens and fonts'], ['host', 'Note component lifecycle and context', 'Do not replace Reader windowing, offline scope or focus restoration'], ['build', 'Distribution, demo and developer tools', 'Reference only; no dependency or font transplant']];
const capSection = (section, s = '') => /callout/i.test(section) ? 'callout' : /front matter|propert/i.test(section) ? 'yaml' : /block identifier|block subpath/i.test(section) ? 'blockid' : /comment/i.test(section) ? 'comments' : /table/i.test(section) ? 'table' : /task list/i.test(section) ? 'tasks' : /footnote/i.test(section) ? 'fn' : /highlight/i.test(section) ? 'mark' : /math/i.test(section) ? 'math' : /tags/i.test(section) ? 'tag' : /wiki|vault files|file resolution|aliases|linktext/i.test(section) ? 'wiki' : /embed/i.test(section) ? 'embed' : /image/i.test(section) ? 'image' : /raw html|html block/i.test(section) ? 'html' : /autolink/i.test(section) ? 'links' : /fenced code/i.test(section) ? (/mermaid/.test(s) ? 'graph' : 'code') : 'common';
const scope = (f, label) => {
    if (/services\/note/.test(f)) return 'embed';
    if (/result\.ts/.test(f)) return 'host';
    if (/draw\.ts/.test(f) && /math|tex/i.test(label)) return 'math';
    if (/ofm-theme|font|chessboard|icons/.test(f))
    return 'theme'; if (/spec\.test|SPEC/.test(f))
    return capSection(label); if (/lock.json|\.github|\.config|tsconfig|package.json|README|LICENSE|\.gitignore|\.png/.test(f))
    return 'build'; if (/frontmatter|proprow|services\/note/.test(f))
    return 'yaml'; if (/embeds/.test(f))
    return 'embed'; if (/footnote/.test(f))
    return 'fn'; if (/tex\.ts/.test(f))
    return 'math'; if (/draw\.ts/.test(f))
    return /code|prism|highlight/i.test(label) ? 'code' : 'graph'; if (/inline|core|block|sniff|render\.ts|decorate/.test(f)) {
    for (const [re, c] of [[/highlight/i, 'mark'], [/callout/i, 'callout'], [/footnote/i, 'fn'], [/comment/i, 'comments'], [/task/i, 'tasks'], [/block.?id/i, 'blockid'], [/image|dimension/i, 'image'], [/wiki|vault/i, 'wiki'], [/embed/i, 'embed'], [/math/i, 'math'], [/tag/i, 'tag'], [/link|scheme/i, 'links'], [/frontmatter|property/i, 'yaml']])
        if (re.test(label))
            return c;
    return 'common';
} if (/example|\.html|demo/.test(f))
    return 'build'; return /components|sheet/.test(f) ? 'host' : 'common'; };
const testsFor = c => ({ yaml: 'sniff.test.ts; spec.test.ts; examples/ofm-frontmatter.html', embed: 'embeds.test.ts; services/note.test.ts', theme: 'services/icons.test.ts (icons); examples (visual)', wiki: 'sniff.test.ts; spec.test.ts', build: 'CI/pages; not a Reader runtime input', host: 'examples (integration)' }[c] || 'spec.test.ts; sample matrix');
function styleArea(selector) {
    for (const [pattern, capability] of [
        [/frontmatter|metadata-|property|properties/, 'yaml'], [/callout/, 'callout'], [/footnote/, 'fn'],
        [/mermaid/, 'graph'], [/math|katex/, 'math'], [/mark\b|highlight(?!ed-code)/, 'mark'],
        [/code|syntax|token|pre\b/, 'code'], [/checkbox|task-list/, 'tasks'],
        [/table|thead|tbody|\btd\b|\bth\b/, 'table'], [/embed/, 'embed'], [/\bimg\b|image/, 'image'],
        [/tag\b/, 'tag'], [/internal-link|external-link|wikilink/, 'links'],
    ]) if (pattern.test(selector)) return capability;
    return 'theme';
}
const rows = [['file', 'range', 'part/input', 'output or decision', 'capability', 'conditional / failure lines', 'related upstream tests']], inventory = [['commit', 'file', 'blob_sha256', 'bytes', 'lines', 'records']], samples = [['sample', 'SPEC line', 'module', 'upstream status', 'Reader output SHA256', 'observed semantic elements', 'text preview', 'decision (not a pass count)']];
function inspectProgram(f, text, add, offset = 0) { const tree = ts.createSourceFile(f, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS); const line = p => tree.getLineAndCharacterOfPosition(p).line + 1 + offset; const visit = (node, parent = 'module') => { const label = node.name?.getText(tree) || node.parent?.name?.getText(tree) || (/CallExpression/.test(ts.SyntaxKind[node.parent?.kind]) ? node.parent.arguments[0]?.getText(tree).slice(0, 90) : '') || parent; const isFn = ts.isFunctionLike(node) && node.body; const top = node.parent === tree; if (isFn || top) {
    const calls = new Set(), guards = [];
    const walk = n => { if (n !== node && ts.isFunctionLike(n))
        return; if (ts.isIfStatement(n) || ts.isThrowStatement(n) || ts.isCatchClause(n) || ts.isConditionalExpression(n) || ts.isCaseClause(n))
        guards.push(line(n.getStart(tree))); if (ts.isCallExpression(n))
        calls.add(n.expression.getText(tree).slice(0, 55)); ts.forEachChild(n, walk); };
    walk(node);
    const named = ts.isVariableStatement(node) ? node.declarationList.declarations.map(n => n.name.getText(tree)).join(',') : label;
    add(line(node.getStart(tree)), line(node.end), ts.SyntaxKind[node.kind] + ': ' + named + (isFn ? '(' + node.parameters.map(n => n.name.getText(tree)).join(',') + ')' : ''), calls.size ? 'dispatch: ' + [...calls].join('; ') : ts.isImportDeclaration(node) ? 'uses ' + node.moduleSpecifier.getText(tree) : 'declaration / publication', scope(f, named), guards.join(',') || '—');
} ts.forEachChild(node, n => visit(n, label)); }; ts.forEachChild(tree, n => visit(n)); }
for (const f of files) {
    const buf = git('show', revision + ':' + f), binary = /\.(png|woff2)$/.test(f), text = binary ? '' : buf.toString(), lines = text.split('\n'), start = rows.length;
    const add = (a, b, name, effect, cap = scope(f, name), branches = '—') => rows.push([f, `${a}–${b}`, name, effect, cap, branches, testsFor(cap)]);
    if (binary) {
        add(0, buf.length - 1, buf.subarray(0, 4).toString('hex'), /png/.test(f) ? `${buf.readUInt32BE(16)}×${buf.readUInt32BE(20)} public preview; no runtime use` : 'WOFF2 font data; keep currently installed Reader math fonts');
    }
    else if (f === 'src/ofm-theme.ts') {
        const body = text.match(/css`([\s\S]*)`;/)[1], offset = text.slice(0, text.indexOf('css`') + 4).split('\n').length - 1;
        add(1, offset + 1, 'Lit stylesheet wrapper', 'Optional upstream theme; not imported');
        postcss.parse(body).walk(n => {
            if (n.type === 'comment') return;
            const parent = n.parent?.selector ?? n.parent?.name ?? 'theme';
            const name = n.type === 'decl' ? parent + ' → ' + n.prop : n.selector ?? '@' + n.name + ' ' + n.params;
            const cap = styleArea(n.selector ?? parent);
            add(n.source.start.line + offset, n.source.end.line + offset, name,
                n.type === 'decl' ? `value: ${n.value}` : 'selector/group scope', cap);
        });
    }
    else if (/\.(ts|js|mjs)$/.test(f)) {
        inspectProgram(f, text, add);
    }
    else if (f === 'SPEC.md') {
        let section = 'Introduction', first = 1, n = 0;
        for (const [idx, v] of lines.entries()) {
            if (/^#{2,3} /.test(v)) {
                add(first, idx, section, 'syntax contract and examples', capSection(section));
                section = v.replace(/^#+ /, '');
                first = idx + 1;
            }
        }
        add(first, lines.length, section, 'references', capSection(section));
        const fence = '`'.repeat(32), pattern = new RegExp('^' + fence + ' example( minimal)?\\n([\\s\\S]*?)^' + fence + '$', 'gm');
        for (const m of text.matchAll(pattern)) {
            const line = text.slice(0, m.index).split('\n').length, heading = lines.slice(0, line).findLast(v => /^#{2,3} /.test(v)) ?? '', number = m[1] ? `${n}m` : String(++n), [input] = m[2].split(/^\.$/m), source = input.replaceAll('→', '\t'), cap = (number === '1' ? 'mark' : capSection(heading, source));
            const html = renderToStaticMarkup(React.createElement(MD, { remarkPlugins: cfg.richMarkdownRemarkPlugins(), rehypePlugins: cfg.scopedRichMarkdownRehypePlugins('sample'), remarkRehypeOptions: cfg.richMarkdownRehypeOptions('sample'), children: source, skipHtml: true }));
            samples.push([number, line, cap, ['17', '71'].includes(number) ? 'SKIPPED upstream raw HTML' : m[1] ? 'minimal, not numbered' : 'specified', sha(html), [...new Set([...html.matchAll(/<([\w-]+)/g)].map(x => x[1]))].join(' '), html.replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim().slice(0, 100), caps.find(([id]) => id === cap)[2]]);
        }
        if (n !== 71 || samples.length !== 75)
            throw Error('spec coverage');
    }
    else if (f === 'package-lock.json') {
        const tree = ts.parseJsonText(f, text), root = tree.statements[0].expression;
        const line = p => tree.getLineAndCharacterOfPosition(p).line + 1;
        for (const key of root.properties) {
            if (key.name.text !== 'packages') {
                add(line(key.getStart(tree)), line(key.end), key.name.text, 'lockfile metadata', 'build');
                continue;
            }
            for (const entry of key.initializer.properties) {
                const item = JSON.parse(entry.initializer.getText(tree));
                add(line(entry.getStart(tree)), line(entry.end), entry.name.text || 'root', `${item.version ?? 'root'}; keys: ${Object.keys(item).join(', ')}; ${Object.keys(item.dependencies || {}).length} dependencies; never imported`, 'build');
            }
        }
    }
    else {
        let idx = 0;
        while (idx < lines.length) {
            const i = idx;
            idx++;
            if (lines[i].trim()) {
                while (idx < lines.length && lines[idx].trim() && !/^\s*(<script|<\/script|#+ )/.test(lines[idx]))
                    idx++;
            }
            else {
                while (idx < lines.length && !lines[idx].trim())
                    idx++;
            }
            const part = lines[i].trim().slice(0, 100) || 'spacing';
            add(i + 1, idx, part, /\.html|demo/.test(f) ? 'demo markup / embedded script / style; standalone, not Reader navigation' : /license/i.test(f) ? 'license / redistribution boundary' : 'configuration, documentation or fixture');
        }
    }
    if (f.endsWith('.html')) {
        for (const m of text.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
            const offset = text.slice(0, m.index + m[0].indexOf('>') + 1).split('\n').length - 1;
            if (m[2].trim())
                inspectProgram(f, m[2], add, offset);
            else
                add(offset + 1, offset + 1, 'module loading', m[1] || 'empty inline module', 'build');
        }
    }
    inventory.push([revision, f, sha(buf), buf.length, binary ? 0 : lines.length, rows.length - start]);
}
table('file-inventory.tsv', inventory);
table('file-sections.tsv', rows);
table('examples-' + phase + '.tsv', samples);
table('capabilities.tsv', [['module', 'upstream behavior', 'Reader decision', 'primary disposition', 'Reader before', 'reader value / adoption boundary', 'verification and limits', 'related sample IDs', 'source records'], ...caps.map(([c, title, decision]) => [c, title, decision, ...decisions[c], samples.filter(r => r[2] === c).map(r => r[0]).join(',') || 'Reader local fixture / demo', rows.filter(r => r[4] === c).length])]);
console.log(JSON.stringify({ files: files.length, sections: rows.length - 1, capabilities: caps.length, samples: samples.length - 1, phase }));
