// Real product components, synthetic adapters/transport. This verifies layout
// and interactions, not a full running API/worker/Next deployment.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const web = join(root, "apps/web"), require = createRequire(join(web, "package.json"));
const temp = resolve(process.env.RUNNER_TEMP ?? process.env.TEMP ?? "");
if (process.platform === "win32") assert.match(temp.replaceAll("\\", "/").toLowerCase(), /^(?:c:\/users\/86182\/desktop\/wkkk|e:\/chat-reader-temp)\/[^/]+/);
else assert.ok(process.env.RUNNER_TEMP || process.env.TEMP);
const out = join(temp, "navigation-import-layout-browser");
mkdirSync(out, { recursive: true });
const modulePath = path => JSON.stringify(join(web, path).replaceAll("\\", "/"));
writeFileSync(join(out, "loader.cjs"), `const ts=require(${JSON.stringify(require.resolve("typescript"))});module.exports=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX}}).outputText;`);
const adapter = join(out, "adapters.tsx");
writeFileSync(adapter, `
import React,{useSyncExternalStore} from "react";
const subscribe=callback=>{window.addEventListener("preferences",callback);return()=>window.removeEventListener("preferences",callback)};
const publish=()=>{window.preferenceVersion=(window.preferenceVersion??0)+1;window.dispatchEvent(new Event("preferences"));};
export const recommendedNavigation={all:{mode:"content_updated",direction:"desc"},project_default:{mode:"imported",direction:"desc"},unclassified:{mode:"imported",direction:"desc"},blocks:"projects_first"};
export function usePreferences(){
 useSyncExternalStore(subscribe,()=>window.preferenceVersion??0,()=>0);
 window.fixtureNavigation??=structuredClone(recommendedNavigation);
 return {resolvedLocale:window.fixtureLocale,navigationSort:window.fixtureNavigation,projectSortMode:window.projectMode??"custom",projectSortDirection:"asc",
 setNavigationSort:async next=>{window.fixtureNavigation=next;publish()},
 setProjectSort:async mode=>{window.projectMode=mode;publish()}};
}
export const authenticationGeneration=()=>1;
export const AUTH_GENERATION_CHANGED_EVENT="synthetic-auth-generation";
export const getCurrentOfflineRuntimeUserId=()=>"synthetic-layout";
const workspace={embedded:true,openMobileSidebar:()=>{}};
export const useWorkspaceShell=()=>workspace;
export const useSearchParams=()=>new URLSearchParams(location.search);
export const useRouter=()=>({push:href=>{window.fixtureDestination=href}});
export const ProjectSidebar=()=>null;
export const MobileSidebarTrigger=()=>null;
export const getUserFeatureEntries=async(collection)=>{
 if(location.pathname==="/search-page"&&collection==="saved-search")
  await new Promise((resolve,reject)=>{window.releaseSavedSearches=resolve;window.failSavedSearches=()=>reject(Error("Synthetic saved-search read failed"))});
 return [];
};
export const archiveConversation=async id=>{
 if(!window.allowArchive)throw Error("Unexpected archive");
 window.archivedIds.push(id);
 return new Promise(resolve=>{window.releaseArchive=resolve;});
};
export const saveUserFeatureEntry=async()=>{throw Error("Unexpected saved-search write")};
export const deleteUserFeatureEntry=async()=>{throw Error("Unexpected saved-search delete")};
export const useInteractionDialog=()=>({confirm:async()=>true});
export const useImportDialog=()=>({openImportDialog:args=>{window.openedImport=args}});
export class ApiRequestError extends Error {}
export const getUnfinishedImports=async()=>structuredClone(window.batches);
export const getImportSourcePreview=async()=>{window.previewReads=(window.previewReads??0)+1;return window.preview};
export const getAdaptiveImportSession=async()=>window.session;
export const cancelAdaptiveImportSession=async()=>{};
export const cancelTask=async()=>{};
export const retryTask=async()=>{};
export const getProjects=async({sort})=>{
 if(location.pathname!=="/project-press")return [];
 if(window.holdSortedIndex&&sort==="recent_read")await new Promise(resolve=>{window.releaseSortedIndex=resolve});
 return [{id:"synthetic-scope",sort_revision:1,conversation_sort:null}];
};
export const getConversationOrder=async()=>({initialized:true,version:"synthetic-order",count:2});
export const changeConversationOrder=async value=>{window.orderWrite=value};
export const updateProject=async(id,patch)=>{window.projectWrites??=[];window.projectWrites.push({id,...patch});
 return {id,sort_revision:2,conversation_sort:patch.conversation_sort}};
export function hydrateProjectOrdering(){window.holdSortedIndex=true;window.projectMode="recent_read";publish()}
export const searchConversations=async(options={})=>{
 if(location.pathname!=="/search-page")return {items:window.hits,has_more:false};
 const offset=options.offset??0;window.searchOffsets??=[];window.searchOffsets.push(offset);
 if(offset===1)await new Promise(resolve=>{window.releaseSearchPage=resolve});
 const rows=window.searchItems.map((item,i)=>({...item,document_type:i?"annotation":"message",hit_count:1}));
 return {query:options.q,items:rows.slice(offset,offset+1),total:2,limit:1,offset,
  ...(new URLSearchParams(location.search).get("continuation")==="legacy"?{}:{has_more:offset<1})};
};
const forbidden=()=>{throw Error("Unexpected import mutation")};
export const rebuildAdaptiveImportPreview=async(id,updatedAt)=>{
 if(!window.rebuildCalls)return forbidden();
 window.rebuildCalls.push([id,updatedAt]);
 await new Promise(resolve=>{window.releaseRebuild=resolve});
 return {...window.session,state:"ANALYZING",status:"analyzing",phase:"queued",allowed_actions:["stop_retain"]};
};
export const excludeAdaptiveImportGroup=forbidden,getAdaptiveImportArchive=forbidden,reanalyzeAdaptiveImportSession=forbidden,
replaceAdaptiveImportArtifact=forbidden,resolveAdaptiveImportGroups=forbidden,
selectAdaptiveFamilyProfile=forbidden,updateAdaptiveImportArchive=forbidden,checkAdaptiveFamilyHealth=forbidden;
export const MappingWorkspace=()=>{throw Error("Unexpected mapping workspace")};
export const FormatConversionDialog=()=>null;
export default function Link({href,children,...props}){return <a href={href} {...props}>{children}</a>}
`);
writeFileSync(join(out, "entry.tsx"), `
import React from "react";
import {createRoot} from "react-dom/client";
import {QueryClient,QueryClientProvider,useQuery} from "@tanstack/react-query";
import {ConversationSortMenu} from ${modulePath("components/sort-menu.tsx")};
import {getProjects,hydrateProjectOrdering,usePreferences} from ${JSON.stringify(adapter.replaceAll("\\", "/"))};
import {NavigationSortSettings} from ${modulePath("components/navigation-sort-settings.tsx")};
import {ImportBatchManager} from ${modulePath("features/import/import-batch-manager.tsx")};
import {ImportSourcePreview} from ${modulePath("features/import/import-source-preview.tsx")};
import {AdaptiveImportWorkspace} from ${modulePath("features/import/adaptive-import-workspace.tsx")};
import {SearchResults} from ${modulePath("features/search/search-results.tsx")};
import {SearchPage} from ${modulePath("features/search/search-page.tsx")};
const client=new QueryClient({defaultOptions:{queries:{retry:false}}});
window.refreshBatches=()=>client.invalidateQueries({queryKey:["unfinished-imports"]});
function ProjectPress(){const p=usePreferences();
 useQuery({queryKey:["projects",p.projectSortMode,p.projectSortDirection],queryFn:()=>getProjects({sort:p.projectSortMode})});
 window.hydrateProjectOrdering=hydrateProjectOrdering;
 return <ConversationSortMenu scope="project:synthetic-scope" compact hideCustomDirection/>;}
function Fixture(){const zh=window.fixtureLocale==="zh-CN";const section=location.pathname.slice(1);
if(section==="search-page")return <main className="flex h-screen min-h-0 flex-col bg-page text-primary"><SearchPage/></main>;
return <main className="mx-auto max-w-3xl space-y-5 bg-page p-4 text-primary sm:p-6">
<header className="border-b border-ui pb-4"><h1 className="text-lg font-semibold">{zh?"对话资料库":"Conversation library"}</h1></header>
{section==="project-press"?<ProjectPress/>:section==="sorting"?<div data-sidebar-settings-scroll className="max-h-[32rem] max-w-72 overflow-y-auto"><NavigationSortSettings/></div>:section==="imports"?<ImportBatchManager/>:section==="overview"||section.startsWith("invalid")?
<AdaptiveImportWorkspace session={window.session} onSession={next=>{window.appliedSession=next}} onBack={()=>{}} onImport={()=>{window.importClicked=true}} importing={false} error={null}/>:
section==="preview"?
<section><h2 className="break-words text-sm font-semibold">{window.group.files[0].filename}</h2><ImportSourcePreview session={window.session} group={window.group} showSourceName={false}/></section>:
<SearchResults items={window.searchItems} query="排序" selectedConversationIds={new Set()} onConversationSelectionChange={id=>{window.selectedId=id}}/>}
</main>}
createRoot(document.getElementById("root")).render(<QueryClientProvider client={client}><Fixture/></QueryClientProvider>);
`);
const webpack = require("next/dist/compiled/webpack/webpack").webpack;
await new Promise((yes, no) => webpack({
  mode: "production", context: root, entry: join(out, "entry.tsx"), output: { path: out, filename: "bundle.js" },
  optimization: { minimize: false }, resolve: {
    extensions: [".tsx", ".ts", ".js"], modules: ["node_modules", join(web, "node_modules"), join(root, "node_modules")],
    alias: { "react$": require.resolve("react"), "react/jsx-runtime$": require.resolve("react/jsx-runtime"), "react-dom/client$": require.resolve("react-dom/client") },
  }, plugins: [
    new webpack.ProvidePlugin({ process: require.resolve("next/dist/build/polyfills/process") }),
    new webpack.NormalModuleReplacementPlugin(/(?:preferences-provider|interaction-dialog-provider|import-dialog-provider|workspace-shell|project-sidebar|auth-client|offline-access|\/lib\/api|next\/link|next\/navigation|mapping-workspace|format-conversion-guide)$/, resource => { resource.request = adapter; }),
  ], module: { rules: [{ test: /\.tsx?$/, exclude: /node_modules/, use: join(out, "loader.cjs") }] },
}, (error, stats) => error || stats.hasErrors() ? no(error ?? Error(stats.toString({ all: false, errors: true }))) : yes()));
const css = await require("postcss")([require("tailwindcss")({ content: [join(web, "components/*.tsx"), join(web, "features/import/*.tsx"), join(web, "features/search/*.tsx"), join(out, "entry.tsx")] })])
  .process(readFileSync(join(web, "app/globals.css"), "utf8"), { from: join(web, "app/globals.css") });
const bundle = readFileSync(join(out, "bundle.js"));
const html = '<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><body><div id="root"></div><script src="/bundle.js"></script></body></html>';
const { chromium, expect } = require("@playwright/test");
const browser = await chromium.launch({ headless: true, channel: process.env.PLAYWRIGHT_USE_BUNDLED_CHROMIUM === "1" ? "chromium" : "chrome" });
const results = [], errors = [];
try {
  for (const width of [375, 1440]) for (const locale of ["zh-CN", "en-US"]) {
    const page = await browser.newPage({ viewport: { width, height: 1000 }, hasTouch: true });
    page.on("pageerror", error => errors.push(error.message));
    await page.addInitScript(locale => {
      window.fixtureLocale = locale;
      window.session = { import_id: "batch-B", updated_at: "2026-11-17T00:00:00Z", state: "READY",
        group_count: 1, family_count: 1, conversation_count: 1, message_count: 2, can_import: true, draft_status: "ready",
        archives: [], allowed_actions: ["rebuild_preview"] };
      window.group = { id: "group-B", family_id: "family-B", artifact_ids: ["source-B"],
        files: [{ filename: "本次课程资料/排序与检索说明.md" }] };
      window.session.groups = [window.group];
      window.session.families = [{ id: "family-B", group_ids: ["group-B"], group_count: 1,
        display_name: "旧文件 A 的格式", source_mode: "MARKDOWN", handling_class: "SUPPORTED",
        resolution_status: "EXACT_MATCH", matched_revision_id: "format-revision", diagnostics: [], match_evidence: {} }];
      window.preview = { import_id: "batch-B", group_id: "group-B", family_id: "family-B",
        sources: [{ artifact_id: "source-B" }], conversation_count: 1,
        preview: { title: "本次课程：排序与检索", messages: [
          { role: "user", content: "项目内对话如何保持稳定的排序？" },
          { role: "assistant", content: "导入时间和最近阅读分别展示；手动顺序单独保留。" }] } };
      window.batches = { total: 2, has_more: false, items: [
        { import_id: "batch-B", title: "本次课程资料.zip", state: "READY", source_available: true, draft_status: "ready",
          updated_at: "2026-11-17T00:00:00Z", created_at: "2026-11-16T23:50:00Z", target_project_name: "课程归档",
          allowed_actions: ["discard"] },
        { import_id: "batch-old", title: "上周研讨记录及补充资料.zip", state: "FAILED", source_available: true, draft_status: "expired",
          updated_at: "2026-11-16T00:00:00Z", created_at: "2026-11-15T00:00:00Z", target_project_name: null,
          error_message: "来源已保留，请重建预览后继续。", allowed_actions: ["rebuild_preview", "discard"] }] };
      const recovery = new URLSearchParams(location.search).get("failed");
      if (recovery) {
        window.rebuildCalls = [];
        Object.assign(window.session, window.batches.items[1], {
          status: "failed", phase: "failed", can_import: false, source_status: "available",
        });
        if (recovery === "missing") window.session.draft_status = "missing";
        if (recovery === "denied") window.session.allowed_actions = ["discard"];
        if (recovery === "unversioned") delete window.session.updated_at;
        if (recovery === "no-source") window.session.source_status = "missing";
        if (recovery === "source-expired") window.session.phase = "source_expired";
      }
      const first = { document_id: "document-B", document_type: "message", conversation_id: "conversation-B",
        conversation_title: "项目排序与阅读笔记", project_name: "课程归档", conversation_status: "active",
        snippet: "目录按导入时间排序，最近阅读不会改变手动整理的位置。", message_id: "message-B", role: "assistant",
        occurrence_count: 1, hit_count: 3 };
      window.searchItems = [first, { ...first, document_id: "document-C", conversation_id: "conversation-C",
        conversation_title: "相同正文也应可发现", project_name: null, hit_count: 1 }];
      window.hits = [first, { ...first, document_id: "hit-2", snippet: "第二条排序命中", message_id: "message-2" },
        { ...first, document_id: "hit-3", snippet: "第三条排序命中", message_id: "message-3" }];
      if (location.pathname.startsWith("/invalid")) {
        window.session.state = "BLOCKED"; window.session.can_import = false;
        window.session.allowed_actions = [];
        window.group.files = [{ artifact_id: "source-B", filename: "synthetic-invalid.json", extension: ".json", byte_size: 120 }];
        window.group.diagnostics = [];
        const family = window.session.families[0];
        Object.assign(family, { display_name: "Unknown JSON", handling_class: "NOT_MAPPABLE", source_mode: "JSON",
          matched_revision_id: null, resolution_status: "INVALID", handling_reason: { title: "Cannot parse JSON",
            detail: "Field mapping cannot fix syntax or encoding errors." } });
        if (location.pathname === "/invalid-multiple") window.group.files.push({
          artifact_id: "source-C", filename: "synthetic-second.json", extension: ".json", byte_size: 150 });
      }
    }, locale);
    await page.route("https://layout.synthetic/**", route => {
      const path = new URL(route.request().url()).pathname;
      return route.fulfill({ contentType: path === "/bundle.js" ? "text/javascript" : path === "/style.css" ? "text/css" : "text/html",
        body: path === "/bundle.js" ? bundle : path === "/style.css" ? css.css : html });
    });
    // The first screen can accept a pointer-down using defaults before the
    // account's project *index* sort arrives. Hold its new list read across
    // pointer-up: the project itself, its permissions and sort did not change.
    await page.goto("https://layout.synthetic/project-press");
    const projectTrigger = page.getByTestId("sort-menu-trigger");
    await expect(projectTrigger).toBeEnabled();
    const press = await projectTrigger.boundingBox();
    await page.mouse.move(press.x + press.width / 2, press.y + press.height / 2);
    await page.mouse.down();
    await page.evaluate(() => window.hydrateProjectOrdering());
    await page.waitForFunction(() => typeof window.releaseSortedIndex === "function");
    await page.mouse.up();
    assert.equal(await projectTrigger.getAttribute("aria-expanded"), "true",
      "Changing the catalog sort during a native press must not swallow its click");
    assert.deepEqual(await page.evaluate(() => window.projectWrites ?? []), []);
    await page.evaluate(() => window.releaseSortedIndex());
    await page.getByRole("menuitem", { name: locale === "zh-CN" ? "手动顺序" : "Manual order", exact: true }).click();
    await expect(projectTrigger).toHaveAttribute("aria-expanded", "false");
    assert.deepEqual(await page.evaluate(() => window.projectWrites), [{
      id: "synthetic-scope", conversation_sort: { mode: "custom", direction: "asc" }, expected_sort_revision: 1,
    }]);
    results.push({ width, locale, section: "project-sort-native-press-during-index-refresh", pass: true });
    for(const continuation of ["explicit","legacy"]) {
      await page.goto(`https://layout.synthetic/search-page?q=排序&continuation=${continuation}`);
      const first=page.locator('a[data-search-index="0"]');
      await expect(first).toBeVisible();
      await expect(page.getByRole("button",{name:/连续阅读|Read \d+ loaded results/})).toHaveCount(0);
      const input=page.getByRole("textbox",{name:locale==="zh-CN"?"搜索":"Search",exact:true});
      await input.focus();await input.press("ArrowDown");
      const destination=await first.getAttribute("href");
      await page.getByRole("button",{name:locale==="zh-CN"?"加载更多":"Load more",exact:true}).click();
      await page.waitForFunction(()=>typeof window.releaseSearchPage==="function");
      await page.waitForFunction(()=>typeof window.releaseSavedSearches==="function");
      const before=await first.boundingBox(), point={x:before.x+before.width/2,y:before.y+before.height-4};
      await page.mouse.move(point.x,point.y);
      await page.screenshot({path:join(out,`search-page-before-${width}-${locale}-${continuation}.png`)});
      await page.evaluate(()=>window.releaseSearchPage());
      await expect(page.locator("a[data-search-index]")).toHaveCount(2);
      if(continuation==="explicit"){
        await page.evaluate(()=>window.failSavedSearches());
        const retry=page.getByRole("button",{name:locale==="zh-CN"?"重试读取已保存的搜索":"Retry loading saved searches"});
        await expect(retry).toBeVisible();
        const failedBox=await first.boundingBox();
        assert.ok(Math.abs(failedBox.y-before.y)<=1,"A collapsed background failure must not move the hit");
        await page.evaluate(()=>{delete window.releaseSavedSearches;});
        await retry.click();
        await page.waitForFunction(()=>typeof window.releaseSavedSearches==="function");
        await page.mouse.move(point.x,point.y);
      }
      await page.evaluate(()=>window.releaseSavedSearches());
      await expect(page.getByRole("button",{name:locale==="zh-CN"?"保存当前搜索":"Save current search",exact:true})).toBeEnabled();
      const after=await first.boundingBox(), drift=Math.abs(after.y-before.y);
      await page.screenshot({path:join(out,`search-page-after-${width}-${locale}-${continuation}.png`)});
      const pointerRetained=await first.evaluate((node,p)=>node.contains(document.elementFromPoint(p.x,p.y)),point);
      writeFileSync(join(out,`search-page-probe-${width}-${locale}-${continuation}.json`),
        JSON.stringify({before,after,drift,pointerRetained},null,2));
      assert.ok(pointerRetained,
        "A late queue action must not move the previously pointed-at hit.");
      assert.ok(drift<=1,`Previously loaded hit drifted by ${drift}px`);
      await expect(first).toHaveAttribute("aria-current","true");
      const queue=page.getByRole("button",{name:/连续阅读|Read \d+ loaded results/}), last=page.locator('a[data-search-index="1"]');
      await expect(queue).toBeVisible();
      const qb=await queue.boundingBox(), lb=await last.boundingBox();
      assert.ok(qb.y>=lb.y+lb.height && qb.height>=44);
      await input.focus();await input.press("Enter");
      assert.equal(await page.evaluate(()=>window.fixtureDestination),destination);
      results.push({width,locale,section:"search-page-paging-stable",continuation,drift,pass:true});
      await page.evaluate(()=>{window.allowArchive=true;window.archivedIds=[];});
      const choose=page.getByRole("button",{name:/选择对话：项目排序与阅读笔记|Select conversation: 项目排序与阅读笔记/});
      const other=page.getByRole("button",{name:/选择对话：相同正文也应可发现|Select conversation: 相同正文也应可发现/});
      await choose.click();
      await page.getByRole("button",{name:/归档已选对话|Archive selected/}).click();
      await page.waitForFunction(()=>typeof window.releaseArchive==="function");
      await expect(other).toBeDisabled();
      await other.evaluate(node=>node.click());
      await expect(other).toHaveAttribute("aria-pressed","false");
      await page.evaluate(()=>window.releaseArchive());
      await expect(choose).toBeEnabled();
      assert.deepEqual(await page.evaluate(()=>window.archivedIds),["conversation-B"]);
    }
    for (const section of ["imports", "overview", "preview", "sorting", "search", "invalid-single", "invalid-multiple"]) {
      await page.goto(`https://layout.synthetic/${section}`);
      if (section === "imports") {
        await expect(page.getByRole("heading", { name: "本次课程资料.zip" })).toBeVisible();
        await expect(page.getByText(/预览需重建|Preview needs rebuilding/)).toBeVisible();
        await page.getByRole("button", { name: /查看详情|View details/ }).first().click();
        assert.equal(await page.evaluate(() => window.openedImport.resumeImportId), "batch-B");
      } else if (section === "overview") {
        await expect(page.getByRole("heading", { name: "本次课程资料/排序与检索说明.md", exact: true })).toBeVisible();
        await expect(page.getByRole("heading", { name: "旧文件 A 的格式", exact: true })).toHaveCount(0);
        await expect(page.getByRole("button", { name: /重新生成预览|Rebuild preview/, exact: true })).not.toBeVisible();
        await expect(page.getByRole("button", {
          name: locale === "zh-CN" ? "导入 1 个对话" : "Import 1 conversation", exact: true,
        })).toBeEnabled();
        await expect(page.getByText(/可设置格式 0|Cannot be mapped yet 0|Can be mapped 0/)).toHaveCount(0);
        await page.getByRole("button", { name: /来源与预览|Source & preview/ }).click();
        await expect(page.getByText("本次课程：排序与检索", { exact: true })).toBeVisible();
      } else if (section === "preview") {
        assert.equal(await page.evaluate(() => window.previewReads ?? 0), 0, "No hidden preview parsing/request");
        await page.getByRole("button", { name: /来源与预览|Source & preview/ }).click();
        await expect(page.getByText("本次课程：排序与检索", { exact: true })).toBeVisible();
        assert.equal(await page.evaluate(() => window.previewReads), 1);
        await expect(page.getByText("A-only secret text", { exact: true })).toHaveCount(0);
      } else if (section === "sorting") {
        await page.getByText(/排序与导航|Sorting & navigation/, { exact: true }).click();
        const sectionButton = page.getByRole("group", { name: /侧栏顺序|Sidebar order/ })
          .getByRole("button", { name: /^(未归类在前|Unclassified first)$/ });
        await sectionButton.click();
        await expect(sectionButton).toHaveAttribute("aria-pressed", "true");
        const all = page.getByRole("button", { name: /^(全部对话|All conversations):/ });
        await all.click();
        await page.getByRole("menuitemradio", { name: /^(标题|Title)$/ }).click();
        await expect(all).toHaveAttribute("aria-expanded", "false");
        assert.deepEqual(await page.evaluate(() => [window.fixtureNavigation.all.mode, window.fixtureNavigation.project_default.mode]),
          ["title", "imported"]);
      } else if (section.startsWith("invalid")) {
        const article = page.locator("article");
        await expect(article).toHaveCount(1);
        await expect(article.getByText("synthetic-invalid.json", { exact: true })).toHaveCount(1);
        await expect(article.getByRole("button", { name: /^(替换|Replace) synthetic-invalid.json$/ })).toBeEnabled();
        await expect(article.getByText(/使用的导入格式|Using import format/)).toHaveCount(0);
        if (section === "invalid-multiple") {
          await expect(article.getByText("synthetic-second.json", { exact: true })).toBeVisible();
          await expect(article.getByRole("button", { name: /^(替换|Replace) synthetic-second.json$/ })).toBeEnabled();
        }
      } else {
        await expect(page.getByRole("link", { name: "相同正文也应可发现", exact: true })).toBeVisible();
        await page.getByRole("button", { name: /另有 2 条命中|2 more hits/ }).click();
        await expect(page.getByRole("link").filter({ hasText: "第二条排序命中" })).toHaveAttribute("href", /message-2/);
        const select = page.getByRole("button", { name: /选择对话|Select conversation/, exact: true }).first();
        assert.ok((await select.boundingBox()).height >= 44);
        await select.click();
        assert.equal(await page.evaluate(() => window.selectedId), "conversation-B");
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, section);
      await page.screenshot({ path: join(out, `${section}-${width}-${locale}.png`), fullPage: true });
      results.push({ width, locale, section, pass: true });
      if (section === "imports") {
        await page.getByRole("button", { name: /查看详情|View details/ }).first().focus();
        await page.evaluate(async () => { window.batches.items = window.batches.items.slice(1); window.batches.total = 1; await window.refreshBatches(); });
        await expect(page.getByRole("heading", { name: "本次课程资料.zip" })).toHaveCount(0);
        const review = page.getByRole("button", { name: /^(查看并处理|Review issue)$/ });
        await expect(review).toBeFocused();
        await review.click();
        assert.equal(await page.evaluate(() => window.openedImport.resumeImportId), "batch-old");
        results.push({ width, locale, section: "removed-batch-focus-recovery", pass: true });
      }
    }
    for (const recovery of ["expired", "missing", "denied", "unversioned", "no-source", "source-expired"]) {
      await page.goto(`https://layout.synthetic/overview?failed=${recovery}`);
      await expect(page.getByTestId("commit-import-button")).toBeDisabled();
      const rebuild = page.getByRole("button", { name: locale === "zh-CN" ? "重新生成预览" : "Rebuild preview", exact: true });
      assert.deepEqual(await page.evaluate(() => window.rebuildCalls), []);
      if (recovery === "expired" || recovery === "missing") {
        await expect(rebuild).toBeEnabled();
        await expect(page.getByText(/正在整理导入计划|Preparing the import plan/)).toHaveCount(0);
        await expect(page.getByText(/不会提交导入|does not commit the import/)).toBeVisible();
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await page.screenshot({ path: join(out, `failed-${recovery}-${width}-${locale}.png`), fullPage: true });
        await rebuild.press("Enter");
        await expect(rebuild).toBeDisabled();
        await page.evaluate(() => window.releaseRebuild());
        await page.waitForFunction(() => window.appliedSession?.state === "ANALYZING");
        assert.deepEqual(await page.evaluate(() => window.rebuildCalls), [["batch-old", "2026-11-16T00:00:00Z"]]);
      } else {
        await expect(rebuild).toHaveCount(0);
        await expect(page.getByText(/请先重新生成预览|Rebuild the preview before confirming/)).toHaveCount(0);
        if (recovery === "source-expired") await expect(page.getByText(/源文件已过期|Source files expired/)).toBeVisible();
        if (recovery === "no-source") await expect(page.getByText(/源文件不可用|Source files are unavailable/)).toBeVisible();
      }
      assert.equal(await page.evaluate(() => Boolean(window.importClicked || window.previewReads)), false);
      results.push({ width, locale, section: `failed-preview-${recovery}`, pass: true });
    }
    // A foreign sidecar is rejected before displaying any of its body.
    await page.goto("https://layout.synthetic/preview");
    await page.evaluate(() => { window.preview.import_id = "batch-A"; window.preview.preview.messages[0].content = "A-only secret text"; });
    await page.getByRole("button", { name: /来源与预览|Source & preview/ }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page.getByText("A-only secret text", { exact: true })).toHaveCount(0);
    results.push({ width, locale, section: "foreign-preview-rejected", pass: true });
    // Old batches without a version must not spin forever or issue an unbound read.
    await page.goto("https://layout.synthetic/preview");
    await page.evaluate(() => { delete window.session.updated_at; });
    await page.getByRole("button", { name: /来源与预览|Source & preview/ }).click();
    await expect(page.getByRole("alert")).toHaveText(/批次信息不完整|Batch details are incomplete/);
    await expect(page.getByText(/正在读取预览|Loading preview/)).toHaveCount(0);
    assert.equal(await page.evaluate(() => window.previewReads ?? 0), 0);
    results.push({ width, locale, section: "missing-preview-version-rejected", pass: true });
    await page.close();
  }
  assert.deepEqual(errors, []);
  writeFileSync(join(out, "result.json"), JSON.stringify({ realComponents: true, adapters: "synthetic", fullSite: false, results, errors }, null, 2));
  console.log(`Navigation/import layout browser: ${results.length} passed; ${out}`);
} catch (error) {
  writeFileSync(join(out, "failure.json"), JSON.stringify({ results, errors, error: error.stack }, null, 2));
  throw error;
} finally { await browser.close(); }
