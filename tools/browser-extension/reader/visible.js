// Lightweight reading/navigation fallback. Save-only static-capture.js renders in
// an isolated extension sandbox; no DIL program/raw code is sent to Reader.
globalThis.ReaderVisible = (row, parser) => {
  if (!row.dil) return {body:row.mdEscaped ?? row.md, missing:false};
  const fallback=row.dil.fallbackMarkdown;
  if (typeof fallback !== "string" || !fallback.trim()) return {body:"[Interactive content unavailable]",missing:true};
  return {body:parser.normalizeText(fallback,{escapeHtml:true}).md,missing:false};
};

// Check the final body using Reader's narrower reference grammar. It also
// sees definitions and HTML attributes, and skips the targets in code. A
// late screenshot after an unfinished fence must still have a visible owner.
function bindReaderAssets(body,assets,api,losses){
  if(!assets.size&&!/(?:assets\/|cr-asset:|cr-archive-member:)/.test(body))return body;
  const missing=new Set(assets),parts=[];
  const reference=/(?:!?\[[^\]\r\n]*\]\(\s*|^[ \t]*\[[^\]\r\n]+\]:\s*|(?:src|href)\s*=\s*["'])((?:assets\/|cr-asset:|cr-archive-member:)[^"'\s)>]*)(?:\s*(?:["'][^"']*["'])?\s*\)|(?:\s+["'(].*)?$|["'])/dgim;
  let offset=0;
  for(const match of api.proseMatches(body,reference,1)){
    const target=match[1];
    if(assets.has(target)){missing.delete(target);continue;}
    if(!/^(?:assets\/|cr-asset:|cr-archive-member:)/.test(target))continue;
    // Never let a user-supplied reference claim a Reader object.
    parts.push(body.slice(offset,match.index),"[unavailable]");
    offset=match.index+match[0].length;
    if(losses)losses.links++;
  }
  if(offset)body=parts.join("")+body.slice(offset);
  if(!missing.size)return body;
  return Array.from(missing,path=>`[${api.archiveName(path.split("/").pop())}](${path})`).join("\n\n")+"\n\n"+body;
}

// One ordered pass over the links. Repeated appearances keep their own
// labels/positions, but share one download within their source scope.
globalThis.ReaderVisible.assetPlan = (body,jobs,api,stored=new Set()) => {
  const links=[],sandbox=new Map(),results=new Map(),remote=new Map();
  for(const [src,info] of jobs){
    if(info.url)remote.set(src.replace(/[()\s<>]/g,c=>encodeURIComponent(c).replace("(","%28").replace(")","%29")),info);
    if(!info.sandbox)continue;
    if(sandbox.has(info.ref))jobs.delete(src);
    else {info.written=src.slice(8);sandbox.set(info.ref,info);}
  }
  for(const link of api.resourceLinks(body)){
    const {target,image}=link;
    let info=jobs.get(target)||remote.get(target);
    if(target.startsWith("sandbox:")){
      const written=target.slice(8),ref=api.sandboxPath(written);
      // Invalid paths are never resource candidates. Keep the label visible,
      // but neither attempt the path nor count it as a failed file transfer.
      if(!ref){links.push({...link,invalid:true});continue;}
      info=sandbox.get(ref);
      if(!info){
        info={ref,written,name:ref.split("/").pop(),image,sandbox:true};
        sandbox.set(ref,info);jobs.set("sandbox:"+ref,info);
      }else if(image)info.image=true;
    }else if(!info&&image&&/^https?:\/\//i.test(target)){
      const ref=api.pictureUrl(target);
      if(ref){
        info=remote.get(ref);
        if(!info){
          info={ref,image:true,url:true};
          remote.set(ref,info);jobs.set(target,info);
        }
      }
    }else if(!info&&(!api.archiveTarget(target)||stored.has(target)))continue;
    links.push({...link,info});
  }
  return {
    set(info,path){results.set(info,path);},
    render(textOnly,losses){
      const used=new Set(),parts=[];let offset=0;
      for(const link of links){
        const {open,image,end,info}=link,path=results.get(info);
        let name=api.archiveLabel(body.slice(open+(image?2:1),link.start)).replace(/\|/g,"&#124;");
        if(!info&&!link.invalid&&!textOnly&&losses)losses.links++;
        if(!name)name=image?"Image":"File";
        parts.push(body.slice(offset,open),path?(image?"!":"")+"["+name+"]("+path+")":
          "["+name+"] "+(textOnly?"[text only]":"[unavailable]"));
        used.add(info);offset=end;
      }
      parts.push(body.slice(offset));
      for(const info of jobs.values()){
        if(used.has(info))continue;
        const path=results.get(info);
        if(path)parts.push("\n\n["+(info.image?"Image":"File")+"]("+path+")");
      }
      const output=parts.join("").replace(/https?:\/\/[^\s)<>]*(?:[?&](?:x-amz-signature|x-goog-signature|sig|access_token)=)[^\s)<>]*/gi,
        ()=>{if(losses)losses.links++;return "[temporary link omitted]";});
      const assets=new Set(stored);
      for(const path of results.values())if(path)assets.add(path);
      return bindReaderAssets(output,assets,api,losses);
    }
  };
};
