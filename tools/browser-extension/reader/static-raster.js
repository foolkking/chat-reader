// Layout only. Source programs stay in the opaque worker sandbox. Chromium can
// skip layout for that sandbox's OOPIF inside an offscreen document; this local
// same-origin frame has NO script permission, no network and no navigation.
globalThis.ReaderStaticRaster=(()=>{
  const policy="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'";
  const unavailable=()=>Error("Static preview unavailable");
  async function draw(packet,{signal,check=()=>{}}={}){
    if(!["card","app"].includes(packet?.kind)||typeof packet.html!=="string")throw unavailable();
    const guard=()=>{signal?.throwIfAborted();check();};guard();
    const frame=document.createElement("iframe");
    frame.dataset.readerRaster="";frame.tabIndex=-1;frame.setAttribute("aria-hidden","true");
    // NEVER add allow-scripts here, or load a source-supplied URL/srcdoc.
    frame.setAttribute("sandbox","allow-same-origin");
    frame.style.cssText=`position:fixed;left:0;top:0;width:${packet.kind==="card"?760:700}px;height:${packet.kind==="card"?600:480}px;border:0;opacity:0;pointer-events:none;z-index:-1`;
    let rejectAbort;
    const cancelled=new Promise((_,reject)=>{rejectAbort=reject;});
    const cancel=()=>rejectAbort(signal?.reason||new DOMException("Cancelled","AbortError"));
    signal?.addEventListener("abort",cancel,{once:true});
    // Bound image/font waits independently of the outer compiler request.
    const timer=setTimeout(()=>rejectAbort(unavailable()),5000);
    const wait=async value=>{const result=await Promise.race([value,cancelled]);guard();return result;};
    try{
      const ready=new Promise((resolve,reject)=>{frame.onload=resolve;frame.onerror=()=>reject(unavailable());});
      frame.srcdoc=`<!doctype html><meta http-equiv="Content-Security-Policy" content="${policy}"><body></body>`;
      document.documentElement.append(frame);await wait(ready);
      const doc=frame.contentDocument,view=frame.contentWindow;
      if(packet.kind==="app")doc.body.style.margin="0";
      // Parsing in a template is inert; do not use a privileged document's live
      // innerHTML or a source-controlled document with script execution enabled.
      let incomplete=false;
      doc.addEventListener("securitypolicyviolation",()=>{incomplete=true;});
      const template=doc.createElement("template");template.innerHTML=packet.html;
      for(const node of template.content.querySelectorAll("script,iframe,object,embed,link,meta,base,video,audio,canvas,animate,set,animateMotion,animateTransform")){
        node.remove();incomplete=true;
      }
      for(const el of template.content.querySelectorAll("*"))for(const attr of [...el.attributes]){
        if(/^on/i.test(attr.name)||["srcdoc","action","formaction","srcset","autofocus"].includes(attr.name)||
          ["href","xlink:href"].includes(attr.name)&&!attr.value.startsWith("#")||
          attr.name==="src"&&!/^data:image\/(?:png|jpeg|webp|gif);base64,/i.test(attr.value)){
          el.removeAttribute(attr.name);incomplete=true;
        }
      }
      const host=doc.createElement("div");
      host.style.cssText=packet.kind==="card"?"position:absolute;left:0;top:0;width:720px":"width:700px";
      host.append(template.content);doc.body.append(host);
      await wait(doc.fonts.ready);
      await wait(Promise.all([...host.querySelectorAll("img")].map(img=>img.complete?null:new Promise(resolve=>{img.onload=img.onerror=resolve;}))));
      if([...host.querySelectorAll("img")].some(img=>!img.naturalWidth))incomplete=true;
      let width,height,cropped=false,root;
      if(packet.kind==="card"){
        root=host.querySelector(".dil-root");if(!root)throw unavailable();
        const rect=root.getBoundingClientRect();
        if(!(rect.width>0&&rect.height>0))throw unavailable();
        const right=Math.max(0,...[...root.children].map(child=>child.getBoundingClientRect().right-rect.left));
        width=Math.min(Math.ceil(rect.width),Math.ceil(right)+10);height=Math.ceil(rect.height);
      }else{
        root=host;
        const bottom=Math.max(0,...[...host.querySelectorAll("*")].map(el=>{const r=el.getBoundingClientRect();return r.width&&r.height?r.bottom:0;}));
        width=Math.min(700,Math.max(320,doc.documentElement.scrollWidth));height=Math.min(1400,Math.max(40,Math.ceil(bottom)+8));
        cropped=bottom+8>1400||doc.documentElement.scrollWidth>700;
      }
      if(!(width>0&&height>0)||width*height*4>24000000)throw unavailable();
      const svg=doc.createElementNS("http://www.w3.org/2000/svg","svg");
      svg.setAttribute("width",width);svg.setAttribute("height",height);
      const foreign=doc.createElementNS(svg.namespaceURI,"foreignObject");foreign.setAttribute("width",width);foreign.setAttribute("height",height);
      const content=doc.createElement("div"),style=doc.createElement("style");
      style.textContent=[...host.querySelectorAll("style")].map(s=>s.textContent).join("\n");
      content.append(style,root.cloneNode(true));foreign.append(content);svg.append(foreign);
      const image=new view.Image();
      await wait(new Promise((resolve,reject)=>{
        image.onload=resolve;image.onerror=()=>reject(unavailable());
        image.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(new XMLSerializer().serializeToString(svg));
      }));
      const canvas=doc.createElement("canvas");canvas.width=width*2;canvas.height=height*2;
      const ctx=canvas.getContext("2d");ctx.scale(2,2);ctx.fillStyle="#fff";ctx.fillRect(0,0,width,height);ctx.drawImage(image,0,0);
      const base64=canvas.toDataURL("image/png").split(",")[1];if(!base64)throw unavailable();
      const binary=atob(base64),bytes=Uint8Array.from(binary,c=>c.charCodeAt(0));guard();
      return {png:bytes.buffer,width,height,text:packet.kind==="app"?host.innerText:"",cropped,incomplete};
    }finally{
      clearTimeout(timer);signal?.removeEventListener("abort",cancel);frame.remove();
    }
  }
  return {draw};
})();
