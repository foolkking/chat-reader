import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

// Actual Reader, annotation workspace, Markdown and highlight DOM. Only source,
// account and HTTP persistence are synthetic; no personal account is accessed.
export async function annotationReadingCases({browser,expect,results,errors,out,bundle,styles,html,katexRoot,setCurrent}) {
  for(const width of [1440,800,375]) for(const theme of ["light","dark"]) {
    const zh=width===375, page=await browser.newPage({viewport:{width,height:900},hasTouch:zh});setCurrent(page);
    page.on("pageerror",error=>errors.push(error.stack??error.message));
    const stamp="2026-12-09T00:00:00Z", base={conversation_id:"synthetic",message_id:"m0",message_version_id:"v0",
      annotation_type:"highlight",color:"yellow",start_block_index:0,start_offset:0,end_block_index:0,end_offset:16,
      quote:"Synthetic prompt",prefix:"",suffix:" 0",comment_markdown:"**Saved observation**\n\nKeep this comment readable.",
      anchor_status:"valid",revision:1,is_deleted:false,conflict_of_id:null,metadata:{message_role:"user",message_order_key:"000001",message_role_number:1},created_at:stamp,updated_at:stamp};
    const records=[{...base,id:"ann-first"},{...base,id:"ann-next",message_id:"m2",message_version_id:"v2",suffix:" 2",comment_markdown:"A separate observation",metadata:{...base.metadata,message_role_number:2}},
      {...base,id:"ann-long",message_id:"m1",message_version_id:"v1",color:"green",
      quote:("Long saved excerpt with newlines.\n").repeat(24)+"LAST QUOTE LINE",comment_markdown:"Second comment",anchor_status:"needs_review"}];
    if(width===1440&&theme==="light")writeFileSync(join(out,"annotation-fixture.json"),JSON.stringify(records));
    const calls={annotations:0,notebook:0,writes:0};let failWrite=false;
    await page.addInitScript(({zh,theme})=>{window.fixtureKind="short";window.gateLocale=zh?"zh-CN":"en-US";window.gateTheme=theme;
      document.addEventListener("DOMContentLoaded",()=>document.documentElement.dataset.theme=theme);},{zh,theme});
    await page.route("https://reader.synthetic/**",async route=>{
      const p=new URL(route.request().url()).pathname,method=route.request().method();
      if(p.startsWith("/api/")) {
        let value=[];
        if(p.endsWith("/annotations")){calls.annotations++;value=records;
          if(method==="POST") {value={...base,...route.request().postDataJSON()};records.push(value);}
        }
        else if(p.includes("/annotations/")){calls.writes++;
          if(failWrite)return route.fulfill({status:503,json:{detail:"Synthetic unavailable"}});
          const row=records.find(r=>p.endsWith(r.id));Object.assign(row,route.request().postDataJSON(),{revision:row.revision+1});value=row;
        } else if(p.endsWith("/notebook")){calls.notebook++;value={id:"notes",conversation_id:"synthetic",title:"Notes",blocks:[],revision:1,is_conflict:false,created_at:stamp,updated_at:stamp};}
        else if(p.endsWith("/reading-position"))value={position:null};
        return route.fulfill({json:value});
      }
      if(p.startsWith("/katex/"))return route.fulfill({body:readFileSync(join(katexRoot,p.slice(7))),contentType:p.endsWith(".css")?"text/css":"font/woff2"});
      return route.fulfill({body:p==="/bundle.js"?bundle:p==="/style.css"?styles:html,contentType:p==="/bundle.js"?"text/javascript":p==="/style.css"?"text/css":"text/html"});
    });
    await page.goto("https://reader.synthetic/");
    const body=page.locator('article[data-message-id="m0"] [data-block-index="0"]').first();await expect(body).toBeVisible();
    await page.waitForTimeout(200);await page.screenshot({path:join(out,`annotation-${width}-${theme}-initial.png`)});
    await expect.poll(()=>page.evaluate(()=>CSS.highlights.get("annotation-highlight-yellow")?.size??0)).toBeGreaterThan(0);
    assert.equal(calls.notebook,0,"Reading highlights must not fetch the notebook while closed");
    const clickMark=async(target=body)=>{const hit=await target.evaluate(el=>{const node=document.createTreeWalker(el,NodeFilter.SHOW_TEXT).nextNode();const range=document.createRange();range.setStart(node,1);range.setEnd(node,6);const r=range.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2};});
      if(zh)await page.touchscreen.tap(hit.x,hit.y);else await page.mouse.click(hit.x,hit.y);};
    await clickMark();
    if(process.env.READER_ANNOTATIONS_UNIFIED_BASELINE==="1") {
      await expect(page.getByRole("dialog",{name:zh?"批注":"Annotations",exact:true})).toBeVisible();
      await expect(page.getByRole("dialog",{name:zh?"批注预览":"Annotation preview",exact:true})).toHaveCount(0);
    }
    const panel=page.getByRole("dialog",{name:zh?"批注":"Annotations",exact:true});await expect(panel).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(1);await expect(panel).toHaveAttribute("data-annotation-view","detail");
    await expect(panel.locator("strong")).toHaveText("Saved observation");
    await expect(panel.getByRole("textbox",{name:zh?"搜索批注":"Search annotations",exact:true})).toHaveCount(0);
    await expect(panel.getByRole("combobox",{name:zh?"批注导出范围":"Annotation export scope",exact:true})).not.toBeVisible();
    const box=await panel.boundingBox();assert.ok(box.x>=0&&box.y>=0&&box.x+box.width<=width+1&&box.y+box.height<=901);
    assert.ok(box.height<500,"A short annotation must not occupy the old full-height workspace");
    await page.screenshot({path:join(out,`annotation-${width}-${theme}-detail.png`)});
    await clickMark(page.locator('article[data-message-id="m2"] [data-block-index="0"]').first());
    await expect(panel.locator("#annotation-ann-next")).toBeVisible();await expect(panel.locator("#annotation-ann-first")).toHaveCount(0);
    await clickMark();await expect(panel.locator("#annotation-ann-first")).toBeVisible();await expect(page.getByRole("dialog")).toHaveCount(1);
    const card=panel.locator("#annotation-ann-first"),input=card.getByRole("textbox",{name:zh?"评论":"Comment",exact:true});
    await card.getByRole("button",{name:zh?"编辑评论":"Edit comment",exact:true}).click();
    await expect(input).toBeVisible();await expect(input).toBeFocused();
    await input.fill("Retained **draft**");failWrite=true;
    await card.getByRole("button",{name:zh?"保存评论":"Save comment",exact:true}).click();
    await expect(card.getByRole("alert")).toBeVisible();await expect(input).toHaveValue("Retained **draft**");
    await page.screenshot({path:join(out,`annotation-${width}-${theme}-edit-recovery.png`)});
    await card.getByRole("button",{name:zh?"收起编辑":"Close editor",exact:true}).click();
    await expect(card.getByText(zh?"草稿保留中":"Draft retained",{exact:true})).toBeVisible();
    await card.getByRole("button",{name:zh?"编辑评论":"Edit comment",exact:true}).click();
    await expect(input).toHaveValue("Retained **draft**");
    failWrite=false;await card.getByRole("button",{name:zh?"重试保存评论":"Retry saving comment",exact:true}).click();
    await expect.poll(()=>records[0].comment_markdown).toBe("Retained **draft**");
    assert.equal(calls.writes,2,"One explicit failed save and one retry; opening/closing never submits a comment");
    await card.getByRole("button",{name:zh?"收起编辑":"Close editor",exact:true}).click();
    await expect(card.locator("[data-annotation-comment] strong")).toHaveText("draft");
    await card.locator("summary").first().click();
    await expect(card.getByRole("combobox",{name:zh?"批注样式":"Annotation style",exact:true})).toBeVisible();
    await expect(card.getByRole("button",{name:zh?"删除批注":"Delete annotation",exact:true})).toBeVisible();
    assert.equal(await panel.evaluate(el=>el.scrollWidth>el.clientWidth),false,"Expanded actions fit the same workspace");
    await page.screenshot({path:join(out,`annotation-${width}-${theme}-actions.png`)});
    await card.locator("summary").first().click();
    await panel.getByRole("button",{name:zh?"全部批注":"All annotations",exact:true}).click();
    await expect(panel).toHaveAttribute("data-annotation-view","list");
    const firstTop=(await card.boundingBox()).y-(await panel.boundingBox()).y;
    assert.ok(firstTop<180,"Default controls must leave the first annotation near the top, not below export/help/filter forms");
    await expect(panel.getByRole("combobox",{name:zh?"批注导出范围":"Annotation export scope",exact:true})).not.toBeVisible();
    await page.screenshot({path:join(out,`annotation-${width}-${theme}-list.png`)});
    const search=panel.getByRole("textbox",{name:zh?"搜索批注":"Search annotations",exact:true});
    await panel.getByRole("button",{name:zh?"筛选批注":"Filter annotations",exact:true}).click();
    await panel.getByRole("combobox",{name:zh?"锚点状态":"Anchor status",exact:true}).selectOption("needs_review");
    await panel.getByRole("button",{name:zh?"筛选批注":"Filter annotations",exact:true}).click();
    await expect(panel.getByRole("button",{name:zh?"清除筛选":"Clear filters",exact:true})).toBeVisible();
    await search.fill("Not present anywhere");
    await expect(panel.getByText(zh?"没有符合筛选的批注":"No annotations match these filters",{exact:true})).toBeVisible();
    await search.fill("Second");
    const long=panel.locator("#annotation-ann-long");
    await expect(long.getByRole("button",{name:zh?"展开摘录":"Show full quote",exact:true})).toBeVisible();
    await long.getByRole("button",{name:zh?"展开摘录":"Show full quote",exact:true}).click();
    await expect(long.locator("blockquote").first()).toContainText("LAST QUOTE LINE");
    await expect(long.getByText(zh?"原文需要检查":"Source needs review",{exact:true})).toBeVisible();
    const scroll=panel.locator("[data-annotation-content]");await scroll.evaluate(el=>el.scrollTop=100);
    const oldScroll=await scroll.evaluate(el=>el.scrollTop);assert.ok(oldScroll>0);
    if(zh){await search.focus();await page.keyboard.press("Escape");await expect(panel).toHaveCount(0);}
    await clickMark();
    await expect(panel).toHaveAttribute("data-annotation-view","detail");await expect(card).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(1);
    await panel.getByRole("button",{name:zh?"全部批注":"All annotations",exact:true}).click();
    await expect(search).toHaveValue("Second");await expect(search).toBeFocused();
    await expect(panel.getByRole("combobox",{name:zh?"锚点状态":"Anchor status",exact:true,includeHidden:true})).toHaveValue("needs_review");
    await expect(long.getByRole("button",{name:zh?"收起摘录":"Collapse quote",exact:true})).toBeVisible();
    await expect.poll(()=>scroll.evaluate(el=>el.scrollTop)).toBe(oldScroll);
    await panel.getByRole("button",{name:zh?"清除筛选":"Clear filters",exact:true}).click();
    await long.getByRole("button",{name:zh?"收起摘录":"Collapse quote",exact:true}).click();
    await panel.getByRole("button",{name:zh?"批注选项":"Annotation options",exact:true}).click();
    await panel.getByRole("button",{name:zh?"导出批注…":"Export annotations…",exact:true}).click();
    await expect(panel.getByRole("combobox",{name:zh?"批注导出范围":"Annotation export scope",exact:true})).toBeVisible();
    await panel.getByRole("button",{name:zh?"批注选项":"Annotation options",exact:true}).click();
    await panel.getByRole("button",{name:zh?"管理":"Manage",exact:true}).click();
    await panel.getByRole("button",{name:zh?"全选当前结果":"Select visible",exact:true}).click();
    await expect(panel.getByText(zh?"已选 3 项":"3 selected",{exact:true})).toBeVisible();
    await panel.getByRole("button",{name:zh?"完成":"Done",exact:true}).click();
    await panel.locator('[data-annotation-tab="bookmarks"]').click();
    await expect(panel.getByText(zh?"暂无书签，可从正文保存阅读位置。":"No bookmarks yet. Save a reading position in the document.",{exact:true})).toBeVisible();
    await panel.locator('[data-annotation-tab="notebook"]').click();
    await expect(panel.getByRole("button",{name:zh?"批注选项":"Annotation options",exact:true})).toBeVisible();
    await panel.locator('[data-annotation-tab="all"]').click();
    await panel.getByRole("button",{name:zh?"展开批注阅读":"Expand annotation reading",exact:true}).click();
    await expect(panel).toHaveAttribute("data-annotation-mode","expanded");
    await expect(panel.getByRole("button",{name:zh?"逐条回顾":"Review one by one",exact:true})).toBeVisible();
    await panel.getByRole("button",{name:zh?"退出展开阅读":"Exit expanded reading",exact:true}).click();
    if(width===1440) {
      await page.setViewportSize({width:900,height:700});
      await expect.poll(async()=>{const r=await panel.boundingBox();return r.x>=0&&r.y>=0&&r.x+r.width<=901&&r.y+r.height<=701;}).toBe(true);
      await page.setViewportSize({width,height:900});
      await panel.getByRole("button",{name:"Annotation options",exact:true}).click();
      await panel.getByRole("button",{name:"Reset position",exact:true}).click();
    }
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    await page.screenshot({path:join(out,`annotation-${width}-${theme}-workspace.png`)});
    if(width===1440) {
      // Re-selecting the same mark while its list is already open must
      // transfer focus, not require a changed annotation ID to do so.
      await body.focus();await clickMark();await expect(card).toBeFocused();
      await page.keyboard.press("Escape");await expect(panel).toHaveCount(0);await expect(body).toBeFocused();
    } else {await panel.getByRole("button",{name:zh?"关闭":"Close",exact:true}).click();await expect(panel).toHaveCount(0);}
    await clickMark();await expect(card).toBeVisible();await page.keyboard.press("Escape");await expect(panel).toHaveCount(0);
    await expect(body).toBeFocused();
    // Keep the actual selection/create path, not a test-injected annotation.
    await body.evaluate(el=>{const node=document.createTreeWalker(el,NodeFilter.SHOW_TEXT).nextNode(),range=document.createRange();range.setStart(node,10);range.setEnd(node,16);const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);document.dispatchEvent(new Event("selectionchange"));});
    const create=page.getByRole("toolbar",{name:"Create annotation",exact:true});await expect(create).toBeVisible();
    await create.getByRole("button",{name:zh?"创建高亮，蓝色":"Create Highlight Blue",exact:true}).click();
    await expect.poll(()=>records.length).toBe(4);
    await expect(panel).toHaveAttribute("data-annotation-view","detail");
    await expect(panel.locator(`article[id="annotation-${records[3].id}"] blockquote`).first()).toHaveText("prompt");
    await expect(create).toHaveCount(0);
    results.push({annotationReading:true,width,theme,closedHighlights:true,oneSurface:true,detailHeight:box.height,firstListItemTop:firstTop,
      editFocus:true,draftRetry:true,creation:true,switchSelected:true,longQuote:true,anchorWarning:true,filtersAndScrollPreserved:true,managementAndExportReachable:true,expandedReading:true,focusRestored:true,calls});
    await page.close();
  }
}
