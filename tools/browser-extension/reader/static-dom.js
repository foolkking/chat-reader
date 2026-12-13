// Native learning visualizations have no reconstructible program in the source.
// Copy only an unambiguous, rendered widget in the verified message. The save
// session below adapts upstream shootLearning/restorePlace to load remote frames.
// No full-page screenshot, authored script execution or new browser permission.
globalThis.ReaderStaticDOM=(()=>{
  const properties=("display position top right bottom left width height min-width min-height max-width max-height "+
    "margin-top margin-right margin-bottom margin-left padding-top padding-right padding-bottom padding-left box-sizing "+
    "border-top border-right border-bottom border-left border-radius background-color background-image color font-family "+
    "font-size font-weight font-style line-height letter-spacing text-align text-transform white-space opacity transform "+
    "transform-origin visibility overflow z-index flex-direction flex-wrap flex-grow flex-shrink flex-basis align-items "+
    "justify-content align-self gap row-gap column-gap grid-template-columns grid-template-rows vertical-align fill stroke "+
    "stroke-width stroke-dasharray stroke-linecap stroke-linejoin fill-opacity stroke-opacity stop-color stop-opacity "+
    "text-anchor dominant-baseline box-shadow").split(" ");
  const ownerAttributes=["data-response-body","data-dil-message-id","data-chatgpt-selection-message-id"];
  const visual='[data-learning-block="true"]',pending='[data-learning-block-pending="true"],[aria-busy="true"]';
  function blocks(row,source){
    if(row.role!=="assistant"||!/^[\w-]{1,128}$/.test(row.id))return [];
    const keys=new Set([row.id]);
    const alias=row.sourcePath?.at(-1);
    if(typeof alias==="string"&&/^[\w-]{1,128}$/.test(alias))keys.add(alias);
    const messages=source.mounted().filter(el=>source.idOf(el)===row.id&&source.roleOf(el)===row.role);
    if(messages.length>1)return [];
    const selectors=[...keys].flatMap(id=>ownerAttributes.map(attr=>`[${attr}="${id}"]`));
    const explicit=source.transcript?.(selectors.join(","))||[];
    const roots=explicit.filter(el=>!explicit.some(other=>other!==el&&other.contains(el)));
    if(roots.length>1)return [];
    const owner=roots[0]||messages[0];
    if(!owner||!roots.length&&source.pending(owner))return [];
    if(roots.length&&messages.length&&!owner.contains(messages[0])&&!messages[0].contains(owner)){
      const unit=owner.closest("[data-chatgpt-search-unit-key],[data-content-search-unit-key],[data-turn-key]");
      if(!unit||!unit.contains(messages[0]))return [];
    }
    return [...owner.querySelectorAll(visual)].filter(el=>{
      if(!source.visible(el)||el.closest('[inert],[hidden],[aria-hidden="true"],[role="dialog"]'))return false;
      // The outer answer can contain another identified response. Verify the
      // actual widget's ancestor chain before attributing its pixels to a row.
      for(let n=el;n;n=n.parentElement){
        for(const attr of ownerAttributes){
          const value=n.getAttribute(attr);
          if(value&&value!=="true"&&value!=="false"&&!keys.has(value))return false;
        }
        const id=n.getAttribute("data-message-id"),group=n.getAttribute("data-chatgpt-search-message-ids");
        if(id&&!keys.has(id)||group&&!group.trim().split(/\s+/).some(key=>keys.has(key)))return false;
        for(const attr of ["data-message-author-role","data-conversation-role"]){
          const role=n.getAttribute(attr);if(role&&role!==row.role)return false;
        }
        for(const attr of ["data-chatgpt-search-unit-key","data-content-search-unit-key"]){
          const role=/(user|assistant)$/.exec(n.getAttribute(attr)||"")?.[1];if(role&&role!==row.role)return false;
        }
      }
      return true;
    });
  }
  const kind=block=>(block.getAttribute("data-conversation-learning-type")||"").trim();
  function matching(row,ref,found){
    if(!ref.kind)return null;
    const same=found.filter(b=>kind(b)===ref.kind);
    if(same.length===1&&row.nativeWidgets.filter(r=>r.kind===ref.kind).length===1)return same[0];
    // Upstream associates frames by their order within the exact message. For
    // repeated kinds require the entire reference count and kind sequence to
    // agree before using that order; a partial/extra DOM list stays ambiguous.
    if(found.length===row.nativeWidgets.length&&row.nativeWidgets.every((r,i)=>r.kind&&kind(found[i])===r.kind))
      return found[row.nativeWidgets.indexOf(ref)];
    return null;
  }
  function ready(block){
    if(block.closest(pending)||block.querySelector(pending))return false;
    const r=block.getBoundingClientRect();
    return r.width>0&&r.height>0;
  }
  // An already identified widget may still be a placeholder on this turn.
  // Observe its local parent once per row so replacements and late layout are
  // visible. An unmounted history item or ambiguous match incurs no wait.
  async function settledBlocks(row,source,options){
    const initial=blocks(row,source),waiting=new Map();
    for(const ref of row.nativeWidgets){
      if(options.skip?.has(ref.index))continue;
      const block=matching(row,ref,initial);
      if(block&&(!options.inView||options.inView(block))&&!ready(block)){
        if(options.deadlines){
          if(!options.deadlines.has(ref.index))options.deadlines.set(ref.index,performance.now()+3000);
          if(options.deadlines.get(ref.index)<=performance.now())continue;
        }
        waiting.set(ref.index,{ref,block});
      }
    }
    if(!waiting.size)return initial;
    await new Promise((resolve,reject)=>{
      let timer,scheduled,done=false;
      function finish(error){
        if(done)return;done=true;clearTimeout(timer);clearTimeout(scheduled);observer.disconnect();sizes?.disconnect();
        options.signal?.removeEventListener("abort",cancel);error?reject(error):resolve();
      }
      const cancel=()=>finish(options.signal.reason);
      function sample(){
        scheduled=undefined;
        try{
          options.signal?.throwIfAborted();options.check?.();
          const found=blocks(row,source);
          if([...waiting.values()].every(({ref})=>{const block=matching(row,ref,found);return block&&ready(block);}))finish();
        }catch(e){finish(e);}
      }
      const schedule=()=>{if(!done&&scheduled===undefined)scheduled=setTimeout(sample,24);};
      const observer=new MutationObserver(schedule),sizes=typeof ResizeObserver==="function"?new ResizeObserver(schedule):null;
      for(const {block} of waiting.values()){
        observer.observe(block.parentElement||block,{subtree:true,childList:true,attributes:true,
          attributeFilter:["data-learning-block","data-learning-block-pending","data-conversation-learning-type","aria-busy","class","style","hidden"]});
        sizes?.observe(block);if(block.parentElement)sizes?.observe(block.parentElement);
      }
      // Upstream gives an in-view native animation three seconds to leave its
      // formula placeholder. Replacing the element does not renew this budget.
      const duration=options.deadlines?Math.max(0,...[...waiting.keys()].map(index=>options.deadlines.get(index)-performance.now())):3000;
      timer=setTimeout(finish,duration);
      options.signal?.addEventListener("abort",cancel,{once:true});sample();
    });
    options.signal?.throwIfAborted();options.check?.();return blocks(row,source);
  }
  async function picture(block,{check=()=>{},signal}={}){
    const guard=()=>{signal?.throwIfAborted();check();if(!block.isConnected)throw Error("Widget detached");};guard();
    const rect=block.getBoundingClientRect(),width=Math.ceil(rect.width),height=Math.ceil(rect.height);
    if(!(width>0&&height>0)||width*height*4>24000000)throw Error("Widget layout unavailable");
    const clone=block.cloneNode(true),from=[block,...block.querySelectorAll("*")],to=[clone,...clone.querySelectorAll("*")];
    let incomplete=false,last=performance.now();
    const localPaint=value=>/^url\(\s*(['"]?)#[\w:.-]+\1\s*\)$/i.test(value);
    const css=(node,pseudo)=>{
      const result=getComputedStyle(node,pseudo),out=[];
      for(const key of properties){
        const value=result.getPropertyValue(key);
        if(/url\s*\(/i.test(value)&&!localPaint(value)){incomplete=true;continue;}
        if(value)out.push(key+":"+value);
      }
      if(/auto|scroll/.test(result.overflow))out.push("overflow:visible");
      return out.join(";");
    };
    for(let i=0;i<from.length;i++){
      // Identity/branch validation at budget boundaries, not a full mounted
      // message scan for every styled descendant of a large visualization.
      signal?.throwIfAborted();if(!block.isConnected)throw Error("Widget detached");
      const el=from[i],copy=to[i];
      if(/^(SCRIPT|STYLE|IFRAME|OBJECT|EMBED|LINK|META|BASE)$/i.test(el.tagName)){copy.remove();incomplete=true;continue;}
      const style=css(el);
      // Do not serialize event handlers, executable links or external pixels.
      for(const attr of [...copy.attributes]){
        if(["href","xlink:href"].includes(attr.name)&&el.tagName.toLowerCase()==="use"&&/^#[\w:.-]+$/.test(attr.value))continue;
        if(/url\s*\(/i.test(attr.value)&&!localPaint(attr.value)){copy.removeAttribute(attr.name);incomplete=true;continue;}
        if(/^on/i.test(attr.name)||["src","srcset","href","xlink:href","action","formaction","class","style"].includes(attr.name)){
          if(el.tagName.toLowerCase()==="use"&&["href","xlink:href"].includes(attr.name))incomplete=true;
          copy.removeAttribute(attr.name);
        }
      }
      copy.setAttribute("style",style);
      // Upstream's learningShot preserves pseudo-element panels and suppresses
      // controls; detached SVG pictures cannot resolve the page's CSS classes.
      if(el.closest("button"))copy.style.visibility="hidden";
      if(el instanceof HTMLElement&&!/^(INPUT|TEXTAREA|SELECT|CANVAS)$/.test(el.tagName)&&!el.closest("button")){
        for(const [pseudo,where] of [["::before","afterbegin"],["::after","beforeend"]]){
          const content=getComputedStyle(el,pseudo).content;
          if(content==="none"||content==="normal")continue;
          const part=document.createElement("span");part.setAttribute("style",css(el,pseudo));
          const text=/^"(.*)"$/.exec(content)?.[1];if(text)part.textContent=text;
          copy.insertAdjacentElement(where,part);
        }
      }
      if(el.tagName==="CANVAS"){
        const img=document.createElement("img");img.style.cssText=style;
        try{const url=el.toDataURL("image/png");if(!url.startsWith("data:image/png;base64,"))throw Error("Empty canvas");img.src=url;}
        catch{incomplete=true;img.alt="[Canvas unavailable]";}
        copy.replaceWith(img);
      }else if(el.tagName==="IMG"){
        if(/^data:image\/(?:png|jpeg|webp|gif);base64,/i.test(el.currentSrc||el.src))copy.setAttribute("src",el.currentSrc||el.src);
        else{copy.remove();incomplete=true;}
      }else if(/^(VIDEO|AUDIO)$/i.test(el.tagName)){copy.remove();incomplete=true;}
      else{
        if(el.tagName==="INPUT"){
          if(["checkbox","radio"].includes(el.type))el.checked?copy.setAttribute("checked",""):copy.removeAttribute("checked");
          else copy.setAttribute("value",el.value);
        }else if(el.tagName==="TEXTAREA")copy.textContent=el.value;
        else if(el.tagName==="OPTION")el.selected?copy.setAttribute("selected",""):copy.removeAttribute("selected");
      }
      if(performance.now()-last>8){await new Promise(r=>setTimeout(r,0));guard();last=performance.now();}
    }
    clone.style.margin="0";clone.style.position="relative";clone.style.left="0";clone.style.top="0";
    const svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><foreignObject width="100%" height="100%"><div xmlns="http://www.w3.org/1999/xhtml">${new XMLSerializer().serializeToString(clone)}</div></foreignObject></svg>`;
    const image=new Image();
    await new Promise((resolve,reject)=>{
      let ended=false;
      const finish=error=>{if(ended)return;ended=true;clearTimeout(timer);signal?.removeEventListener("abort",cancel);image.onload=image.onerror=null;error?reject(error):resolve();};
      const cancel=()=>{finish(signal.reason);image.src="";};
      const timer=setTimeout(()=>finish(Error("Widget decode timed out")),3000);
      signal?.addEventListener("abort",cancel,{once:true});
      image.onload=()=>finish();image.onerror=()=>finish(Error("Widget decode failed"));
      image.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(svg);
    });
    guard();const now=block.getBoundingClientRect();
    if(Math.abs(now.width-rect.width)>1||Math.abs(now.height-rect.height)>1)throw Error("Widget layout changed");
    const canvas=document.createElement("canvas");canvas.width=width*2;canvas.height=height*2;
    const ctx=canvas.getContext("2d");ctx.fillStyle="#fff";ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,0,0,canvas.width,canvas.height);
    const blob=await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(Error("Widget encode timed out")),3000);
      canvas.toBlob(b=>{clearTimeout(timer);b?resolve(b):reject(Error("Widget image unavailable"));},"image/png");
    });
    guard();return {blob,incomplete,text:block.innerText||""};
  }
  async function capture(row,source,options={}){
    const refs=row.nativeWidgets||[],results=[];
    options.signal?.throwIfAborted();options.check?.();
    if(!refs.length)return results;
    const found=options.wait===false?blocks(row,source):await settledBlocks(row,source,options);
    for(const ref of refs){
      if(options.skip?.has(ref.index))continue;
      options.signal?.throwIfAborted();options.check?.();
      const widget=matching(row,ref,found);
      if(!widget||options.inView&&!options.inView(widget)||!ready(widget)){
        results.push({index:ref.index,missing:true});continue;
      }
      try{
        const shot=await picture(widget,{...options,check:()=>{
          options.check?.();
          if(kind(widget)!==ref.kind||!source.visible(widget))
            throw Error("Widget identity changed");
        }});
        options.check?.();
        if(matching(row,ref,blocks(row,source))!==widget||!ready(widget))throw Error("Widget identity changed");
        results.push({index:ref.index,...shot,missing:shot.incomplete});
      }catch(e){
        options.signal?.throwIfAborted();options.check?.();results.push({index:ref.index,missing:true});
      }
    }
    return results;
  }
  // Save-only adaptation of the MIT upstream's progressive viewport sweep:
  // loaded turn geometry, near-target waits, delayed history at the upper edge,
  // then one pass back if hydration moved the target. Never average row heights.
  function session(source,{signal,check=()=>{},order:readOrder=()=>new Map(),progress=()=>{},waitForForeground=false}={}){
    const route=location.pathname,inputs=["wheel","touchstart","pointerdown","keydown"];
    let place,scope,root,order,interrupted=false,closed=false,listening=false;
    const stopped=()=>Object.assign(Error("Native capture stopped"),{code:"NATIVE_CAPTURE_STOPPED"});
    const user=e=>{if(e.isTrusted&&(!e.key||["PageUp","PageDown","Home","End","ArrowUp","ArrowDown"," ","Escape"].includes(e.key)))interrupted=true;};
    const guard=()=>{
      signal?.throwIfAborted();check();
      if(interrupted||closed||location.pathname!==route||document.visibilityState!=="visible")throw stopped();
      if(root&&(!root.isConnected||source.scopeInfo()?.scope!==scope))throw stopped();
    };
    const view=()=>root===document.scrollingElement?{top:0,bottom:innerHeight,height:innerHeight}:root.getBoundingClientRect();
    const inView=node=>{const r=node.getBoundingClientRect(),v=view();return r.bottom>=v.top&&r.top<v.bottom;};
    const extent=()=>Math.max(0,root.scrollHeight-root.clientHeight);
    const bounds=()=>getComputedStyle(root).flexDirection==="column-reverse"?[-extent(),0]:[0,extent()];
    const atEnd=()=>Math.abs(root.scrollTop-bounds()[1])<8;
    const wait=ms=>new Promise((resolve,reject)=>{
      const done=()=>{signal?.removeEventListener("abort",cancel);resolve();};
      const timer=setTimeout(done,ms),cancel=()=>{clearTimeout(timer);signal.removeEventListener("abort",cancel);reject(signal.reason);};
      signal?.addEventListener("abort",cancel,{once:true});
    });
    const identified=node=>[node,...node.querySelectorAll(source.identitySelector)]
      .flatMap(n=>[source.idOf(n),n.getAttribute("data-message-id"),...(n.getAttribute("data-chatgpt-search-message-ids")||"").split(/\s+/)])
      .filter(id=>order.has(id));
    function turns(){
      const turns=source.transcript("[data-turn-key]");
      return (turns.length?turns:source.mounted()).filter(n=>root.contains(n)&&identified(n).length);
    }
    const screenRange=()=>{const at=turns().filter(inView).flatMap(n=>identified(n).map(id=>order.get(id)));
      return at.length?[Math.min(...at),Math.max(...at)]:null;};
    const way=index=>{const here=screenRange();return here&&index>here[1]?1:-1;};
    function start(){
      guard();if(root)return;
      const info=source.scopeInfo();if(!info)throw stopped();scope=info.scope;
      let n=source.transcript("[data-turn-key]")[0]||source.mounted()[0]||scope;
      for(;n&&n!==document.body;n=n.parentElement){
        if(n.scrollHeight>n.clientHeight+2&&/auto|scroll/.test(getComputedStyle(n).overflowY)){root=n;break;}
      }
      root||=document.scrollingElement;if(!root||root.clientHeight<=0)throw stopped();
      order=readOrder();
      for(const name of inputs)document.addEventListener(name,user,{capture:true,passive:true});listening=true;
    }
    function rememberPlace(){
      if(place)return;
      const anchor=turns().find(inView),v=view();
      place={bottom:atEnd(),key:anchor?.getAttribute("data-turn-key"),id:anchor&&identified(anchor)[0],
        offset:anchor?anchor.getBoundingClientRect().top-v.top:0};
      // Without a verified return anchor, do not move the reader elsewhere.
      if(!place.bottom&&!place.id)throw stopped();
    }
    function move(dy){
      guard();rememberPlace();
      // Same native follow-bottom notification as upstream. This event remains
      // untrusted; neither Reader navigation nor capture treats it as user input.
      root.dispatchEvent(new WheelEvent("wheel",{deltaY:dy,deltaMode:0,bubbles:true,cancelable:true}));
      guard();root.scrollBy({top:dy,behavior:"instant"});
    }
    async function step(dir,near){
      const before=root.scrollTop,height=root.scrollHeight;
      move(dir*Math.round(root.clientHeight*.8));await wait(near?450:250);guard();
      if(root.scrollTop!==before||root.scrollHeight!==height)return true;
      // Upstream waits at an unloaded upper edge instead of immediately going
      // the other way. Check both height and identities: equal-height remounts
      // are real progress too, while a CSS animation alone is not.
      const stamp=turns().map(n=>identified(n).join(",")).join("|");
      for(let k=0;k<(dir<0?20:3);k++){
        await wait(200);guard();
        if(root.scrollTop!==before||root.scrollHeight!==height||turns().map(n=>identified(n).join(",")).join("|")!==stamp)return true;
      }
      return false;
    }
    async function read(row){
      const results=new Map(),failed=()=>row.nativeWidgets.map(r=>results.get(r.index)||{index:r.index,missing:true});
      const wanted=row.nativeWidgets.filter(r=>r.kind),attempts=new Map(),deadlines=new Map();
      if(!wanted.length)return failed();
      let remaining=60000;
      while(remaining>0){
        signal?.throwIfAborted();check();
        if(interrupted||closed||location.pathname!==route)return failed();
        if(document.visibilityState!=="visible"){
          // Already painted widgets need no foreground scroll. A direct save
          // may wait for its own tab to render the rest; batch jobs keep moving.
          for(const shot of await capture(row,source,{signal,check,wait:false,skip:new Set(results.keys())}))
            if(shot.blob)results.set(shot.index,shot);
          if(!waitForForeground||wanted.every(ref=>results.has(ref.index)))return failed();
          progress({waiting:true,captured:results.size,total:row.nativeWidgets.length});
          await new Promise((resolve,reject)=>{
            const cleanup=()=>{document.removeEventListener("visibilitychange",visible);signal?.removeEventListener("abort",abort);};
            const abort=()=>{cleanup();reject(signal.reason);};
            const visible=()=>{if(document.visibilityState==="visible"){cleanup();resolve();}};
            document.addEventListener("visibilitychange",visible);signal?.addEventListener("abort",abort,{once:true});
            if(signal?.aborted)abort();else visible();
          });
          progress({captured:results.size,total:row.nativeWidgets.length});
        }
        const started=performance.now();
        try{
          start();
          async function take(){
            guard();const skip=new Set([...results.keys(),...[...attempts].filter(([,n])=>n>=3).map(([i])=>i)]);
            const before=blocks(row,source),readyBefore=new Set(row.nativeWidgets.filter(ref=>{
              const block=matching(row,ref,before);return block&&inView(block)&&ready(block);
            }).map(r=>r.index));
            for(const shot of await capture(row,source,{signal,check:guard,inView,skip,deadlines})){
              if(shot.blob)results.set(shot.index,shot);
              else if(readyBefore.has(shot.index))attempts.set(shot.index,(attempts.get(shot.index)||0)+1);
            }
            progress({captured:results.size,total:row.nativeWidgets.length});
            return wanted.every(r=>results.has(r.index));
          }
          if(await take())return failed();
          const index=order.get(row.id),first=way(index),ways=[first,-first,first];
          for(const dir of ways){
            for(let i=0;i<400&&performance.now()-started<remaining;i++){
              guard();if(wanted.every(r=>results.has(r.index)||(attempts.get(r.index)||0)>=3))return failed();
              // A real target shell beyond the next viewport can be approached
              // directly. Its identity is rechecked by capture after hydration.
              const shell=turns().find(n=>identified(n).includes(row.id));
              const delta=shell?shell.getBoundingClientRect().top-view().top-root.clientHeight*.1:0;
              if(shell&&Math.sign(delta)===dir&&Math.abs(delta)>root.clientHeight*.8){move(delta);await wait(450);guard();}
              else {
                const here=screenRange(),near=!here||index===undefined||index>=here[0]&&index<=here[1]||blocks(row,source).some(inView);
                if(!await step(dir,near)){if(await take())return failed();break;}
              }
              if(await take())return failed();
            }
          }
          return failed();
        }catch(e){
          if(e.code!=="NATIVE_CAPTURE_STOPPED")throw e;
          if(document.visibilityState==="visible"||!waitForForeground)return failed();
        }finally{remaining-=performance.now()-started;}
      }
      return failed();
    }
    async function restore(){
      if(!place)return;guard();const started=performance.now();
      if(place.bottom){
        let held=0;
        for(let i=0;i<30;i++){
          guard();if(!atEnd())move(bounds()[1]-root.scrollTop);
          const height=root.scrollHeight;await wait(150);guard();
          if(atEnd()&&root.scrollHeight===height){if(++held>=4)return;}else held=0;
        }
      }
      const first=way(order.get(place.id));let held=0;
      for(const dir of [first,-first])for(let i=0;i<400&&performance.now()-started<60000;i++){
        guard();const anchors=turns().filter(n=>place.key?n.getAttribute("data-turn-key")===place.key&&identified(n).includes(place.id):identified(n).includes(place.id));
        if(anchors.length===1){
          const dy=anchors[0].getBoundingClientRect().top-view().top-place.offset;
          if(Math.abs(dy)>1){move(dy);held=0;}else if(++held>=3)return;
          await wait(150);continue;
        }
        if(!await step(dir,false))break;
      }
    }
    return {capture:read,async close(){
      try{if(!interrupted&&!signal?.aborted&&location.pathname===route&&document.visibilityState==="visible")await restore();}
      catch(e){if(e.code!=="NATIVE_CAPTURE_STOPPED")throw e;}
      finally{closed=true;if(listening)for(const name of inputs)document.removeEventListener(name,user,true);}
    }};
  }
  return {capture,picture,session};
})();
