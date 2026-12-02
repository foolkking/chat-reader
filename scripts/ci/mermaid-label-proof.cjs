// Exercise the real Reader layout module and standalone image, without an account.
// Run from the repo root: node scripts/ci/mermaid-label-proof.cjs <task evidence dir>
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process'),req=require('node:module').createRequire(path.resolve('apps/web/package.json'));
const ts=req('typescript'),{chromium}=req('@playwright/test'),out=process.argv[2];if(!out)throw Error('Evidence directory required');
const file='apps/web/features/conversations/mermaid-layout.ts';
const read=mode=>mode==='before'?execFileSync('git',['show',`fed75bfa2020126da06e69ef64fb7586328f533d:${file}`],{encoding:'utf8'}):fs.readFileSync(file,'utf8');
const fixture='flowchart TB\n A[当前观测 o + 当前技能 k + 末字甲] -->|结果请求 z · 末字乙| B[本次 P1：结果协调决策末字丙]\n C["`**Benchmark**：任务与真实评价末字丁`"] -.共同任务协议、实际执行标签末字戊.-> B\n B --> D[真实动作 → 实际结果 → 连续反馈末字己]';
(async()=>{fs.mkdirSync(out,{recursive:true});const browser=await chromium.launch({channel:'chrome'});try{
const metrics=[];for(const mode of ['before','after'])for(const width of [375,1024])for(const theme of ['dark','light']){
const page=await browser.newPage({viewport:{width,height:620}});
await page.setContent(`<style>body{margin:0;background:${theme==='dark'?'#202120':'white'}}body .nodeLabel,body .edgeLabel{letter-spacing:-2px}img{display:block;max-width:100%}</style><main></main>`);
await page.addScriptTag({path:path.join(path.dirname(req.resolve('mermaid')),'mermaid.min.js')});
const src=read(mode).replace(/import\s*\{\s*authenticationGeneration,[\s\S]*?from "[^"\n]+offline-access";/,'const authenticationGeneration=()=>1,AUTH_GENERATION_CHANGED_EVENT="auth-change";').replace('(await import("mermaid")).default','window.mermaid').replace('export function requestDiagram','function requestDiagram');
const js=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText.replace(/export\s*\{\s*\};?/,'');
await page.addScriptTag({content:`(()=>{${js};window.plot=requestDiagram;})();`});
const result=await page.evaluate(async({fixture,theme})=>{
 const draw=()=>new Promise(ok=>window.plot(fixture,theme,ok)); const res=await draw();if(res.error)throw Error(res.error);
 const {drawing}=res,img=new Image();img.src=drawing.uri;await img.decode();document.querySelector('main').append(img);
 // Inspect detached XML in an isolated synthetic frame. The product never injects SVG markup.
 const frame=document.createElement('iframe');document.body.append(frame);const doc=frame.contentDocument,svg=doc.importNode(new DOMParser().parseFromString(decodeURIComponent(drawing.uri.split(',').slice(1).join(',')),'image/svg+xml').documentElement,true);doc.body.append(svg);
 const labels=[],nodes=svg.querySelectorAll('g.node,g.edgeLabel');for(const node of nodes){const fo=node.querySelector('foreignObject'),t=node.querySelector('text');const text=(fo||t)?.textContent?.trim();if(!text)continue;
 let box,last;if(fo){const walk=doc.createTreeWalker(fo,NodeFilter.SHOW_TEXT);let leaf;while(walk.nextNode())if(walk.currentNode.textContent.trim())leaf=walk.currentNode;if(!leaf)continue;const r=doc.createRange();r.setStart(leaf,leaf.length-1);r.setEnd(leaf,leaf.length);last=r.getBoundingClientRect();box=fo.getBoundingClientRect();}
 else {const i=t.getNumberOfChars()-1;if(i<0)continue;const extent=t.getExtentOfChar(i),m=t.getScreenCTM(),right=new DOMPoint(extent.x+extent.width,extent.y).matrixTransform(m),bottom=new DOMPoint(extent.x,extent.y+extent.height).matrixTransform(m);last={right:right.x,bottom:bottom.y};box=(node.querySelector(':scope > rect,:scope > polygon,:scope > path')||svg).getBoundingClientRect();}
 labels.push({tail:text.slice(-1),html:!!fo,right:+(last.right-box.right).toFixed(2),bottom:+(last.bottom-box.bottom).toFixed(2)});}
 frame.remove();return {labels,width:img.naturalWidth,height:img.naturalHeight,cached:(await draw()).drawing.uri===drawing.uri};},{fixture,theme});
 assert.deepEqual(result.labels.map(x=>x.tail).sort(),[...'甲乙丙丁戊己'].sort());assert(result.cached);
 if(mode==='before')assert(result.labels.some(x=>x.right>3||x.bottom>3));else assert(result.labels.every(x=>!x.html&&x.right<=2&&x.bottom<=2),JSON.stringify(result.labels));
 await page.locator('main').screenshot({path:path.join(out,`${mode}-${width}-${theme}.png`)});metrics.push({mode,width,theme,...result});await page.close();}
 fs.writeFileSync(path.join(out,'label-geometry.json'),JSON.stringify({browser:browser.version(),metrics},null,2)+'\n');console.log(`${metrics.length} runs: six end glyphs, final-image geometry and cache verified`);
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1});
