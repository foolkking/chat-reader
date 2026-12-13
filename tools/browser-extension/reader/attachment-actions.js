// Single-file reading actions. No Reader credential, source body, or signed URL is persisted.
globalThis.ReaderAttachments = (() => {
  const bytes=value=>Number.isSafeInteger(value)&&value>=0?value:undefined;
  const identity=value=>typeof value==="string"&&/^[\w-]{1,128}$/.test(value);
  // Compare only identity fields actually returned by this source session. A
  // missing account field is not a guessed/default Reader workspace identity.
  const sessionIdentity=session=>identity(session?.user?.id)?JSON.stringify([session.user.id,session.account?.id??null]):null;
  function descriptor(value){
    if(value?.kind==="file"&&identity(value.ref))return {kind:"file",ref:value.ref};
    if(value?.kind==="sandbox"&&globalThis.FastTextExporter.validSandboxPath(value.ref))return {kind:"sandbox",ref:value.ref};
    return null;
  }
  function filename(value){
    let name=String(value||"attachment").normalize("NFC").split(/[\\/]/).pop()
      .replace(/[<>:"|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g,"-").replace(/^[. ]+|[. ]+$/g,"")||"attachment";
    if(/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(name))name="_"+name;
    const suffix=name.match(/\.[a-z0-9]{1,12}$/i)?.[0]||"";
    return Array.from(suffix?name.slice(0,-suffix.length):name).slice(0,100).join("")+suffix;
  }
  function downloadUrl(value){
    if(typeof value!=="string"||/[\x00-\x20\x7f]/.test(value))throw Error("unsafe-url");
    const u=new URL(value,"https://chatgpt.com");
    if(u.protocol!=="https:"||u.username||u.password||u.port||u.hash)throw Error("unsafe-url");
    const local=u.origin==="https://chatgpt.com"&&(/^\/backend-api\/files\//.test(u.pathname)||u.pathname==="/backend-api/estuary/content");
    if(!local&&!/(?:^|\.)(?:oaiusercontent\.com|oaistatic\.com|openai\.com)$/.test(u.hostname))throw Error("unsafe-url");
    return u.href;
  }
  function list(raw){
    const api=globalThis.FastTextExporter,index=globalThis.ReaderPageIndex;
    if(!raw)return [];
    const assets=api.assetsOf(raw),attached=new Map((raw.metadata?.attachments||[]).map(a=>[a.id,a]));
    assets.images=assets.images?.map(image=>{const a=attached.get(image.fileId);return {...image,
      ...(bytes(a?.size)!==undefined?{size:a.size}:{}),...(typeof a?.name==="string"?{name:a.name.split("/").pop()}: {})};});
    const files=index.assetFiles(assets),seen=new Set();
    for(const file of files){if(identity(file.id))file.download={kind:"file",ref:file.id};}
    const dil=raw.metadata?.model_dil_v2,parts=raw.content?.content_type==="code"?[]:raw.content?.parts??[raw.content?.text];
    const texts=[...(Array.isArray(parts)?parts:[]).map(p=>typeof p==="string"?p:p?.text),dil?.fallbackMarkdown].filter(v=>typeof v==="string");
    const add=(ref,name,image)=>{
      if(!ref||seen.has(ref))return;seen.add(ref);
      files.push({id:ref,name:name||ref.split("/").pop(),type:image?"image":"file",download:{kind:"sandbox",ref}});
    };
    // Only linked source paths, not prose/code examples; full conversion is still demand-driven.
    for(const text of texts)for(const link of api.sandboxLinks(text))add(link.ref,null,link.image);
    if(dil)for(const item of api.cardResources({dil}))if(item.sandbox)add(item.ref,item.name,item.image);
    const occurrences=new Map();
    return files.map(file=>{const occurrence=occurrences.get(file.name)||0;occurrences.set(file.name,occurrence+1);return {...file,occurrence};});
  }
  function formatSize(size){
    if(bytes(size)===undefined)return "";
    if(size<1024)return `${size} B`;
    const units=["KiB","MiB","GiB","TiB"];let n=size/1024,i=0;
    while(n>=1024&&i<units.length-1){n/=1024;i++;}
    return `${n.toFixed(n<10?1:0)} ${units[i]}`;
  }
  async function resolve({file,messageId,conversationId,request,signal,check=()=>{},validateSession}){
    const target=descriptor(file?.download);
    if(!target||!identity(messageId)||!identity(conversationId))throw Error("unavailable");
    const boundary=()=>{signal?.throwIfAborted();check();};
    boundary();
    const auth=await request("/api/auth/session",{credentials:"same-origin",signal});boundary();
    if(!auth.ok)throw Error([401,403].includes(auth.status)?"login":"network");
    const session=await auth.json();boundary();
    if(!session.accessToken)throw Error("login");
    if(validateSession)await validateSession(session);boundary();
    const options={credentials:"same-origin",headers:{Authorization:`Bearer ${session.accessToken}`},signal};
    let meta;
    if(target.kind==="sandbox")meta=await request(`/backend-api/conversation/${encodeURIComponent(conversationId)}/interpreter/download?message_id=${encodeURIComponent(messageId)}&sandbox_path=${encodeURIComponent(target.ref)}`,options);
    else{
      meta=await request(`/backend-api/files/download/${encodeURIComponent(target.ref)}?conversation_id=${encodeURIComponent(conversationId)}&inline=false`,options);boundary();
      if(meta.status===404)meta=await request(`/backend-api/files/${encodeURIComponent(target.ref)}/download`,options);
    }
    boundary();if(!meta.ok)throw Error([401,403].includes(meta.status)?"login":meta.status===404?"unavailable":"network");
    const metadata=await meta.json();boundary();
    return {url:downloadUrl(metadata.download_url),filename:filename(file.name||target.ref)};
  }
  return {bytes,sessionIdentity,descriptor,filename,downloadUrl,list,formatSize,resolve};
})();
