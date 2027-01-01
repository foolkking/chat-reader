import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { unzipSync, strFromU8 } from "fflate";
import { openReaderAction } from "./reader-actions";
import { settingsAppearance, settingsAdmin, settingsSignIn } from "./settings-test-helper";

test.use({ viewport: { width: 1440, height: 1000 }, trace: "off", extraHTTPHeaders: {Origin: "http://127.0.0.1:3107"} });
const exact = (name: string) => ({ name, exact: true });
const click = (page: Page, name: string) => page.getByRole("button",exact(name)).click();
const api = async (page: Page, path: string) => {
  const res = await page.request.get(`/api/${path}`);
  expect(res.status()).toBe(200);
  return res.json();
};
const messages = async (page: Page, id: string) => {
  const v = await api(page, `conversations/${id}/message-window?limit=50&include_blocks=true`);
  expect(v.items.length).toBe(v.total);
  return v.items;
};
const post = (page: Page, suffix: string) => page.waitForResponse(r=>r.request().method()==="POST" && new URL(r.url()).pathname.endsWith(suffix));
const done = async (page: Page, id: string) => {
  expect(Boolean(id)).toBeTruthy();
  await expect.poll(async ()=>(await api(page, `tasks/${id}`)).status).toBe("committed");
  return (await api(page, `tasks/${id}`)).result;
};
const actions = async (page: Page, id: string) => {
  await click(page, "Message actions");
  await openReaderAction(page, id);
};

test('a recovered import stays usable through transformations and a cold offline reopen', async ({page,context,baseURL,playwright})=>{
  let phase = 'start', last = Date.now();
  const mark = (next:string)=> { console.log('JOURNEY',phase,Date.now()-last,next);last=Date.now();phase=next; };
  const problems:string[]=[]; page.on('pageerror',err=>problems.push(err.name));
  const heading = 'Roundtrip '+randomUUID().slice(0,8), second='Separate '+randomUUID().slice(0,8);
  const ask = 'Finding capybaraneedle', original = 'Sample answer', edit='Changed citrineanswer', tail='Final second answer';
  const bytes = Buffer.from('One synthetic attachment 读写\n');
  const root = page.getByTestId('reader-scroll-root');
  let uploads = 0, commits = 0, session = '';
  try {
    const admin=await settingsAdmin(playwright.request,baseURL!);
    const email=`trial-${randomUUID()}@example.test`,password='Trial-'+randomUUID();
    const reg=await context.request.post('/api/auth/register',{data:{email,password,confirm_password:password}});
    expect(reg.status()).toBe(201);await admin.dispose();
    mark('sign-in');await settingsSignIn(page,baseURL!,email,password);
    await settingsAppearance(page.request,baseURL!, 'en-US');
    await page.route('**/api/adaptive-import/sessions', async route=>{
      if(route.request().method()!=='POST')return route.continue();
      uploads++;
      const r=await route.fetch();expect(r.status()).toBe(201);session=(await r.json()).import_id;
      await route.abort('failed');
    });
    page.on('request',r=>{ if(r.method()==='POST'&&new URL(r.url()).pathname.endsWith('/commit'))commits++; });
    mark('select');
    const open=()=>page.locator('aside[data-reader-primary-sidebar]').filter({visible:true}).getByTestId('sidebar-import-button').click();
    await page.goto('/');await open();
    const transcript=`# ${heading}\n\n**User:** Anonymous  \n**Created:** Unknown  \n**Updated:** Unknown  \n**Exported:** 9/29/2026 15:29:29  \n**Link:** N/A\n\n## Prompt:\nUnknown\n\n${ask}\n\n## Response:\nUnknown · synthetic-test-model\n\n${original}\n`;
    await page.getByTestId('import-file-input').setInputFiles({name:'synthetic.chat-transcript.md',mimeType:'text/markdown',buffer:Buffer.from(transcript)});
    mark('lost-receipt');await page.getByTestId('preview-import-button').click();
    await expect(page.getByRole('button',exact('Check upload receipt'))).toBeVisible();
    await page.getByTestId('import-dialog-close').click();await open();await click(page,'Check upload receipt');
    mark('review');await expect(page.getByRole('heading',exact('Import overview'))).toBeVisible();
    await expect(page.getByTestId('commit-import-button')).toBeEnabled();expect(uploads).toBe(1);
    const pending=post(page,`/imports/${session}/commit`);
    await page.getByTestId('commit-import-button').click();const accepted=await pending;expect(accepted.status()).toBe(202);
    mark('queued');await page.reload();
    await expect.poll(async()=>(await api(page,`imports/${session}/status`)).status).toBe('committed');
    const imported=await api(page,`imports/${session}/status`);expect(imported.conversation_ids).toHaveLength(1);
    const id=imported.conversation_ids[0];expect([uploads,commits]).toEqual([1,1]);
    await page.goto('/');await page.locator(`a[href="/conversations/${id}"]`).filter({visible:true}).first().click();
    await expect(root).toContainText(ask);await expect(root).toContainText(original);
    mark('search');await page.keyboard.press('Control+f');
    const find=page.getByRole('textbox',exact('Search this conversation'));await find.fill('capybaraneedle');
    await expect(page.locator('[data-find-index]')).toHaveCount(1);await page.locator('[data-find-index]').click();
    await page.keyboard.press('Escape');await expect(root).toContainText(ask);
    mark('edit');const first=await messages(page,id);expect(first).toHaveLength(2);
    const msg=first[1];await page.locator(`#message-${msg.id}`).getByRole('button',exact('Edit Markdown source')).click();
    const editor=page.getByTestId('source-editor-codemirror').locator('.cm-content');await editor.click();
    await page.keyboard.press('Control+A');await page.keyboard.insertText(edit);await page.keyboard.press('Control+End');
    await page.getByTestId('source-editor-attachment-input').setInputFiles({name:'evidence-file.txt',mimeType:'text/plain',buffer:bytes});
    await expect(page.getByTestId('source-editor-attachment-drafts').getByText(/Attachments · 1.*Ready to save/)).toBeVisible();
    const saving=page.waitForResponse(r=>r.request().method()==='PATCH'&&new URL(r.url()).pathname===`/api/messages/${msg.id}`);
    await page.getByTestId('source-editor-create-version').click();expect((await saving).status()).toBe(200);
    await page.getByRole('button',{name:/Reading mode/}).click();await page.reload();
    await expect(root).toContainText(edit);await expect(root).not.toContainText(original);
    const after=await messages(page,id);expect(after[1].current_version.id!==msg.current_version.id).toBeTruthy();
    const assets=await api(page,`conversations/${id}/attachments`);expect(assets.items).toHaveLength(1);
    mark('append');
    const creation=await page.request.post('/api/conversations',{data:{title:second,messages:[{role:'user',content_markdown:'Next question'},{role:'assistant',content_markdown:tail}]}});
    expect(creation.status()).toBe(201);const source=(await creation.json()).conversation.id;
    await actions(page,'append-import');const dialog=page.getByRole('dialog');
    await dialog.getByRole('radio',{name:new RegExp(second)}).check();await expect(dialog).toContainText(second);
    const stage=post(page,'/append-imports/from-conversation');await click(page,'Preview content');expect((await stage).status()).toBe(201);
    mark('append-review');const picks=dialog.getByRole('checkbox');await expect(picks).toHaveCount(2);
    for(const box of await picks.all())await expect(box).toBeChecked();
    const confirmed=post(page,'/confirm');await click(page,'Append 2 messages');
    expect((await confirmed).ok()).toBe(true);mark('append-queued');await click(page,'Done · return to reading');
    await page.reload();await expect(root).toContainText(tail);expect(await messages(page,source)).toHaveLength(2);
    const expected=await messages(page,id);expect(expected).toHaveLength(4);
    const content = (rows:any[])=> rows.map(row=>row.current_version.display_text);
    expect(content(expected)).toEqual([ask,expect.stringContaining(edit),'Next question',tail]);
    mark('split');await actions(page,'split-conversation');
    const split=page.getByRole('dialog',exact('Split conversation'));
    await split.getByRole('combobox',{name:/^Start/}).selectOption(expected[2].id);
    await split.getByRole('combobox',{name:/^End/}).selectOption(expected[3].id);
    await split.getByRole('button',exact('Preview')).click();
    const copyTitle='Selection '+randomUUID().slice(0,8);await split.getByRole('textbox').fill(copyTitle);
    const posted=post(page,'/split-workspace/requests');await split.getByRole('button',exact('Create')).click();
    const splitResult=await done(page,(await (await posted).json()).job_id);expect(splitResult.conversation_ids).toHaveLength(1);
    const copied=splitResult.conversation_ids[0];expect(content(await messages(page,copied))).toEqual(['Next question',tail]);
    mark('merge');await page.goto('/');await click(page,'Manage conversations');
    await page.getByRole('checkbox',exact('Select '+copyTitle)).check();await page.getByRole('checkbox',exact('Select '+second)).check();
    await click(page,'Merge');await page.getByRole('textbox',exact('Merge title')).fill('Merged '+randomUUID().slice(0,8));
    const merged=post(page,'/conversations/merge');await click(page,'Merge 2 conversations');
    const mergeResult=await done(page,(await (await merged).json()).job_id);
    expect(content(await messages(page,mergeResult.conversation_id))).toEqual(['Next question',tail,'Next question',tail]);
    expect(content(await messages(page,id))).toEqual(content(expected));
    mark('share');await page.goto(`/conversations/${id}`);await expect(root).toContainText(edit);await actions(page,'share');
    const created=post(page,`/conversations/${id}/shares`);await page.getByTestId('create-share-button').click();
    const response=await created;expect(response.ok()).toBeTruthy();const share=await response.json();
    const shared=await context.newPage();await shared.goto(`/share/${share.token}`);await expect(shared.locator('body')).toContainText(edit);await expect(shared.locator('body')).toContainText(tail);await shared.close();
    mark('export');await page.goto(`/conversations/${id}`);await expect(root).toContainText(edit);await actions(page,'export');
    await page.getByRole('checkbox',{name:/^Include attachments/}).check();await click(page,'Generate export');
    const downloaded=page.waitForEvent('download');await click(page,'Download Context Package');
    const data=unzipSync(await readFile(await (await downloaded).path()));const text=strFromU8(data['conversation.canjsonl']);
    for(const body of [ask,edit,tail])expect(text.includes(body)).toBe(true);
    expect(Object.values(data).some(v=>bytes.equals(v))).toBe(true);
    mark('offline-download');await page.goto(`/library?conversationId=${id}`);
    await page.getByRole('combobox',exact('Offline attachments')).selectOption('all');await click(page,'Download offline copy');
    await expect(page.locator(`[data-message-id="${msg.id}"]`).first()).toBeVisible();
    await expect(page.locator('p:visible, span:visible',{hasText:/^(Offline ready|Existing offline version is available)/}).first()).toBeVisible();
    mark('offline-reopen');await context.setOffline(true);await page.reload();
    await expect(page.locator(`[data-message-id="${msg.id}"]`).first()).toContainText(edit);
    await expect(page.locator(`[data-message-id="${expected[3].id}"]`).first()).toContainText(tail);
    expect(problems).toEqual([]);expect([uploads,commits]).toEqual([1,1]);mark('complete');
  } catch(e) {
    if(!page.isClosed()) {
      const counts=await page.evaluate(()=>['article[data-message-id]','[role=dialog]','[role=alert]','[role=status]','input[type=checkbox]','[data-find-index]'].map(sel=>document.querySelectorAll(sel).length));
      console.log('JOURNEY_COUNTS',counts.join(','));
    }
    throw e;
  } finally {
    console.log('JOURNEY_END',phase,Date.now()-last,uploads,commits,problems.length);
  }
});
