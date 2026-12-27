// The words of its errors, in the language picked in the settings.
importScripts(...['en', 'zh_CN', 'zh_TW', 'ja', 'ko', 'es', 'pt_BR', 'fr', 'de', 'ru'].map(l => `locales/${l}.js`), 'i18n.js');
const I18n = globalThis.ChatExportI18n, t = I18n.t;
const allowed = url => /^https:\/\/(chatgpt\.com|chat\.openai\.com)\//.test(url || '');
// The panel lives in the page (manifest content_scripts) and the toolbar icon opens popup.html.
// Tabs opened before the extension was installed or reloaded have no script, or the old version's
// script cut off from the extension: they get the current one.
const contentFiles = () => chrome.runtime.getManifest().content_scripts[0].js;
chrome.runtime.onInstalled.addListener(async () => {
  for (const tab of await chrome.tabs.query({url: ['https://chatgpt.com/*', 'https://chat.openai.com/*']}))
    chrome.scripting.executeScript({target: {tabId: tab.id}, files: contentFiles()}).catch(() => {});
});
// Alt+Shift+E (changeable in chrome://extensions/shortcuts) opens or closes the sidebar.
chrome.commands.onCommand.addListener(async command => {
  if (command !== 'toggle-sidebar') return;
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  if (tab && allowed(tab.url)) chrome.tabs.sendMessage(tab.id, {type: 'panel:toggle'}).catch(() => {});
});
// Only the search image host needs the extension's cross-origin permission.
// Each request from the panel pulls at most one JSON-safe chunk. No giant
// base64 reply, and a closed tab cancels the network read immediately.
chrome.runtime.onConnect.addListener(port => {
  if (port.name !== 'archive:image') return;
  if (!port.sender?.tab || !allowed(port.sender.url) || port.sender.id !== chrome.runtime.id) {
    port.disconnect();
    return;
  }
  const controller = new AbortController();
  let reader, pending, expected, type, timer, busy = false, closed = false, sent = 0;
  function close() {
    closed = true;
    clearTimeout(timer);
    controller.abort();
    reader?.cancel().catch(() => {});
    pending = null;
  }
  function fail(error) {
    if (closed) return;
    close();
    try {port.postMessage({error});} catch {}
  }
  function watch() {
    clearTimeout(timer);
    timer = setTimeout(() => fail(t('bg.imageIncomplete')), 15000);
  }
  port.onDisconnect.addListener(close);
  port.onMessage.addListener(async message => {
    if (closed) return;
    if (busy) return fail(t('bg.imageIncomplete'));
    busy = true;
    watch();
    try {
      if (!reader) {
        const url = new URL(message.url);
        if (url.origin !== 'https://images.openai.com' || url.username || url.password || url.hash)
          throw Error(t('bg.badImage'));
        const response = await fetch(url, {credentials:'omit', redirect:'error', referrerPolicy:'no-referrer',
          cache:'no-store', signal:controller.signal});
        if (!response.ok || !response.body) throw Error(`HTTP ${response.status}`);
        type = response.headers.get('Content-Type') || '';
        expected = response.headers.has('Content-Encoding') ? null : response.headers.get('Content-Length');
        reader = response.body.getReader();
      } else if (message.next !== sent) throw Error(t('bg.imageIncomplete'));
      while (!pending?.length) {
        const part = await reader.read();
        if (closed) return;
        if (part.done) {
          if (!sent || (expected !== null && Number(expected) !== sent)) throw Error(t('bg.imageIncomplete'));
          port.postMessage({done:sent, type});
          close();
          return;
        }
        pending = part.value;
      }
      const bytes = pending.subarray(0, 192 * 1024);
      pending = pending.subarray(bytes.length);
      let binary = '';
      for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      sent += bytes.length;
      port.postMessage({data:btoa(binary)});
      watch();
    } catch (error) {fail(error.message || t('bg.imageIncomplete'));}
    finally {busy = false;}
  });
});
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (!sender.tab || !allowed(sender.url)) return;
  (async () => {
    try {I18n.setLocale((await chrome.storage.local.get('language')).language);} catch {}
    if (message.type === 'archive:download') {
      if (!message.url?.startsWith('blob:' + new URL(sender.url).origin + '/')) throw Error(t('bg.badDownload'));
      const filename=typeof message.filename==='string' && !/[\\/<>:"|?*\x00-\x1f]/.test(message.filename) && /\.(zip|md|json|html)$/.test(message.filename) ? message.filename : 'conversation-archive.zip';
      return {id: await chrome.downloads.download({url: message.url, filename, saveAs: message.saveAs === true})};
    }
    if (message.type === 'open:shortcuts') return {tab: (await chrome.tabs.create({url: 'chrome://extensions/shortcuts'})).id};
    // The keys Chrome really bound (a page script cannot ask chrome.commands itself).
    if (message.type === 'commands:get') return {commands: (await chrome.commands.getAll()).map(({name, shortcut}) => ({name, shortcut}))};
    // The explanation page behind the ⓘ of 折叠块等特殊标签, 图文卡片用 HTML and HTML 网页的形式.
    if (message.type === 'open:help') {
      if (!['prose-html', 'html-cards', 'html-form'].includes(message.topic)) throw Error(t('bg.noHelp'));
      return {tab: (await chrome.tabs.create({url: chrome.runtime.getURL(`help.html#${message.topic}`)})).id};
    }
    // 保存到 Obsidian: the relay tab (obsidian.html) opens in the background beside this one and pulls
    // the export from it; it comes to the front itself when it needs a click.
    if (message.type === 'obsidian:open') {
      if (!/^[\w-]{8,64}$/.test(message.job || '')) throw Error(t('bg.badJob'));
      const url = chrome.runtime.getURL(`obsidian.html?tab=${sender.tab.id}&job=${message.job}`);
      return {id: (await chrome.tabs.create({url, index: sender.tab.index + 1, openerTabId: sender.tab.id, active: false})).id};
    }
    // 笔记文件夹 → 更改…: the same page, in front, without a job.
    if (message.type === 'obsidian:setup')
      return {id: (await chrome.tabs.create({url: chrome.runtime.getURL('obsidian.html?setup=1'), index: sender.tab.index + 1, openerTabId: sender.tab.id})).id};
    throw Error(t('bg.unknown'));
  })().then(result => reply(result), error => reply({error: error.message}));
  return true;
});
