import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { loadTableFixtureModule } from "./markdown-table-source-fixture.mjs";
const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const React = require("react"), { renderToStaticMarkup } = require("react-dom/server");
const { default: Markdown } = await import(pathToFileURL(require.resolve("react-markdown")));
const { module: tools } = await loadTableFixtureModule("../../apps/web/features/editing/delimited-table-import.ts");
const { module: config } = await loadTableFixtureModule("../../apps/web/features/rich-markdown/rich-markdown-config.ts");
const { parseDelimitedImport: parse, detectDelimitedImport: detect, buildImportedTable: build, verifyImportedTableTree: verify, applyDelimitedTableImport: apply } = tools;
function validate(result) {
  assert.equal(result.ok, true, JSON.stringify(result));
  let valid = false;
  const plugin = () => tree => { valid = verify(tree, result.values); };
  const html = renderToStaticMarkup(React.createElement(Markdown, { children: result.markdown,
    remarkPlugins: config.richMarkdownRemarkPlugins([plugin]), rehypePlugins: config.scopedRichMarkdownRehypePlugins("import") }));
  assert.equal(valid, true); return html;
}
test("full TSV/CSV, BOM, CRLF, quotes, empty cells and trailing empty columns", () => {
  for (const sep of [",", "\t"]) for (const nl of ["\n", "\r\n", "\r"]) {
    const source = '\uFEFFa'+sep+'b'+sep+nl+'"001"'+sep+'""'+sep+nl;
    const result = parse(source, sep);
    assert.deepEqual(result, { ok:true, delimiter:sep, rows:[["a","b",""],["001","",""]], consumed:source.length });
    validate(build(result, true)); validate(build(result, false));
  }
  assert.deepEqual(parse('a,b\n"x,y","a""b"', ",").rows, [["a","b"],["x,y",'a"b']]);
});
test("malformed quotes, ambiguous delimiters, irregular and prose input cannot apply", () => {
  for (const s of ['a,b\na"b"c,d','a,b\n"a"tail,d','a,b\n"unclosed,d']) assert.equal(parse(s,",").ok,false);
  assert.equal(detect("a,b\tc\n1,2\t3","auto").error.code,"ambiguous");
  assert.equal(detect("ordinary prose","auto").ok,false);
  assert.equal(parse("a,b\n1,2\n\n",",").error.code,"ragged");
  assert.equal(parse("a,b\n1,2,3",",").error.row,2);
});
test("literal punctuation, formulas, HTML, pipes, backslashes and entities stay text in the full renderer", () => {
  const fields = ["001", "=SUM(A1:A2)", "中文🙂", "\\|", "<b>x</b>", "**bold**", "$x^2$", "(1/3)", "==a==", "&#124;", "`x`", "-"];
  const input = "列\t值\n" + fields.map((s,i)=>`${i}\t${s}`).join("\n");
  const result = build(parse(input,"\t"),true);
  const html = validate(result);
  assert.doesNotMatch(html, /<strong|<math|<mark|<a |<b>/);
  assert.ok(html.includes("&lt;b&gt;x&lt;/b&gt;")); assert.ok(html.includes("001"));
});
test("GFM autolinks are detected by full-pipeline validation, never approved as unchanged literal cells", () => {
  // remark-gfm links decoded text even if punctuation is entity-encoded.
  // The editor must leave Apply disabled for these currently unsupported cells.
  for(const value of ["a@b.test","[x](https://example.test)","www.example.test"]) {
    const result=build(parse(`a,b\n1,${value}`,","),true);
    assert.equal(result.ok,true);
    assert.throws(()=>validate(result));
  }
});
test("quoted multiline is parsed completely but cannot silently become multiple GFM cells", () => {
  const result=parse('a,b\n"line1\r\nline2",x',",");
  assert.equal(result.rows[1][0],"line1\r\nline2");
  assert.deepEqual(build(result,true).error,{code:"unrepresentable",row:2,column:1});
  for(const value of [" padded", "padded ", "a  b", "a\tb", "\u0000", "\ud800"]) {
    assert.equal(build({ok:true,rows:[["a","b"],[value,"x"]],delimiter:",",consumed:0},true).ok,false);
  }
});
test("strict whole-table byte, row and column budgets never return an applicable prefix", () => {
  assert.equal(parse("a,b\n"+"x".repeat(1024*1024)+",y",",").error.code,"budget");
  assert.equal(parse(Array(5000).fill("a,b").join("\n"),",").error.code,"budget");
  assert.equal(parse(Array(201).fill("a").join(",")+"\n"+Array(201).fill("b").join(","),",").error.code,"budget");
  const result=build(parse("a,b\n"+"x".repeat(5000)+",tail",","),true);
  validate(result); assert.equal(result.values[1][0].length,5000);
});
test("full table validation includes off-page cells, keeps empty first row when not a header", () => {
  const result=build(parse("a,b\n"+Array.from({length:90},(_,i)=>`${i},tail${i}`).join("\n"),","),false);
  validate(result); assert.deepEqual(result.values[0],["",""]); assert.deepEqual(result.values[1],["a","b"]);
  const bad={...result,values:result.values.map(row=>[...row])}; bad.values.at(-1)[1]="missing";
  assert.throws(()=>validate(bad));
});
test("import action only replaces frozen whole lines or inserts at safe blank boundary, preserving CRLF and surroundings", () => {
  const result=build(parse("a,b\n1,2",","),true);
  for (const newline of ["\n","\r\n"]) {
    const raw=["a,b","1,2"].join(newline), before="Before"+newline+newline, after=newline+newline+"After";
    const source=before+raw+after, patch=apply(source,before.length,before.length+raw.length,result.markdown);
    assert.ok(patch); assert.equal(patch.from,before.length); assert.equal(patch.to,before.length+raw.length);
    assert.ok(patch.insert.includes(newline)); assert.equal(source.slice(0,patch.from),before); assert.equal(source.slice(patch.to),after);
  }
  assert.equal(apply("half a,b\n1,2",5,13,result.markdown),null);
  assert.equal(apply("```\na,b\n1,2\n```",4,11,result.markdown),null);
  assert.equal(apply("> a,b\n> 1,2",0,11,result.markdown),null);
  assert.ok(apply("",0,0,result.markdown));
});
