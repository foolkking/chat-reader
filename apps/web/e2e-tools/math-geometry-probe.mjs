// Standalone deterministic Chromium probe for the actual Reader viewport owner.
// Run from apps/web with PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH or bundled Chromium.
/* global document, requestAnimationFrame, window, console, process */
import fs from "node:fs";
import path from "node:path";
import {fileURLToPath} from "node:url";
import assert from "node:assert/strict";
import ts from "typescript";
import {chromium} from "@playwright/test";
const here=path.dirname(fileURLToPath(import.meta.url));
const code = ["text-anchor", "block-virtualization", "reader-navigation", "reading-viewport"].map(name => {
  const file = path.resolve(here, "../features/conversations", name + ".ts");
  const js = ts.transpileModule(fs.readFileSync(file,"utf8"), {compilerOptions:{target: ts.ScriptTarget.ES2021,module:ts.ModuleKind.CommonJS}}).outputText;
  return `modules["./${name}"] = {}; ((exports, require) => { ${js} })(modules["./${name}"], n => modules[n]);`;
}).join("\n");
(async () => {
  const browser = await chromium.launch(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ?
    {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH} : {channel:"chromium"});
  try {
    const page=await browser.newPage({viewport:{width:900,height:700}});
    await page.setContent(`<style>*{box-sizing:border-box}body{margin:0}#root{height:440px;overflow:auto;font:18px/24px Arial}.katex{display:block;position:absolute;top:36px}</style>
      <div id="root" data-reader-scroll-root="true"><article id="article" data-message-id="synthetic" data-message-version-id="v1">
      <div id="before" style="height:260px"></div>
      <div id="math" data-block-index="0" data-block-type="math" style="position:relative;height:140px"><span class="katex">f(x) + x</span></div>
      <div id="prose" data-block-index="1" data-block-type="paragraph" style="height:52px">Stable plain text.</div><div style="height:700px"></div></article></div>`);
    await page.addScriptTag({content:`const modules={};${code};window.owners=modules["./reading-viewport"];`});
    const result=await page.evaluate(async ()=>{
      const root=document.getElementById("root"), math=document.getElementById("math"), prose=document.getElementById("prose");
      root.scrollTop=187;const stop=window.owners.observeReadingViewport(document.getElementById("article"));
      const frame=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      await frame();const start=prose.getBoundingClientRect().top;
      // Typesetting moves only a glyph *inside* its existing formula box. No
      // prose moved, so a root scroll would be a false correction.
      math.firstElementChild.style.top="87px";window.owners.reconcileReadingViewport(math);
      const afterGlyph=prose.getBoundingClientRect().top;
      await frame();const beforeGrowth=prose.getBoundingClientRect().top;
      // Actual upstream growth MUST still be compensated before paint.
      document.getElementById("before").style.height="301px";window.owners.reconcileReadingViewport(math);
      const afterGrowth=prose.getBoundingClientRect().top;stop();return {falseMovement:afterGlyph-start,realGrowthMovement:afterGrowth-beforeGrowth};
    });
    console.log(JSON.stringify(result));assert(Math.abs(result.falseMovement)<=1,"glyph reflow must not drag adjacent prose");
    assert(Math.abs(result.realGrowthMovement)<=1,"actual layout drift must still be corrected");
  } finally {await browser.close()}
})().catch(error=>{console.error(error.message);process.exitCode=1});
