import assert from "node:assert/strict";
import { join } from "node:path";
import { writeFileSync } from "node:fs";

export async function markdownLightCases({ page, expect, run, startWorkspace, openWorkspaceTable, out }) {
  const dialog = page.getByTestId("source-editor-table-tool");
  const workspace = page.getByTestId("floating-source-workspace");
  const apply = dialog.getByRole("button", { name: "Apply", exact: true });
  await run("screenshot table: literal source explains the empty column; proper delimiters render two cells", async () => {
    for (const correct of [false, true]) {
      const source = "| 核心组件 | 源码位置 |\n| --- | --- |\n" + (correct
        ? "| `BaseEnv` | `example/env.py` |"
        : "| `BaseEnv<code> &#124; </code>example/env.py` |");
      await startWorkspace(source, true);
      await workspace.evaluate(element => { element.style.width = "min(1200px, 100vw)"; });
      await workspace.getByTestId("source-editor-preview-toggle").click();
      const preview = workspace.getByTestId("source-editor-rich-preview");
      await expect(preview.locator("tbody td")).toHaveCount(2);
      await expect(preview.locator("tbody td").last()).toHaveText(correct ? "example/env.py" : "");
      await expect(preview.locator("tbody td").first()).toHaveText(correct ? "BaseEnv" : "BaseEnv<code> &#124; </code>example/env.py");
      await page.screenshot({ path: join(out, correct ? "table-correct-source.png" : "table-literal-source.png") });
    }
  });
  await run("blank table: empty document and selected prose insert without replacement, one Undo/Redo", async () => {
    for (const [source, zh, width] of [["", false, 1440], ["Keep selected prose", true, 375]]) {
      await startWorkspace(source, zh);
      await page.setViewportSize({ width, height: 812 });
      await page.evaluate(source => window.workspaceGate.select(0, source.length), source);
      await openWorkspaceTable(false);
      const create = dialog.getByRole("button", { name: zh ? "新建空表格" : "Create blank table", exact: true });
      await expect(create).toBeInViewport();
      await page.screenshot({ path: join(out, zh ? "blank-table-entry-mobile.png" : "blank-table-entry-desktop.png") });
      await create.click();
      await expect(dialog).toHaveCount(0);
      const result = await page.evaluate(() => window.workspaceGate.source());
      assert.ok(result.startsWith("|  |  |  |\n| --- | --- | --- |"));
      assert.ok(result.endsWith(source));
      assert.equal(result.split("\n").filter(line => line.startsWith("|")).length, 5);
      await workspace.getByTestId("source-editor-undo").click();
      await expect.poll(() => page.evaluate(() => window.workspaceGate.source())).toBe(source);
      await workspace.getByTestId("source-editor-redo").click();
      await expect.poll(() => page.evaluate(() => window.workspaceGate.source())).toBe(result);
      assert.deepEqual(await page.evaluate(() => window.workspaceWrites), []);
      await page.screenshot({ path: join(out, zh ? "blank-table-mobile.png" : "blank-table-desktop.png") });
    }
  });
  await run("delimited conversion: complete selection, literal cells, tail page, one Undo and Redo", async () => {
    const raw = "Name\tValue\tEmpty\n" + Array.from({ length: 75 }, (_, i) => `${i === 0 ? "001" : `row${i}`}\t${i === 74 ? "**literal**" : "=SUM(A1:A2)"}\t`).join("\n");
    const source = `Before\n\n${raw}\n\nAfter`;
    await startWorkspace(source);
    await page.evaluate(({ raw }) => window.workspaceGate.select(8, 8 + raw.length), { raw });
    await openWorkspaceTable(false);
    await expect(apply).toBeEnabled();
    await expect(dialog.locator("td").first()).toHaveText("001");
    await dialog.getByRole("button", { name: "Last table rows", exact: true }).click();
    await expect(dialog.locator("td").filter({ hasText: "**literal**" })).toHaveCount(1);
    await dialog.getByRole("button", { name: "Row 75, column 2", exact: true }).click();
    await dialog.getByTestId("source-editor-table-cell-input").fill("改后🙂");
    await expect(apply).toBeEnabled();
    await page.screenshot({ path: join(out, "delimited-tail.png") });
    await apply.click();
    const changed = await page.evaluate(() => window.workspaceGate.source());
    assert.ok(changed.startsWith("Before\n\n")); assert.ok(changed.endsWith("\n\nAfter"));
    assert.ok(changed.includes("改后🙂")); assert.ok(changed.includes("001")); assert.ok(!changed.includes("**literal**"));
    // A later typing transaction must undo separately from conversion.
    await page.evaluate(() => window.workspaceGate.isolatedInsert(" later"));
    await workspace.getByTestId("source-editor-undo").click();
    assert.equal(await page.evaluate(() => window.workspaceGate.source()), changed);
    await workspace.getByTestId("source-editor-undo").click();
    assert.equal(await page.evaluate(() => window.workspaceGate.source()), source);
    await workspace.getByTestId("source-editor-redo").click();
    assert.equal(await page.evaluate(() => window.workspaceGate.source()), changed);
  });
  await run("delimited conversion: blank insertion, header choice, invalid input, cancellation and stale guard", async () => {
    await startWorkspace("Before\n\n\n\nAfter");
    await page.evaluate(() => window.workspaceGate.select(8));
    await openWorkspaceTable(false);
    const input = dialog.getByTestId("source-editor-table-delimited");
    await input.fill('a,b,\n001,"x,y",');
    await expect(apply).toBeEnabled();
    await dialog.getByLabel("First row is header").uncheck();
    await expect(dialog.locator("td").first()).toHaveText("a");
    await expect(apply).toBeEnabled();
    await input.fill('a,b\n"broken');
    await expect(dialog.getByRole("alert")).toContainText("not closed");
    await expect(apply).toHaveCount(0);
    await input.fill('a,b\n"multi\nline",x');
    await expect(dialog.getByRole("alert")).toContainText("line breaks");
    await input.fill('a,b\n1,2');
    await expect(apply).toBeEnabled();
    await page.evaluate(() => window.workspaceGate.insert(0, "new "));
    await expect(apply).toBeDisabled();
    await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
    assert.equal(await page.evaluate(() => window.workspaceGate.source()), "new Before\n\n\n\nAfter");
  });
  const geometry = [];
  await run("single-line toolbars: narrow host, Chinese/English, keyboard reveal and local overflow", async () => {
    for (const zh of [false, true]) for (const width of [280, 320, 375, 400, 560, 720]) {
      await startWorkspace("Synthetic selected words\n\nMore text", zh);
      await page.evaluate(width => {
        const shell = document.querySelector("[data-source-editor-shell]");
        shell.style.width = `${width}px`; shell.style.maxWidth = "100%";
      }, width);
      const toolbar = workspace.locator("[data-source-editor-actions]");
      const g = await toolbar.evaluate(el => {
        const buttons = [...el.querySelectorAll("button,label")].map(b => {
          const r=b.getBoundingClientRect();return {top:r.top,width:r.width,bottom:r.bottom};
        });
        return { buttons, width:el.clientWidth, pageOverflow:document.documentElement.scrollWidth>innerWidth };
      });
      assert.equal(new Set(g.buttons.map(b=>Math.round(b.top))).size,1);
      assert.ok(g.buttons.every(b=>b.width>=39)); assert.equal(g.pageOverflow,false);
      await workspace.getByTestId("source-editor-tools-toggle").click();
      const panel=workspace.getByTestId("source-editor-command-panel");
      await panel.locator("button").first().focus();
      const scrollBefore=await page.evaluate(()=>({x:scrollX,y:scrollY,editor:window.workspaceGate.view().scrollDOM.scrollTop}));
      await page.keyboard.press("End");
      const focus=await panel.evaluate(el=>{
        const r=el.getBoundingClientRect(),b=document.activeElement.getBoundingClientRect();
        return {visible:b.left>=r.left&&b.right<=r.right,lines:new Set([...el.querySelectorAll("button")].map(b=>Math.round(b.getBoundingClientRect().top))).size};
      });
      assert.equal(focus.visible,true);assert.equal(focus.lines,1);
      assert.deepEqual(await page.evaluate(()=>({x:scrollX,y:scrollY,editor:window.workspaceGate.view().scrollDOM.scrollTop})),scrollBefore);
      await page.keyboard.press("Escape");
      await page.evaluate(()=>window.workspaceGate.select(0,9));
      const selection=page.getByTestId("source-editor-selection-tools");
      await expect(selection).toBeVisible();
      const actual=await selection.boundingBox();assert.ok(actual.width<=width);
      geometry.push({zh,width,...g,selectionWidth:actual.width});
      if(width===280)await page.screenshot({path:join(out,`toolbar-280-${zh?"zh":"en"}.png`)});
    }
  });
  writeFileSync(join(out,"single-line-geometry.json"),JSON.stringify(geometry,null,2));
  await run("original thead: row 51, horizontal column alignment, table end, next table and narrow remount",async()=>{
    const table=(rows,columns)=>`| ${Array.from({length:columns},(_,i)=>`Long header ${i}`).join(" | ")} |\n| ${Array(columns).fill("---").join(" | ")} |\n`
      + Array.from({length:rows},(_,r)=>`| ${Array.from({length:columns},(_,c)=>`Row ${r+1} column ${c}`).join(" | ")} |`).join("\n");
    const source=table(120,10)+"\n\nBetween tables\n\n"+table(100,6);
    await page.evaluate(source=>{
      const root=document.querySelector("#root");root.setAttribute("data-reader-scroll-root","true");
      Object.assign(root.style,{height:"600px",overflowY:"auto",width:"900px",scrollPaddingTop:"32px"});
      window.startBodyProbe(source);
    },source);
    await expect(page.locator(".reader-table-pinned")).toHaveCount(2);
    const samples=[];
    for (const [width, tableIndex, rowIndex, x] of [[900,0,50,0],[900,0,50,320],[900,0,119,320],[900,1,50,180],[375,1,50,180],[375,0,50,100]]) {
      await page.evaluate(({width,tableIndex,rowIndex,x})=>{
        const root=document.querySelector("#root");root.style.width=`${width}px`;
        const table=root.querySelectorAll("table")[tableIndex],row=table.tBodies[0].rows[rowIndex];
        root.scrollTop+=row.getBoundingClientRect().top-root.getBoundingClientRect().top-100;
        table.closest(".markdown-table").scrollLeft=x;
      },{width,tableIndex,rowIndex,x});
      await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
      const v=await page.evaluate(tableIndex=>{
        const root=document.querySelector("#root"),table=root.querySelectorAll("table")[tableIndex],h=table.tHead.getBoundingClientRect(),b=table.getBoundingClientRect();
        return {headerTop:h.top,headerBottom:h.bottom,tableBottom:b.bottom,line:root.getBoundingClientRect().top+32,
          mismatch:Math.max(...[...table.tHead.rows[0].cells].map((c,i)=>Math.abs(c.getBoundingClientRect().left-table.tBodies[0].rows[0].cells[i].getBoundingClientRect().left))),
          scrollerY:table.closest(".markdown-table").scrollTop,heads:table.querySelectorAll("thead").length};
      },tableIndex);
      assert.ok(v.headerBottom<=v.tableBottom+1);assert.ok(v.headerTop<=v.line+1);assert.ok(v.mismatch<1);assert.equal(v.scrollerY,0);assert.equal(v.heads,1);
      samples.push({width,tableIndex,rowIndex,x,...v});
    }
    await page.screenshot({path:join(out,"pinned-header-narrow.png")});
    writeFileSync(join(out,"pinned-header-geometry.json"),JSON.stringify(samples,null,2));
    await page.evaluate(()=>{window.stopBodyProbe();const root=document.querySelector("#root");root.removeAttribute("data-reader-scroll-root");root.removeAttribute("style");});
    await expect(page.locator(".reader-table-pinned")).toHaveCount(0);
  });
}
