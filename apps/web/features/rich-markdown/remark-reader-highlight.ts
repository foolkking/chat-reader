/** Micromark sees raw delimiters before CommonMark consumes escapes/entities.
 * Emit tiny tokens; group their actual phrasing siblings, not rendered HTML. */
type Code = number | null;
type State = (code: Code) => State | undefined;
type Effects = {
    enter(name: string, options?: {
        contentType: string;
    }): unknown;
    exit(name: string): unknown;
    consume(code: number): void;
};
type Point = {
    offset: number;
    line: number;
    column: number;
};
type Position = {
    start: Point;
    end: Point;
};
type Node = {
    type: string;
    value?: string;
    children?: Node[];
    position?: Position;
    identifier?: string;
    label?: string;
    data?: {
        hName?: string;
        hProperties?: Record<string, string>;
    };
};
type Builder = {
    enter(node: Node, token: unknown): void;
    exit(token: unknown): void;
};
const colors: Record<string, string> = { "🔴": "red", "🟠": "orange", "🟡": "yellow", "🟢": "green", "🔵": "blue", "🟣": "purple" };
function equals(this: {
    previous: Code;
}, e: Effects, ok: State, no: State): State {
    return c => { if (c !== 61 || this.previous === 61)
        return no(c); e.enter('readerMarkFence'); e.consume(c); return c => { if (c !== 61)
        return no(c); e.consume(c); e.exit('readerMarkFence'); return c => c === 61 ? no(c) : ok(c); }; };
}
function note(e: Effects, ok: State, no: State): State {
    let depth = 0, count = 0, ticks = 0, run = 0, escaped = false;
    const inner: State = c => {
        if (c === null || c < 0 || ++count > 4096)
            return no(c);
        if (escaped) {
            escaped = false;
            e.consume(c);
            return inner;
        }
        if (c === 96) {
            run++;
            e.consume(c);
            return inner;
        }
        if (run) {
            if (!ticks)
                ticks = run;
            else if (ticks === run)
                ticks = 0;
            run = 0;
        }
        if (!ticks) {
            if (c === 92)
                escaped = true;
            else if (c === 91) {
                if (++depth > 32)
                    return no(c);
            }
            else if (c === 93 && depth-- === 0) {
                e.exit('chunkText');
                e.enter('readerNoteFence');
                e.consume(c);
                e.exit('readerNoteFence');
                e.exit('readerInlineNote');
                return ok;
            }
        }
        e.consume(c);
        return inner;
    };
    return c => { if (c !== 94)
        return no(c); e.enter('readerInlineNote'); e.enter('readerNoteFence'); e.consume(c); return c => { if (c !== 91)
        return no(c); e.consume(c); e.exit('readerNoteFence'); return c => { if (c === 93 || c === null || c < 0)
        return no(c); e.enter('chunkText', { contentType: 'text' }); return inner(c); }; }; };
}
export function remarkReaderHighlight(this: {
    data(): object;
}) {
    const data = this.data() as Record<string, unknown[]>;
    (data.micromarkExtensions ??= []).push({ text: { 61: { tokenize: equals }, 94: { tokenize: note } } });
    (data.fromMarkdownExtensions ??= []).push({ enter: { readerMarkFence(this: Builder, t: unknown) { this.enter({ type: 'readerMarkFence' }, t); }, readerInlineNote(this: Builder, t: unknown) { this.enter({ type: 'readerInlineNote', children: [] }, t); } }, exit: { readerMarkFence(this: Builder, t: unknown) { this.exit(t); }, readerInlineNote(this: Builder, t: unknown) { this.exit(t); } } });
    return (tree: Node, file: {
        value?: unknown;
    }) => {
        const source = typeof file.value === 'string' ? file.value : '';
        if (!source.includes('==') && !source.includes('^['))
            return;
        const used = new Set<string>(), definitions: Node[] = [];
        let n = 0;
        const reserve = (x: Node) => { if (x.identifier)
            used.add(x.identifier.toLowerCase()); x.children?.forEach(reserve); };
        reserve(tree);
        const visit = (parent: Node) => {
            if (!parent.children)
                return;
            const out: Node[] = [];
            let opener = -1;
            for (const child of parent.children) {
                visit(child);
                if (child.type === 'readerInlineNote') {
                    let id;
                    do {
                        id = `reader-inline-${++n}`;
                    } while (used.has(id));
                    used.add(id);
                    definitions.push({ type: 'footnoteDefinition', label: id, identifier: id, position: child.position, children: [{ type: 'paragraph', children: child.children, position: child.position }] });
                    out.push({ type: 'footnoteReference', label: id, identifier: id, position: child.position });
                    continue;
                }
                if (child.type !== 'readerMarkFence') {
                    out.push(child);
                    continue;
                }
                const pos = child.position!;
                const open = opener < 0 ? null : out[opener];
                if (open && open.position!.end.line === pos.start.line && opener < out.length - 1 && !/\s/u.test(source[pos.start.offset - 1] || ' ')) {
                    const content = out.splice(opener + 1), color = content[0]?.type === 'text' ? colors[Array.from(content[0].value || '')[0] || ''] : undefined;
                    // Keep the source emoji visible as a non-color cue and in copied text.
                    out[opener] = { type: 'readerHighlight', children: content, position: { start: open.position!.start, end: pos.end }, data: { hName: 'mark', ...(color ? { hProperties: { dataReaderHighlight: color } } : {}) } };
                    opener = -1;
                }
                else {
                    opener = source[pos.end.offset] && !/\s/u.test(source[pos.end.offset]) ? out.length : -1;
                    out.push({ type: 'text', value: '==', position: pos });
                }
            }
            parent.children = out;
        };
        visit(tree);
        tree.children?.push(...definitions);
    };
}
