// The only web-accessible page is inert without a single-use top-document grant.
(async () => {
  if (window === top || location.search || !/^#[a-f0-9-]{36}$/.test(location.hash)) return;
  const allow = await chrome.runtime.sendMessage({kind:"frame-claim", ticket:location.hash.slice(1)});
  if (!allow?.ok || !["library","import"].includes(allow.view) || !Number.isSafeInteger(allow.tab) || allow.tab<0)
    throw Error("Frame grant unavailable");
  // Only this authenticated, minimal context selects content. No URL-selected page or parent data.
  Object.defineProperty(globalThis,"ReaderFrameContext",{value:Object.freeze({view:allow.view,tab:allow.tab})});
  document.documentElement.dataset.readerFrame=allow.view;
  let revision=-1;
  function state(m){
    if(typeof m?.active!=="boolean"||!Number.isSafeInteger(m.revision)||m.revision<revision)return;
    revision=m.revision;
    const detail={active:m.active,settings:m.active&&m.settings===true};
    globalThis.ReaderFrameState=detail;
    dispatchEvent(new CustomEvent("reader-surface-state",{detail}));
  }
  chrome.runtime.onMessage.addListener((m,s)=>{if(s.id===chrome.runtime.id&&!s.tab&&m?.kind==="reader-surface-state")state(m);});
  const url = chrome.runtime.getURL(allow.view==="import"?"center.html":"panel.html");
  const response = await fetch(url);
  const doc = new DOMParser().parseFromString(await response.text(), "text/html");
  for (const style of doc.querySelectorAll('link[rel="stylesheet"]')) {
    const link=style.cloneNode();link.href=new URL(style.getAttribute("href"),url).href;document.head.append(link);
  }
  // Do not briefly show the untranslated, unwired form during first activation.
  document.body.hidden=true;
  document.body.replaceChildren(...doc.body.childNodes);
  // Fetch fixed, packaged resources together; async=false retains insertion
  // order for classic scripts, so dependent modules still execute in order.
  await Promise.all([...doc.querySelectorAll("head script[src]")].map(item =>
    new Promise((resolve, reject) => {
      const script=document.createElement("script");script.async=false;script.src=new URL(item.getAttribute("src"),url).href;script.onload=resolve;script.onerror=reject;
      document.head.append(script);
    })));
  document.body.hidden=false;
  if(document.body.animate&&!matchMedia("(prefers-reduced-motion: reduce)").matches)
    document.body.animate([{opacity:.55},{opacity:1}],{duration:140,easing:"ease-out"});
  state(await chrome.runtime.sendMessage({kind:"frame-ready"}));
  addEventListener("keydown", e => {
    if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector("dialog[open],:popover-open"))
      chrome.runtime.sendMessage({kind:"frame-close"});
  });
})().catch(()=>{document.body.hidden=false;document.body.textContent=navigator.language.startsWith("zh")?"请重新打开 Reader 工作区。":"Reopen the Reader workspace.";});
