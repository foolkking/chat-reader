// Opaque origin, no extension APIs, no network. Only a private one-shot channel.
// Compiled DIL runs in a terminable Worker, not on the source/extension UI thread.
(()=>{
  "use strict";
  const render=globalThis.ChatExportDilRender;
  ChatExportI18n.setLocale("en");
  function evaluateWorker(){
    const send=postMessage.bind(globalThis),evaluate=ChatExportDilRender.evaluate;
    onmessage=({data:{dil,words,variants}})=>{
      globalThis.ChatExportI18n={
        t(key,...args){
          let value=words.words[key]??key;
          if(typeof value==="object")value=value[new Intl.PluralRules("en").select(args.find(a=>typeof a==="number")??0)]??value.other;
          return String(value).replace(/\{(\d+)\}/g,(all,i)=>args[i]===undefined?all:String(args[i]));
        },cjkFonts:()=>words.fonts
      };
      const execute=(code,scope)=>Function(...Object.keys(scope),code)(...Object.values(scope));
      try{
        if(variants)send({variants:ChatExportDilRender.stateVariants(dil,execute)});
        else{
          // An unsupported operation after DIL.render must not discard the
          // frame already produced. evaluate itself still rejects an empty tree.
          let missing=false;
          const tree=evaluate(dil,(code,scope)=>{try{execute(code,scope);}catch{missing=true;}});
          send({tree,missing});
        }
      }catch{
        // Same fallback as the original ZIP's renderStatic/rescueMd: recover
        // resolved questions/options and authored words without running the
        // failed program again. Keep this work inside the terminable Worker.
        let rescued=null;try{rescued=ChatExportDilRender.rescued(dil);}catch{}
        send({failed:true,rescued});
      }
    };
  }
  function evaluate(dil,variants=false){
    return new Promise(resolve=>{
      const url=URL.createObjectURL(new Blob([render.source(),`\n(${evaluateWorker})();`],{type:"text/javascript"}));
      let done=false,worker,timer;
      const finish=value=>{if(done)return;done=true;clearTimeout(timer);worker?.terminate();URL.revokeObjectURL(url);resolve(value);};
      try{
        worker=new Worker(url);timer=setTimeout(()=>finish({failed:true}),2000);
        worker.onmessage=e=>finish(e.data);worker.onerror=e=>{e.preventDefault();finish({failed:true});};
        worker.postMessage({dil,words:render.pageText(),variants});
      }catch{finish({failed:true});}
    });
  }
  // Never load external pixels in the sandbox or let an SVG/CSS URL bypass the
  // source's authenticated attachment pipeline. Unsupported media stay explicit.
  function prepareTree(tree){
    let missing=false,hasImages=false;
    const walk=node=>{
      if(!node||typeof node!=="object")return node;
      if(Array.isArray(node))return node.map(walk);
      // Compiled functions are stripped by evaluate; literal SVG event strings
      // also must never execute when toHtml lays out a card on this UI thread.
      const props={...node.props};
      for(const key of Object.keys(props))if(/^on/i.test(key)||["srcdoc","action","formaction"].includes(key)){
        delete props[key];missing=true;
      }
      node={...node,props};
      if(node.type==="image"&&!/^data:image\/(?:png|jpeg|webp|gif);base64,/i.test(node.props?.data||node.props?.src||"")){
        missing=true;return {type:"text",props:{},children:["[Image unavailable]"]};
      }
      if(node.type==="image"){
        hasImages=true;return {...node,props:{...node.props,data:node.props.data||node.props.src},children:[]};
      }
      // This slot is resolved against the source page (or reported missing by
      // the local-package adapter), never painted as an empty card.
      if(node.type==="learning-image")return node;
      if(node.type==="map-image"){
        missing=true;return {type:"text",props:{},children:["[Interactive image unavailable]"]};
      }
      return {...node,children:(node.children||[]).map(walk)};
    };
    const result=walk(tree);return {tree:result,missing,hasImages};
  }
  function staticApp(block){
    // An opaque iframe is a privilege boundary, not a CPU boundary: Chromium
    // may run srcdoc JS on the parent's thread. Never run authored AppBlock JS.
    const doc=new DOMParser().parseFromString(block.content,"text/html");
    let missing=false;
    for(const node of doc.querySelectorAll("script,iframe,object,embed,link,meta,base,video,audio,canvas")){
      missing=true;node.remove();
    }
    for(const el of doc.querySelectorAll("*"))for(const attr of [...el.attributes]){
      if(/^on/i.test(attr.name)||["srcdoc","action","formaction","href","xlink:href","srcset"].includes(attr.name)||
          attr.name==="src"&&!/^data:image\/(?:png|jpeg|webp|gif);base64,/i.test(attr.value)){
        missing=true;el.removeAttribute(attr.name);
      }
    }
    return {block:{...block,content:doc.documentElement.outerHTML},missing};
  }
  function appMarkup(block){
    // Retain the original page's html/body classes, inline styles and selectors
    // when moving static AppBlock content into the script-disabled layout frame.
    const doc=new DOMParser().parseFromString(render.standaloneHtml(block),"text/html");
    const outer=doc.createElement("div"),body=doc.createElement("div"),style=doc.createElement("style");
    for(const [source,dest,cls] of [[doc.documentElement,outer,"ab-html"],[doc.body,body,"ab-body"]]){
      for(const attr of [...source.attributes])dest.setAttribute(attr.name,attr.value);
      dest.classList.add(cls);
    }
    style.textContent=[...doc.querySelectorAll("style")].map(s=>s.textContent).join("\n")
      .replace(/(^|[\s,}])html(?=[\s,{.:#[])/g,"$1.ab-html").replace(/(^|[\s,}])body(?=[\s,{.:#[])/g,"$1.ab-body");
    doc.querySelectorAll("style").forEach(s=>s.remove());
    body.append(...doc.body.childNodes);outer.append(style,body);
    return outer.outerHTML;
  }
  async function snapshot(dil,textOnly,images,publish,progress,raster){
    const blocks=render.appBlocks(dil,dil.contentReferences);
    progress({stage:"card-text"});
    const evaluated=await evaluate(dil);
    // Upstream warns on an unknown component even when its readable props can
    // be recovered. Preserve those words, but do not certify its full content.
    let missing=!evaluated?.tree||!!evaluated.missing||render.unknownComponents(evaluated?.tree).length>0,cards=false;
    if(!evaluated?.tree){
      if(dil.fallbackMarkdown?.trim())publish({kind:"md",md:dil.fallbackMarkdown,missing:true});
      const rescued=evaluated?.rescued;
      if(rescued){
        const safe=prepareTree(render.withImages(rescued.tree,images)),words=Array.isArray(rescued.words)?rescued.words.filter(w=>typeof w==="string"):[];
        // Run literals through upstream plain-text escaping rather than making
        // executable Markdown/HTML out of strings recovered from source code.
        const body=[safe.tree?render.toMarkdown(safe.tree):"",...words.map(w=>"- "+render.toMarkdown({type:"text",props:{},children:[w]}))].filter(Boolean).join("\n\n");
        if(body)publish({kind:"md",md:"> [!note]- Recovered card content\n"+body.split("\n").map(l=>l?"> "+l:">").join("\n"),missing:true});
      }
    }
    // A widget's source is not prose; neither compiled JS nor AppBlock HTML is exported.
    const widget=id=>blocks.some(b=>b.invocationId===id)?"":"[Interactive widget unavailable]";
    const segments=render.segments(evaluated?.tree).map(segment=>({segment,safe:prepareTree(render.withImages(segment.tree,images))}));
    const total=textOnly?0:segments.filter(({segment,safe})=>segment.kind==="card"||safe.hasImages).length+blocks.length;
    let done=0;
    for(const {segment,safe} of segments){
      const part={kind:safe.hasImages?"card":segment.kind,
        md:render.toMarkdown(safe.tree,{widget}).replace(/!\[([^\]]*)\]\(data:image\/[^)]*\)/gi,"$1")};
      part.missing=!textOnly&&safe.missing;
      if(part.md.includes("[Interactive widget unavailable]"))part.missing=true;
      if(part.kind==="card"&&!textOnly){
        progress({stage:"card-render",done,total});
        // As upstream redrawCards does, retry a transient drawing failure up to
        // three times. Reuse the same tree: never replace a good frame with one
        // from a different execution/state, and keep every finished segment.
        for(let attempt=0;attempt<3;attempt++){
          try{
            const shot=await raster({kind:"card",html:`<style>${render.CARD_CSS}</style><div class="dil-root">${render.toHtml(safe.tree,{cardSnapshot:true})}</div>`});
            Object.assign(part,shot);part.missing||=shot.incomplete;break;
          }
          catch{if(attempt===2)part.missing=true;else await new Promise(r=>setTimeout(r,100));}
        }
      }
      missing||=part.missing;cards||=part.kind==="card";publish(part);
      if(part.kind==="card"&&!textOnly)progress({stage:"card-render",done:++done,total});
    }
    if(cards){
      progress({stage:"card-states"});
      const extra=await evaluate(dil,true);
      if(Array.isArray(extra?.variants)){
        for(const item of extra.variants){
          if(typeof item.md!=="string"||!item.md.trim())continue;
          const md=item.md.replace(/!\[[^\]]*\]\(((?:https?:|data:)[^)]*)\)/gi,(whole,src)=>{
            if(Object.hasOwn(images,src))return whole;
            missing||=!textOnly;return textOnly?"[Image: text only]":"[Image unavailable]";
          });
          publish({kind:"md",md:"> [!note]- Card content in other states\n> **"+
            render.toMarkdown({type:"text",props:{},children:[item.label||""]})+"**\n>\n"+
            md.split("\n").map(l=>l?"> "+l:">").join("\n")});
        }
      }else missing=true;
    }
    for(const block of blocks){
      const title=String(block.title||"").replace(/[\r\n[\]<>]/g," ").trim();
      const part={kind:"app",md:title?`[Interactive app: ${title}]`:"[Interactive app]"};
      if(!textOnly)progress({stage:"card-render",done,total});
      if(textOnly)part.missing=true;
      else try{
        const safe=staticApp(block),shot=await raster({kind:"app",html:appMarkup(safe.block)});Object.assign(part,shot);
        if(shot.text?.trim())part.md=shot.text;
        part.missing=!!(safe.missing||shot.cropped||shot.incomplete);
      }catch{part.missing=true;}
      missing||=part.missing;publish(part);
      if(!textOnly)progress({stage:"card-render",done:++done,total});
    }
    return {missing};
  }
  let used=false;
  addEventListener("message",async e=>{
    if(used||e.source!==parent||e.data?.type!=="reader-static"||!e.ports?.[0])return;
    used=true;const port=e.ports[0];let sequence=0,pending=null;
    port.onmessage=({data})=>{
      if(!pending||data?.rastered!==pending.id)return;
      const {resolve,reject}=pending;pending=null;
      data.failed?reject(Error("Static preview unavailable")):resolve(data.shot);
    };
    const raster=packet=>new Promise((resolve,reject)=>{
      const id=++sequence;pending={id,resolve,reject};port.postMessage({raster:{id,...packet}});
    });
    try{
      const result=await snapshot({...e.data.dil,fallbackMarkdown:typeof e.data.fallbackMarkdown==="string"?e.data.fallbackMarkdown:""},!!e.data.textOnly,e.data.images||{},p=>{
        // Completed segments extend the wait budget; an unusually long answer
        // isn't rejected merely for containing many individually healthy cards.
        // Programs stay in this opaque sandbox. Only inert markup for layout,
        // text and PNGs cross the private port; no source-authored JS executes.
        const part={kind:p.kind,md:p.md,missing:!!p.missing,...(p.png?{png:p.png}:{})};
        port.postMessage({part},p.png?[p.png]:[]);
      },progress=>port.postMessage({progress}),raster);
      port.postMessage({done:true,missing:result.missing});
    }catch{port.postMessage({done:true,missing:true});}
    finally{port.close();}
  });
})();
