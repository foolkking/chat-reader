// Save-only adapter. Programs go to a disposable opaque sandbox, never to Reader.
// Navigation still uses ReaderVisible and does not execute or rasterize history.
globalThis.ReaderStatic=(()=>{
  const aborted=()=>new DOMException("Static capture cancelled","AbortError");
  const failure=()=>Error("Static preview unavailable");
  function request(dil,{textOnly=false,fallbackMarkdown="",images={},signal,check=()=>{},progress=()=>{},timeout=15000}={}){
    check();signal?.throwIfAborted();
    return new Promise((resolve,reject)=>{
      const frame=document.createElement("iframe"),channel=new MessageChannel(),rasterAbort=new AbortController();
      const parts=[];let ended=false,loaded=false,timer,drawing=false;
      frame.dataset.readerStatic="";frame.tabIndex=-1;frame.setAttribute("aria-hidden","true");
      frame.style.cssText="position:fixed;left:0;top:0;width:760px;height:600px;border:0;opacity:0;pointer-events:none;z-index:-1";
      const finish=(error,value)=>{
        if(ended)return;ended=true;clearTimeout(timer);clearInterval(clock);
        rasterAbort.abort();signal?.removeEventListener("abort",cancel);channel.port1.close();channel.port2.close();frame.remove();
        error?reject(error):resolve(value);
      };
      const cancel=()=>finish(signal?.reason||aborted());
      const deadline=()=>{clearTimeout(timer);timer=setTimeout(()=>parts.length?
        finish(null,{parts,missing:true}):finish(failure()),timeout);};
      deadline();
      const clock=setInterval(()=>{try{check();}catch(e){finish(e);}},100);
      signal?.addEventListener("abort",cancel,{once:true});
      channel.port1.onmessage=event=>{
        const value=event.data;
        if(value?.raster){
          if(drawing||!Number.isSafeInteger(value.raster.id)||value.raster.id<1){finish(failure());return;}
          drawing=true;
          const id=value.raster.id;
          Promise.resolve().then(()=>ReaderStaticRaster.draw(value.raster,{signal:rasterAbort.signal,check})).then(shot=>{
            if(!ended)channel.port1.postMessage({rastered:id,shot},[shot.png]);
          },()=>{if(!ended)channel.port1.postMessage({rastered:id,failed:true});}).finally(()=>{drawing=false;});
          return;
        }
        if(value?.progress){try{progress(value.progress);}catch(e){finish(e);}return;}
        if(value?.part){
          parts.push(value.part);deadline();return;
        }
        if(value?.done===true)finish(null,{parts,missing:!!value.missing});
        else finish(failure());
      };
      channel.port1.onmessageerror=()=>finish(failure());
      frame.onload=()=>{
        // A sandbox navigating itself must not acquire a second request/port.
        if(loaded||ended)return;loaded=true;
        try{frame.contentWindow.postMessage({type:"reader-static",dil,textOnly,fallbackMarkdown,images},"*",[channel.port2]);}
        catch{finish(failure());}
      };
      frame.onerror=()=>finish(failure());
      try{frame.src=chrome.runtime.getURL("static-sandbox.html");document.documentElement.append(frame);}
      catch{finish(failure());}
    });
  }
  function png(value){
    if(!(value instanceof ArrayBuffer)||value.byteLength<33)return null;
    const bytes=new Uint8Array(value),v=new DataView(value);
    if([137,80,78,71,13,10,26,10].some((b,i)=>bytes[i]!==b)||v.getUint32(8)!==13||v.getUint32(12)!==0x49484452)return null;
    const width=v.getUint32(16),height=v.getUint32(20);
    return width>0&&height>0&&width<=32767&&height<=32767&&width*height<=24000000?bytes:null;
  }
  // As in the original ZIP's pictures(): render small local copies, retain the
  // original bytes in the archive. No URL fetch is permitted in this adapter.
  async function thumbnail(blob,src){
    const b=new Uint8Array(await blob.slice(0,12).arrayBuffer()),ascii=(a,z)=>String.fromCharCode(...b.slice(a,z));
    if(!(b[0]===137&&ascii(1,4)==="PNG"||b[0]===255&&b[1]===216&&b[2]===255||ascii(0,4)==="GIF8"||ascii(0,4)==="RIFF"&&ascii(8,12)==="WEBP"))throw failure();
    const bitmap=await createImageBitmap(blob);
    try{
      if(!bitmap.width||!bitmap.height||bitmap.width*bitmap.height>24000000)throw failure();
      const limit=src.startsWith("sandbox:")?900:400,ratio=Math.min(1,limit/Math.max(bitmap.width,bitmap.height));
      const canvas=new OffscreenCanvas(Math.max(1,Math.round(bitmap.width*ratio)),Math.max(1,Math.round(bitmap.height*ratio)));
      canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);
      const small=await canvas.convertToBlob({type:"image/png"}),bytes=new Uint8Array(await small.arrayBuffer());let binary="";
      for(let p=0;p<bytes.length;p+=8192)binary+=String.fromCharCode(...bytes.subarray(p,p+8192));
      return "data:image/png;base64,"+btoa(binary);
    }finally{bitmap.close();}
  }
  async function capture(row,{textOnly=false,signal,check=()=>{},store,pictures=[],readImage,progress=()=>{},render=request}={}){
    if(!row.dil)return null;
    const guard=()=>{signal?.throwIfAborted();check();};guard();
    // Private numeric-only milestones; never send text, filenames, code or URLs
    // to the progress UI. Milestones do not keep a hung renderer alive.
    const report=value=>{
      guard();if(!["card-images","card-text","card-render","card-states"].includes(value?.stage))return;
      const step={stage:value.stage};
      if(Number.isSafeInteger(value.done)&&value.done>=0)step.done=value.done;
      if(Number.isSafeInteger(value.total)&&value.total>0&&step.done<=value.total)step.total=value.total;
      progress(step);
    };
    // Send only the compiler's input data, not the whole message/account/target.
    const input={};
    for(const key of ["code","constants","appData","requiredComponents","clientDefinedWidgets"])
      if(Object.hasOwn(row.dil,key))input[key]=row.dil[key];
    input.contentReferences=row.contentReferences||[];
    const images=Object.create(null);let imageMissing=false;
    let prepared=0;
    if(!textOnly&&pictures.length)report({stage:"card-images",done:0,total:pictures.length});
    if(!textOnly)for(const [src,path] of pictures){
      guard();
      // OPFS reads/quota/ownership failures propagate. Only a non-raster or
      // undecodable picture may degrade to explicit missing media.
      const blob=await readImage(path);guard();
      try{images[src]=await thumbnail(blob,src);}catch{guard();imageMissing=true;}
      report({stage:"card-images",done:++prepared,total:pictures.length});
    }
    report({stage:"card-text"});
    let result;
    try{result=await render(input,{textOnly,signal,check:guard,progress:report,
      fallbackMarkdown:typeof row.dil.fallbackMarkdown==="string"?row.dil.fallbackMarkdown:"",images});}
    catch(e){guard();if(e.name==="AbortError")throw e;result={missing:true};}
    guard();
    const parts=Array.isArray(result?.parts)?result.parts:[],body=[],assets=[];
    let missing=imageMissing||result?.missing===true||!parts.length,bytes=0,index=0;
    const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode("reader-static-v1\n"+row.id));
    const prefix=Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("").slice(0,20);
    for(const part of parts){
      guard();index++;
      if(!["md","card","app"].includes(part?.kind)){missing=true;continue;}
      let pictured=false;
      if(part?.kind==="card"||part?.kind==="app"){
        if(!textOnly){
          const data=png(part.png);
          if(data){
            const path=`assets/${prefix}-interaction-${index}.png`;
            // Storage/IO failures are not rendering failures. Never silently drop a
            // PNG that failed to persist or swallow cancellation/changed source.
            await store(path,data);guard();assets.push(path);bytes+=data.byteLength;
            body.push(`![Interactive ${part.kind==="app"?"app":"card"}](${path})`);
            pictured=true;
          }else{missing=true;body.push("[Interactive preview unavailable]");}
        }
      }
      // Upstream's Markdown ZIP keeps the picture in place and searchable words
      // in a folded note, not a duplicate expanded card below the picture.
      if(typeof part?.md==="string"&&part.md.trim())body.push(pictured&&part.kind==="card"?
        "> [!note]- Card text\n"+part.md.trim().split("\n").map(line=>line?"> "+line:">").join("\n"):part.md);
      if(part?.missing)missing=true;
    }
    const text=parts.some(p=>["md","card","app"].includes(p?.kind)&&typeof p?.md==="string"&&p.md.trim());
    if((!text||missing)&&typeof row.dil.fallbackMarkdown==="string"&&row.dil.fallbackMarkdown.trim()&&
        !body.join("\n\n").includes(row.dil.fallbackMarkdown.trim()))body.push(row.dil.fallbackMarkdown);
    if(!body.length)body.push("[Interactive content unavailable]");
    return {body:body.join("\n\n"),missing,assets,images:assets,bytes};
  }
  return {capture,png};
})();
