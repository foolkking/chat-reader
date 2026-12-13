// Lightweight reading/navigation fallback. Save-only static-capture.js renders in
// an isolated extension sandbox; no DIL program/raw code is sent to Reader.
globalThis.ReaderVisible = (row, parser) => {
  if (!row.dil) return {body:row.mdEscaped ?? row.md, missing:false};
  const fallback=row.dil.fallbackMarkdown;
  if (typeof fallback !== "string" || !fallback.trim()) return {body:"[Interactive content unavailable]",missing:true};
  return {body:parser.normalizeText(fallback,{escapeHtml:true}).md,missing:false};
};

// One plan per message, shared by live/excerpt capture and local ZIP imports.
// Keep Markdown offsets separate from decoded identities and from card URLs.
globalThis.ReaderVisible.assetPlan = (body,jobs,api) => {
  const links=[...api.sandboxLinks(body)],sandbox=new Map(),results=new Map();
  for(const [src,info] of jobs){
    if(!info.sandbox)continue;
    if(sandbox.has(info.ref))jobs.delete(src);
    else sandbox.set(info.ref,info);
  }
  for(const {ref,image} of links){
    if(sandbox.has(ref)){
      if(image)sandbox.get(ref).image=true;
      continue;
    }
    const info={ref,name:ref.split("/").pop(),image,sandbox:true};
    sandbox.set(ref,info);
    jobs.set("sandbox:"+ref,info);
  }
  return {
    set(info,path){results.set(info,path);},
    render(textOnly){
      const replacement=path=>path?"]("+path+")":textOnly?"] [text only]":"] [unavailable]";
      const used=new Set(),parts=[];let offset=0;
      for(const {ref,start,end} of links){
        const info=sandbox.get(ref);
        parts.push(body.slice(offset,start),replacement(results.get(info)));
        used.add(info);offset=end;
      }
      parts.push(body.slice(offset));let output=parts.join("");
      for(const [src,info] of jobs){
        if(used.has(info))continue;
        const path=results.get(info),link="]("+src+")";
        if(!info.sandbox&&output.includes(link))output=output.split(link).join(replacement(path));
        else if(path)output+="\n\n["+(info.image?"Image":"File")+"]("+path+")";
      }
      return output;
    }
  };
};
