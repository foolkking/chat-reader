(function(root) {
  'use strict';
  const I18n = root.ChatExportI18n || (typeof module !== 'undefined' ? require('./i18n.js') : null), t = I18n.t;
  const error = (message,code,status) => { throw Object.assign(Error(message),code?{code,...(status?{status}:{})}:{}); };
  // JSON objects are unordered. Ignore only well-shaped diagnostic request labels and
  // record touch times, never source chronology, branch, visibility, unknown fields or arrays.
  function equalPageValue(left,right,message=false) {
    const pending=[[left,right,message?1:0]],object=v=>v!==null&&typeof v==="object";
    while(pending.length){
      const [a,b,level]=pending.pop();if(a===b)continue;
      if(!object(a)||!object(b)||Array.isArray(a)!==Array.isArray(b))return false;
      if(Array.isArray(a)&&a.length!==b.length)return false;
      const ignored=(k,v)=>level===1&&k==="update_time"&&(v==null||Number.isFinite(v))||
        level===2&&k==="request_id"&&(v==null||typeof v==="string");
      for(const k of new Set([...Object.keys(a),...Object.keys(b)])){
        if(ignored(k,a[k])&&ignored(k,b[k]))continue;
        if(level===1&&k==="metadata"&&(a[k]==null||object(a[k]))&&(b[k]==null||object(b[k]))){
          pending.push([a[k]??{},b[k]??{},2]);continue;
        }
        if(!Object.hasOwn(a,k)||!Object.hasOwn(b,k))return false;
        if(a[k]!==b[k])pending.push([a[k],b[k],0]);
      }
    }
    return true;
  }
  function samePageRecord(left,right){
    if(!equalPageValue(left.message??left,right.message??right,true))return false;
    const a=left.message?left:{},b=right.message?right:{};
    for(const key of new Set([...Object.keys(a),...Object.keys(b)])){
      if(key!=="message"&&(!Object.hasOwn(a,key)||!Object.hasOwn(b,key)||!equalPageValue(a[key],b[key])))return false;
    }
    return true;
  }
  // Uploaded and generated images point at the files service, e.g.
  // file-service://file-abc or sediment://file_abc.
  const fileIdOf = pointer => typeof pointer === 'string' ? pointer.match(/^(?:file-service|sediment):\/\/([\w-]+)$/)?.[1] || null : null;
  const fence = text => {
    let width = 3;
    for (const match of text.matchAll(/`+/g)) width = Math.max(width, match[0].length + 1);
    return '`'.repeat(width);
  };
  function textOf(message, warnings, onImageWarning) {
    const content = message.content || {};
    const fallback = message.metadata?.model_dil_v2?.fallbackMarkdown;
    if (content.content_type !== 'code' && typeof fallback === 'string' && fallback.trim()) {
      // Restore original code whitespace only when every nonblank code line is
      // identical. A different program in fallback is never guessed/replaced.
      const raw=(content.parts || []).filter(p=>typeof p==='string').join('\n');
      const blocks=[...raw.matchAll(/(^[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?^[ \t]*\2[ \t]*(?=\n|$))/gm)].map(m=>m[0]);
      const sameLines=value=>value.split('\n').filter(line=>line.trim()).join('\n');
      return fallback.replace(/(^[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?^[ \t]*\2[ \t]*(?=\n|$))/gm,block=>blocks.find(original=>sameLines(original)===sameLines(block)) || block);
    }
    if (['user_editable_context','model_editable_context'].includes(content.content_type)) return '';
    const parts = content.parts || (typeof content.text === 'string' ? [content.text] : []);
    const text = parts.map((part,index) => {
      if (typeof part === 'string') return part;
      if (typeof part?.text === 'string') return part.text;
      const fileId = fileIdOf(part?.asset_pointer);
      if (fileId) {
        // A following image must not become another row of a Markdown table.
        const prev=parts[index-1];
        const afterTable=/\|[^\n]*$/.test(typeof prev==='string'?prev:prev?.text||'');
        return `${afterTable?'\n':''}![${t('md.image')}](asset:${fileId})`;
      }
      if(part?.content_type==='image_asset_pointer'||part?.asset_pointer)onImageWarning?.();
      warnings.push(`${message.id}: ${t('warn.nonText', part?.content_type || 'unknown')}`);
      return '';
    }).filter(Boolean).join('\n');
    if (!text && content.content_type && !['text','multimodal_text','code'].includes(content.content_type)) warnings.push(`${message.id}: ${t('warn.noText', content.content_type)}`);
    if (content.content_type === 'code' && text) return `${fence(text)}${/^[\w+-]+$/.test(content.language || '') ? content.language : ''}\n${text}\n${fence(text)}`;
    return text;
  }
  const cell = value => String(value ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\|/g,'&#124;').replace(/\r?\n/g,'<br>');
  // Reader has no HTML widget runtime in its capture world. Keep the values
  // that a plain reply's placeholder actually represents, never the program.
  const scalar = v => ['number','string','boolean'].includes(typeof v) ? String(v) : '';
  const lineText = v => scalar(v).replace(/[\r\n]+/g,' ').trim();
  function chartText(chart) {
    const rows=chart?.data;
    if(!Array.isArray(rows)||!rows.length||!rows.every(r=>r&&typeof r==='object'))return '';
    const xKey=chart.xKey||chart.nameKey||Object.keys(rows[0])[0];
    if(typeof xKey!=='string')return '';
    let series=Array.isArray(chart.series)?chart.series.filter(s=>typeof s?.dataKey==='string'):[];
    if(!series.length)series=Object.keys(rows[0]).filter(k=>k!==xKey&&typeof rows[0][k]==='number').map(dataKey=>({dataKey}));
    if(!series.length)return '';
    const cols=[{dataKey:xKey},...series], meta=chart.meta||{};
    const row=values=>'| '+values.map(v=>cell(v)).join(' | ')+' |';
    const table=[row(cols.map(c=>lineText(c.label)||c.dataKey)),row(cols.map(()=>'---')),
      ...rows.map(r=>row(cols.map(c=>scalar(r[c.dataKey])+scalar(c.valueSuffix))))].join('\n');
    return [lineText(meta.title),lineText(meta.description),table,lineText(meta.footer)].filter(Boolean).join('\n\n');
  }
  function plainWidget(r, missing){
    const d=r.data||{}, kind=d.widget_type||r.category;
    if(kind==='code_block'&&typeof d.content==='string'){
      const ticks=fence(d.content),lang=typeof d.language==='string'&&/^[\w+#.-]+$/.test(d.language)?d.language:'';
      return `${ticks}${lang}\n${d.content.replace(/\n$/,'')}\n${ticks}`;
    }
    if(kind==='writing_block'&&typeof d.content==='string')
      return [lineText(d.subject),d.content].filter(Boolean).join('\n\n');
    if(r.category==='learning_block'&&typeof d.content==='string')return `$$\n${d.content}\n$$`;
    if(r.category==='visualization'||kind==='charts_widget_v2'){
      const table=chartText(d.content);
      if(table)return table;
    }
    if(r.category==='map'&&Array.isArray(d.points)){
      const list=d.points.map(p=>{
        const e=p?.entity,lat=p?.latitude??e?.latitude,lng=p?.longitude??e?.longitude;
        const position=Number.isFinite(lat)&&Number.isFinite(lng)?`${lat}, ${lng}`:'';
        return [p?.name||e?.name,p?.category||e?.categories?.[0],p?.address||e?.address,position,p?.description||e?.description]
          .map(lineText).filter(Boolean).join(' · ');
      }).filter(Boolean);
      if(list.length){missing();return list.map(s=>'- '+s).join('\n');}
    }
    missing();
    return `[${lineText(d.title)||lineText(kind)||'Interactive content'} unavailable]`;
  }
  // A saved code edit is authoritative only for an identified, closed block.
  // Do not guess block numbers across nested lists, quotes or incomplete fences.
  function editedCode(text,edits){
    if(!edits||typeof edits!=='object'||!text.includes('```')&&!text.includes('~~~'))return text;
    const lines=text.split('\n'),out=[];let n=0;
    for(let i=0;i<lines.length;i++){
      const open=/^(`{3,}|~{3,})([^`]*)$/.exec(lines[i]);
      if(!open){
        if(/^\s*(?:(?:>|[-*+]|\d+[.)])\s*)*(?:`{3,}|~{3,})/.test(lines[i]))return text;
        out.push(lines[i]);continue;
      }
      const mark=open[1],end=new RegExp('^'+mark[0]+'{'+mark.length+',}[ \\t]*\\r?$');
      let j=i+1;while(j<lines.length&&!end.test(lines[j]))j++;
      if(j===lines.length)return text;
      const edit=edits[n++],lang=open[2].trim().toLowerCase();
      if(edit?.edited===true&&typeof edit.content==='string'&&
          (!edit.language||!lang||lineText(edit.language).toLowerCase()===lang)){
        let width=mark.length;
        for(const run of edit.content.matchAll(mark[0]==='`'?/`+/g:/~+/g))width=Math.max(width,run[0].length+1);
        const ticks=mark[0].repeat(width);
        out.push(ticks+open[2],edit.content.replace(/\n$/,''),ticks);
      }else out.push(lines.slice(i,j+1).join('\n'));
      i=j;
    }
    return out.join('\n');
  }
  // A raw HTML tag in ordinary prose ("<svg …>", "</details>", "<!-- … -->") shows as text on
  // the ChatGPT page; with escapeHtml its "<" becomes "&lt;" so a viewer shows it as text too.
  // Autolinks (<https://…>, <a@b.c>) are not tags and stay links.
  const rawHtml = /<(?=\/?[A-Za-z][\w-]*(?::[\w-]+)?(?:[\s/>]|$)|!)/g;
  function normalizeText(text, options = {}) {
    const uiReasons = new Set(); let needsTableUI = false;
    // Never rewrite literals, code examples, or equations while repairing prose.
    const protectedPattern = /(^[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?^[ \t]*\2[ \t]*(?=\n|$))|(\\\[[\s\S]*?\\\])|(\$\$[\s\S]*?\$\$)|(\\\([\s\S]*?\\\))|(\$(?!\$)[^\n$]+\$)/gm;
    const prose = part => {
      const literals=[];
      part=part.replace(/(`+)([^`\n]*)\1/g,match=>`\u0000INLINE${literals.push(match)-1}\u0000`);
      if(options.escapeHtml)part=part.replace(rawHtml,'&lt;');
      part = part.replace(/\uE200genui\uE202([\s\S]*?)\uE201/g, (_, json) => {
        uiReasons.add('structured-ui');
        try {
          const payload=JSON.parse(json), chart=payload.charts_widget_v2?.content;
          if (chart && Array.isArray(chart.data) && Array.isArray(chart.series)) {
            const columns=[{dataKey:chart.xKey,label:chart.xKey},...chart.series];
            return `\n\n${chart.meta?.title || t('md.chart')}\n\n${chart.meta?.description || ''}\n\n| ${columns.map(c=>cell(c.label||c.dataKey)).join(' | ')} |\n| ${columns.map(()=>'---').join(' | ')} |\n${chart.data.map(row=>`| ${columns.map(c=>cell(row[c.dataKey]) + cell(c.valueSuffix||'')).join(' | ')} |`).join('\n')}\n\n> ${t('md.chartData')}\n`;
          }
          const lines=[];
          const walk=(value,path)=>{
            if (typeof value==='string' || typeof value==='number' || typeof value==='boolean') lines.push(t('md.field', cell(path), cell(value)));
            else if(value && typeof value==='object') for(const [key,item] of Object.entries(value)) walk(item,path ? `${path}.${key}` : key);
          };
          walk(payload,'');
          return `\n\n${lines.join('\n\n')}\n\n> ${t('md.structuredText')}\n`;
        } catch {
          return `\n\n> ${t('md.unparsed')}\n`;
        }
      });
      part = part.replace(/Current (?:selection|value) unavailable\./g, () => {
        uiReasons.add('live-state');return t('md.liveState');
      });
      part=part.replace(/\uE200([^\uE201]*?)\uE201/g, (_, marker) => {
        uiReasons.add('internal-marker');
        return t('md.internalMarker', cell(marker.split('\uE202')[0]));
      });
      part=part.replace(/\u0000INLINE(\d+)\u0000/g,(_,index)=>literals[Number(index)]);
      // Only repair actual table rows, leaving inline code elsewhere untouched.
      const lines=part.split('\n');let repaired=false;
      for(let i=0;i<lines.length;i++) {
        if(!/^\s*\|/.test(lines[i]))continue;
        lines[i]=lines[i].replace(/(`+)([^`\n]*\|[^`\n]*)\1/g,(_,ticks,literal)=>{
          repaired=true;needsTableUI=true;uiReasons.add('table-literal');return `<code>${cell(literal)}</code>`;
        });
        if(repaired && (i===lines.length-1 || !/^\s*\|/.test(lines[i+1]))) {
          lines[i]+=`\n\n> ${t('md.tableRepaired')}`;repaired=false;
        }
      }
      part=lines.join('\n');
      return part;
    };
    let md='',last=0;
    for(const match of text.matchAll(protectedPattern)) {
      md+=prose(text.slice(last,match.index))+match[0];last=match.index+match[0].length;
    }
    md+=prose(text.slice(last));
    return {md,needsUI:uiReasons.size>0,needsTableUI,uiReasons:[...uiReasons]};
  }
  // Plain-text replies mark citations, entities and images inline with private-use
  // markers (matched_text); content_references says what each one stands for.
  function nativeVisualization(ref) {
    const d=ref?.data;
    // As upstream isLearningViz does, do not treat a legacy learning_viz with
    // only a formula as a native animation. Reader also accepts an explicit
    // matched_type in older records without widget_type; DOM identity must agree.
    return ref?.category==='learning_block' && (d?.content_is_placeholder===true || d?.content_type==='placeholder' ||
      typeof d?.matched_type==='string'&&!!d.matched_type.trim());
  }
  function nativeDescription(ref, index) {
    const d=ref.data, kind=typeof d.matched_type==='string'?d.matched_type.replace(/[\r\n\[\]]/g,' ').trim():'';
    const about=typeof ref.matched_text==='string'&&!/[\uE000-\uF8FF]/.test(ref.matched_text)?ref.matched_text.trim():'';
    const formula=d.content_type==='canonical_formula'&&typeof d.content==='string'?`$$\n${d.content}\n$$`:'';
    // Upstream keeps the image at the reference's original position. The save
    // adapters must resolve this marker even when no frame could be recovered.
    return [`![Native interactive visualization](learning:${index})`,
      `[Interactive visualization${kind?': '+kind:''}]`,about,formula].filter(Boolean).join('\n\n');
  }
  function nativePicture(body,index,replacement){
    const parts=[];let pos=0;
    if(body.includes('(learning:'))for(const {open,end,target,image} of resourceLinks(body)){
      if(!image||!/^learning:\d+$/.test(target)||index!==null&&Number(target.slice(9))!==index)continue;
      // Native images can sit inside the upstream card's folded text. Keep its
      // quote depth on every inserted line, including the description/formula.
      const line=body.slice(body.lastIndexOf("\n",open)+1,open),quote=/^((?:> ?)+)/.exec(line)?.[1]||"";
      parts.push(body.slice(pos,open),replacement.replace(/\n/g,"\n"+quote));
      pos=end;
    }
    if(!pos)return index!==null&&replacement?body+'\n\n'+replacement:body;
    return parts.join('')+body.slice(pos);
  }
  function applyReferences(text, refs, missing=()=>{}) {
    if (!Array.isArray(refs) || !refs.length || typeof text !== 'string') return text;
    const url = u => String(u).replace(/[()\s<>]/g, c => `%${c.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0')}`);
    const link = (label, u) => `[${String(label).replace(/([[\]])/g, '\\$1')}](${url(u)})`;
    const render = r => {
      if(nativeVisualization(r))return nativeDescription(r,refs.indexOf(r));
      if(r?.category==='learning_block'&&r.data?.content_type==='canonical_formula'&&typeof r.data.content==='string'){
        const about=/[\uE000-\uF8FF]/.test(r.matched_text||'')?'':r.matched_text;
        return [`$$\n${r.data.content}\n$$`,about].filter(Boolean).join('\n\n');
      }
      // image_group, Carousel and renamed layouts use the same ordered data.
      // Only content_url is media. url is often the page the picture came from.
      if(Array.isArray(r.images)&&r.images.length){
        const pictures=r.images.map(i=>i?.image_result||i);
        const links=pictures.map(p=>{
          const alt=lineText(p?.title).replace(/[[\]|`\\<>]/g,' ').replace(/\s+/g,' ').trim()||t('md.image');
          return typeof p?.content_url==='string'&&/^https:\/\//i.test(p.content_url)?`![${alt}](${url(p.content_url)})`:null;
        });
        if(links.every(Boolean))return links.join(' ');
        if(typeof r.alt==='string'&&r.alt.trim()&&[...resourceLinks(r.alt)].filter(l=>l.image).length>=links.length)return r.alt;
        if(links.some(Boolean)||r.type==='image_group'){
          missing();return links.map((link,i)=>link||`[${lineText(pictures[i]?.title)||t('md.image')} unavailable]`).join(' ');
        }
      }
      const items = Array.isArray(r.items) ? r.items.filter(i => typeof i?.url === 'string') : [];
      if (items.length) return t('md.cite', items.map(i => link(i.attribution || i.title || i.url, i.url)).join(t('list.sep')));
      if (typeof r.alt === 'string' && r.alt.trim()) return r.alt;
      if (typeof r.name === 'string' && r.name.trim()) return r.name;
      if(r.type==='client_defined_widget')return plainWidget(r,missing);
      return '';
    };
    // Keep replacement text out of subsequent matches. In particular a native
    // visualization's own matched_text can be its entire readable description.
    const matches=refs.filter(r=>typeof r?.matched_text==='string'&&r.matched_text.trim())
      .sort((a,b)=>b.matched_text.length-a.matched_text.length);
    let pieces=[text];
    for(const r of matches){
      const next=[];let placed=false;
      for(const piece of pieces){
        if(typeof piece!=='string'||!piece.includes(r.matched_text)||nativeVisualization(r)&&placed){next.push(piece);continue;}
        if(nativeVisualization(r)){
          const at=piece.indexOf(r.matched_text);
          next.push(piece.slice(0,at),{value:render(r)},piece.slice(at+r.matched_text.length));placed=true;continue;
        }
        const parts=piece.split(r.matched_text);
        const value=render(r);
        for(let i=0;i<parts.length;i++){if(i)next.push({value});if(parts[i])next.push(parts[i]);}
      }
      pieces=next;
    }
    return pieces.map(piece=>typeof piece==='string'?piece:piece.value).join('');
  }
  function toolImages(message) {
    const title = message.metadata?.image_gen_title, plots = message.metadata?.ada_visualizations;
    const parts = (message.content?.parts || []).filter(p => fileIdOf(p?.asset_pointer)).map(p => ({fileId:fileIdOf(p.asset_pointer), width:p.width, height:p.height, alt:title ? t('md.generatedNamed', title) : t('md.generated')}));
    const outputs = (message.metadata?.aggregate_result?.messages || []).filter(m => m?.message_type === 'image' && fileIdOf(m.image_url)).map((m, i) => ({fileId:fileIdOf(m.image_url), width:m.width, height:m.height, alt:plots?.[i]?.title ? t('md.plotNamed', plots[i].title) : t('md.plot')}));
    return [...parts, ...outputs].map(i => ({...i, alt:i.alt.replace(/[[\]\r\n]/g, ' ')}));
  }
  const tableOutput=v=>v?.type==='table'&&typeof v.file_id==='string';
  const visibleRole=message=>['user','assistant'].includes(message.author?.role)&&
    !message.metadata?.is_visually_hidden_from_conversation&&(!message.channel||['final','commentary'].includes(message.channel))&&
    (!message.recipient||message.recipient==='all');
  function assetsOf(message){
    if(message.author?.role==='tool')return {images:toolImages(message),tables:(message.metadata?.ada_visualizations||[])
      .filter(tableOutput).map(v=>({fileId:v.file_id,title:String(v.title||t('md.tableDefault')).replace(/[[\]\r\n]/g,' ').trim()}))};
    const images=(message.content?.parts||[]).filter(p=>fileIdOf(p?.asset_pointer)).map(p=>({fileId:fileIdOf(p.asset_pointer),width:p.width,height:p.height}));
    const inlineIds=new Set(images.map(i=>i.fileId));
    const attachments=message.author?.role==='user'?(message.metadata?.attachments||[]).filter(a=>typeof a?.id==='string'&&!inlineIds.has(a.id))
      .map(a=>({fileId:a.id,name:String(a.name||a.id).split(/[\\/]/).pop().replace(/[\r\n]/g,' ')||a.id,mime:a.mime_type,size:a.size})):[];
    return {images,attachments};
  }
  // null skips a proven invisible row. undefined asks the canonical converter to
  // decide an ambiguous record *after* its branch membership has been verified.
  function navigationHint(m){
    if(!m||m.metadata?.is_visually_hidden_from_conversation)return null;
    const role=m.author?.role,content=m.content||{},parts=content.parts??(typeof content.text==='string'?[content.text]:[]);
    if(!Array.isArray(parts))return undefined;
    const image=parts.some(p=>fileIdOf(p?.asset_pointer));
    if(role==='tool'){
      const outputs=m.metadata?.aggregate_result?.messages,tables=m.metadata?.ada_visualizations;
      if(outputs!=null&&!Array.isArray(outputs)||tables!=null&&!Array.isArray(tables))return undefined;
      const shown=image||outputs?.some(o=>o?.message_type==='image'&&fileIdOf(o.image_url))||tables?.some(tableOutput);
      return shown&&m.id?{id:m.id,role:'assistant',title:'',hasFiles:true}:null;
    }
    if(!visibleRole(m))return null;
    if(!m.id||['user_editable_context','model_editable_context'].includes(content.content_type))return undefined;
    if(role==='user'&&m.metadata?.attachments!=null&&!Array.isArray(m.metadata.attachments))return undefined;
    const dil=m.metadata?.model_dil_v2,refs=m.metadata?.content_references;
    if(!dil&&(refs?.length||m.metadata?.code_blocks))return undefined;
    const fallback=dil?.fallbackMarkdown;
    const staticText=content.content_type!=='code'&&typeof fallback==='string'&&/\S/.test(fallback);
    if(!staticText&&parts.some(p=>typeof p!=='string'&&typeof p?.text!=='string'&&!fileIdOf(p?.asset_pointer)))return undefined;
    const attached=role==='user'&&Array.isArray(m.metadata?.attachments)&&m.metadata.attachments.some(a=>typeof a?.id==='string');
    let title='',hasText=staticText;
    if(!staticText||role==='user'){
      const values=staticText?[fallback]:parts;
      for(const part of values){
        const value=typeof part==='string'?part:part?.text;
        if(typeof value!=='string'||!/\S/.test(value))continue;
        hasText=true;
        if(role==='user'&&(!dil||staticText))title=(title+' '+value.slice(0,1024).replace(/\s+/g,' ')).trim().slice(0,220);
        if(role!=='user'||title.length===220)break;
      }
    }
    if(!hasText&&!image&&(!attached||content.content_type&&!['text','multimodal_text','code'].includes(content.content_type)))return undefined;
    const linked=(content.content_type!=='code'&&parts.some(p=>hasSandboxLink(typeof p==='string'?p:p?.text)))
      ||hasSandboxLink(dil?.fallbackMarkdown)
      ||(typeof dil?.code==='string'&&hasSandboxRoot(dil.code))
      ||(dil?.constants!=null&&hasSandboxRoot(JSON.stringify(dil.constants)));
    return {id:m.id,role,title:Array.from(title).join(''),hasFiles:!!(image||attached||linked)};
  }
  function records(messages, {allowEmpty=false}={}) {
    const warnings = [], result = [], seen = new Set();let imageWarnings=0;
    for (const message of messages) {
      if (!message) continue;
      const role = message.author?.role;
      // Tool output is plumbing, except the images it shows in the conversation:
      // generated images and code-interpreter plots.
      if (role === 'tool') {
        if (message.metadata?.is_visually_hidden_from_conversation || !message.id || seen.has(message.id)) continue;
        const {images,tables} = assetsOf(message);
        // A DataFrame shown as a scrollable table is a CSV in the files service.
        if (!images.length && !tables.length) continue;
        seen.add(message.id);
        const md = [...tables.map(table => `[${t('md.dataTable', table.title)}](datatable:${table.fileId})`), ...images.map(i => `![${i.alt}](asset:${i.fileId})`)].join('\n\n');
        result.push({id:message.id, role:'assistant', md, needsUI:false, needsTableUI:false, uiReasons:[], needsAssets:false, images, tables, summary:[...tables.map(table => table.title), ...images.map(i => i.alt)].join(t('list.sep')).slice(0,100)});
        continue;
      }
      if (!visibleRole(message)) continue;
      if (!message.id || seen.has(message.id)) error(t('err.messageId'),'SOURCE_FORMAT_INVALID');
      seen.add(message.id);
      const original = textOf(message, warnings,()=>{imageWarnings++;});
      const text=message.metadata?.model_dil_v2||message.content?.content_type==='code'?original:editedCode(original,message.metadata?.code_blocks);
      const refs=Array.isArray(message.metadata?.content_references)?message.metadata.content_references:[];
      const nativeWidgets=refs.flatMap((r,index)=>nativeVisualization(r)?
        [{index,kind:typeof r.data.matched_type==='string'?r.data.matched_type.trim():''}]:[]);
      let missingWidget=false;
      const source = message.metadata?.model_dil_v2 ? text :
        !text.trim()&&nativeWidgets.length ? nativeWidgets.map(ref=>nativeDescription(refs[ref.index],ref.index)).join('\n\n') : applyReferences(text,refs,()=>{missingWidget=true;});
      const normalized = normalizeText(source);
      if(missingWidget){normalized.needsUI=true;normalized.uiReasons.push('incomplete-widget');}
      if(nativeWidgets.length)normalized.nativeWidgets=nativeWidgets;
      // The same text with prose HTML escaped, for the generic Markdown profile (the panel picks one).
      normalized.mdEscaped = source.includes('<') ? normalizeText(source, {escapeHtml:true}).md : normalized.md;
      if (message.metadata?.model_dil_v2) {
        normalized.needsUI = true;
        if(!normalized.uiReasons.includes('model-dil'))normalized.uiReasons.push('model-dil');
      }
      // Files-service images are downloaded by id; only other images need the page.
      const {images,attachments} = assetsOf(message);
      const unknownPointer=(message.content?.parts || []).some(p=>p && typeof p==='object' && (p.content_type==='image_asset_pointer' || p.asset_pointer) && !fileIdOf(p.asset_pointer));
      const needsAssets = unknownPointer || /!\[[^\]]*\]\((?!asset:|learning:\d+\))/.test(normalized.md);
      if(needsAssets){normalized.unidentifiedPointer=unknownPointer;normalized.unidentifiedAsset=unknownPointer||unknownImage(normalized.md);}
      normalized.needsAssets = needsAssets;normalized.images = images;
      // Files the user attached (a PDF, a CSV…) show as chips above the prompt and are not in
      // the parts; they download by id like images and are linked first.
      normalized.attachments = attachments;
      if (normalized.attachments.length) {
        const chips = normalized.attachments.map(a => t('md.attachment', `[${a.name.replace(/([\\[\]])/g, '\\$1')}](attachment:${a.fileId})`)).join('\n\n');
        normalized.md = `${chips}\n\n${normalized.md}`;normalized.mdEscaped = `${chips}\n\n${normalized.mdEscaped}`;
      }
      if (message.metadata?.model_dil_v2) {
        // Keep everything needed to re-render the UI: the model-authored DIL
        // source, the compiled program, and embedded widgets (AppBlocks).
        normalized.dil = message.metadata.model_dil_v2;
        normalized.dilSource = (message.content?.parts || []).filter(p=>typeof p==='string').join('\n');
        normalized.contentReferences = message.metadata.content_references || [];
      }
      // Consumers read either profile, not the summary. Keep an image-only
      // message visible even when its unsupported pointer supplied no text.
      if (!normalized.md.trim() && needsAssets) {
        normalized.md = `> ${t('md.needsImages')}`;
        normalized.mdEscaped = normalized.md;
      }
      // Some compiled-only cards have no prose at all. Preserve their verified
      // message identity so the save-only renderer can recover their image/text.
      if (!normalized.md.trim() && normalized.dil) {
        normalized.md = '[Interactive content unavailable]';normalized.mdEscaped = normalized.md;
      }
      const md = normalized.md;
      // The time and model are shown in the sidebar and, when asked, written into the Markdown.
      if (md.trim()) result.push({id:message.id, role, ...normalized, createTime:Number.isFinite(message.create_time) ? message.create_time : undefined, model:role === 'assistant' ? message.metadata?.model_slug : undefined, summary:md.replace(/\s+/g,' ').slice(0,100)});
    }
    if (!result.length && !allowEmpty) error(t('err.nothingToExport'),'SOURCE_FORMAT_INVALID');
    return {messages:result,warnings,...(imageWarnings?{imageWarnings}:{})};
  }
  function parseTree(data, leafId, {sourcePaths=false,maxMessages=Infinity}={}) {
    const map = data.mapping;
    if (!map || typeof map !== 'object') error(t('err.treeFormat'));
    // A DOM message id may differ from the mapping node id.
    const candidate = leafId && (map[leafId] ? leafId : Object.keys(map).find(key => map[key].message?.id === leafId));
    let selectedLeaf = candidate || data.current_node;
    // DOM may expose an older ancestor because later messages are virtualized.
    if (candidate && data.current_node) {
      let at = data.current_node;const visited = new Set();
      while (at && map[at] && !visited.has(at)) {
        if (at === candidate) {selectedLeaf=data.current_node;break;}
        visited.add(at);at=map[at].parent;
      }
    }
    // For an alternate visible branch, finish its unambiguous descendant chain.
    const descendants=new Set();
    while (map[selectedLeaf]?.children?.length) {
      if(descendants.has(selectedLeaf))error(t('err.branchLoop'));
      descendants.add(selectedLeaf);
      const children=map[selectedLeaf].children;
      if(children.length!==1)error(t('err.manyBranches'));
      selectedLeaf=children[0];
    }
    let cursor = selectedLeaf;
    if (!cursor || !map[cursor]) error(t('err.noBranch'));
    const reversed = [], seen = new Set(), keys = sourcePaths ? [] : null;
    while (cursor != null) {
      if (seen.has(cursor) || !map[cursor]) error(t('err.treeBroken'));
      seen.add(cursor); const node = map[cursor];
      if(keys)keys.push(cursor);
      if(seen.size>maxMessages)error(t('err.pageFormat'));
      if (node.message) reversed.push(node.message);
      cursor = node.parent;
    }
    const result=records(reversed.reverse());
    if(keys){
      const displayed=new Map(result.messages.map(m=>[m.id,m]));let segment=[];
      for(const key of keys.reverse()){
        if(!/^[\w-]{1,128}$/.test(key))error(t('err.treeBroken'));
        segment.push(key);const row=displayed.get(map[key].message?.id);
        if(row){row.sourcePath=segment;segment=[];}
      }
    }
    return {...result, title:data.title || 'ChatGPT', branch:selectedLeaf};
  }
  async function loadConversation({id,share=false,leafId,fetch:request,signal,onProgress,retainRaw=true,maxMessages=Infinity,sourcePaths=false,readerSource}) {
    if (!id || !/^[a-zA-Z0-9_-]+$/.test(id)) error(t('err.openChat'));
    async function get(path, headers = {}) {
      signal?.throwIfAborted();
      const response = await request(path,{credentials:'same-origin',headers,signal});
      return response;
    }
    const sessionResponse = await get('/api/auth/session');
    if (!sessionResponse.ok && !share) error(t('err.sessionRetry', sessionResponse.status),'SOURCE_HTTP_FAILED',sessionResponse.status);
    const session = sessionResponse.ok ? await sessionResponse.json() : {};
    if (!session.accessToken && !share) error(t('err.login'),'SOURCE_HTTP_FAILED',401);
    const headers = session.accessToken ? {Authorization:`Bearer ${session.accessToken}`} : {};
    // A shared link is a snapshot with its own id; files belong to the conversation behind it.
    if (share) {
      const response = await get(`/backend-api/share/${encodeURIComponent(id)}`, headers);
      if (!response.ok) error(response.status === 401 && !session.accessToken ? t('err.shareLogin') : t('err.shareFailed', response.status));
      const shared = await response.json();
      if (!shared.mapping) error(t('err.shareFormat'));
      return {...parseTree(shared,leafId),pages:1,source:'share',conversationId:shared.backing_conversation_id || null,raw:shared};
    }
    // Keep credentials only in this request closure; never return/store/log them.
    const legacy = await get(`/backend-api/conversation/${encodeURIComponent(id)}`, headers);
    let data, pages = 1;
    if (legacy.ok) {
      if (readerSource) return readerSource.tree(legacy);
      data = await legacy.json();
      if (data.conversation_id && data.conversation_id !== id) error(t('err.otherChat'));
      if (data.mapping) return {...parseTree(data,leafId,{sourcePaths,maxMessages}),pages,source:'conversation-tree',...(retainRaw?{raw:data}:{})};
      error(t('err.chatFormat'));
    }
    if (legacy.status !== 404) error(t('err.chatFailed', legacy.status),'SOURCE_HTTP_FAILED',legacy.status);
    let cursor = null, collected = [], title = '', seenCursors = new Set(), rawPages = [];
    do {
      const suffix = cursor ? `&before=${encodeURIComponent(cursor)}` : '';
      const response = await get(`/backend-api/conversations/${encodeURIComponent(id)}?include_has_versions=true&num_turns=100${suffix}`,headers);
      if (!response.ok) error(t('err.historyFailed', response.status),'SOURCE_HTTP_FAILED',response.status);
      if (readerSource) {
        const page = await readerSource.page(response, pages);
        if (page.result) return page.result;
        cursor = page.before;
        if (typeof cursor!=='string'||!cursor||seenCursors.has(cursor)) error(t('err.pageCursor'),'SOURCE_PAGE_INVALID');
        seenCursors.add(cursor); pages++;
        continue;
      }
      data = await response.json();
      if (data.conversation_id && data.conversation_id !== id) error(t('err.otherChat'));
      if (data.mapping && !cursor) return {...parseTree(data,leafId,{sourcePaths,maxMessages}),pages,source:'conversation-tree',...(retainRaw?{raw:data}:{})};
      if(retainRaw)rawPages.unshift(data);
      if (!Array.isArray(data.messages) || typeof data.page_info?.has_previous_page!=="boolean") error(t('err.pageFormat'),'SOURCE_PAGE_INVALID');
      title ||= data.title || 'ChatGPT';
      if(collected.length+data.messages.length>maxMessages)error(t('err.pageFormat'));
      collected = [...data.messages,...collected];
      onProgress?.({pages,messages:collected.length});
      if (!data.page_info.has_previous_page) break;
      cursor = data.page_info.start_cursor;
      if (typeof cursor!=='string'||!cursor||seenCursors.has(cursor)||pages>=1000) error(t('err.pageCursor'),'SOURCE_PAGE_INVALID');
      seenCursors.add(cursor); pages++;
    } while (true);
    // API pages are chronological, with older pages prepended. Deduplicate overlaps.
    const unique = [], byId = new Map();
    for (const item of collected) {
      const message=item?.message??item;
      if (!message?.id) error(t('err.pageMessageId'),'SOURCE_PAGE_INVALID');
      if (byId.has(message.id)) {
        if (!samePageRecord(byId.get(message.id),item)) error(t('err.pageChanged'),'SOURCE_PAGE_CHANGED');
      } else {byId.set(message.id,item);unique.push(message);}
    }
    if(unique.every(m=>Number.isFinite(m.create_time))) unique.sort((a,b)=>a.create_time-b.create_time);
    return {...records(unique),title,pages,source:'paginated-conversation',...(retainRaw?{raw:{pages:rawPages}}:{})};
  }
  const extensionOf = type => ({'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif','image/svg+xml':'svg','image/avif':'avif'})[String(type || '').split(';')[0].trim().toLowerCase()] || 'bin';
  // Some file URLs answer without a content type (e.g. code-interpreter plots).
  async function sniffImage(blob) {
    try {
      const b = new Uint8Array(await blob.slice(0, 12).arrayBuffer()), ascii = (from, to) => String.fromCharCode(...b.slice(from, to));
      if (b[0] === 0x89 && ascii(1, 4) === 'PNG') return 'png';
      if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return 'jpg';
      if (ascii(0, 4) === 'GIF8') return 'gif';
      if (ascii(0, 4) === 'RIFF' && ascii(8, 12) === 'WEBP') return 'webp';
      if (ascii(4, 8) === 'ftyp' && ['avif','avis'].includes(ascii(8,12))) return 'avif';
      if(b[0]===60||b[0]===239||b[0]<=32){
        const head=await blob.slice(0,1024).text();
        if(/^\s*(?:<\?xml[^>]*>\s*)?(?:<!--[\s\S]*?-->\s*)*<svg(?:\s|>)/i.test(head))return 'svg';
      }
    } catch {}
    return 'bin';
  }
  // Errors from expiring image URLs sometimes arrive as a 200 login page
  // with a generic (or even image) Content-Type. Inspect only the prefix.
  async function imageExtension(blob,type){
    if(!blob?.size||/^(?:text\/html|application\/(?:json|xhtml))/i.test(type||''))return null;
    const ext=await sniffImage(blob);
    if(ext!=='bin')return ext;
    const prefix=await blob.slice(0,1024).text?.();
    if(/^\s*(?:<(?:!doctype\s+html|html|head|body|script)\b|[{\[])/i.test(prefix||''))return null;
    return extensionOf(type);
  }
  async function pool(items, limit, worker) {
    const results = new Array(items.length);let next = 0;
    await Promise.all(Array.from({length:Math.min(limit,items.length)}, async () => {
      while (next < items.length) {const index = next++;results[index] = await worker(items[index], index);}
    }));
    return results;
  }
  // Downloads original images through the files API, in parallel and without
  // touching the page. Failures are returned per item so the caller can fall back.
  async function downloadFiles({ids, conversationId, fetch:request, signal, concurrency = 6, onProgress, streamMedia=false,imagesOnly=false}) {
    const unique = [...new Set(ids)];
    if (!unique.length) return [];
    const sessionResponse = await request('/api/auth/session',{credentials:'same-origin',signal});
    if (!sessionResponse.ok) error(t('err.session', sessionResponse.status));
    const token = (await sessionResponse.json()).accessToken;
    if (!token) error(t('err.login'));
    const headers = {Authorization:`Bearer ${token}`};
    let done = 0;
    return pool(unique, concurrency, async fileId => {
      try {
        signal?.throwIfAborted();
        const query = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}&inline=false` : '';
        let meta = await request(`/backend-api/files/download/${encodeURIComponent(fileId)}${query}`,{credentials:'same-origin',headers,signal});
        if (meta.status === 404) meta = await request(`/backend-api/files/${encodeURIComponent(fileId)}/download`,{credentials:'same-origin',headers,signal});
        if (!meta.ok) throw Error(`HTTP ${meta.status}`);
        const url = (await meta.json()).download_url;
        if (typeof url !== 'string' || !url) throw Error(t('err.noDownloadUrl'));
        const sameOrigin = url.startsWith('/') || url.startsWith(root.location?.origin + '/');
        const file = await request(url,{credentials:sameOrigin ? 'include' : 'omit',signal});
        if (!file.ok) throw Error(t('err.downloadHttp', file.status));
        if (streamMedia && file.body) return {fileId, stream:file.body, headers:file.headers, ext:extensionOf(file.headers.get('content-type'))};
        const blob = await file.blob();
        const mime=blob.type||file.headers?.get?.('content-type');
        let ext=imagesOnly?await imageExtension(blob,mime):extensionOf(mime);
        if(!ext)throw Error('not an image');
        if (!imagesOnly&&ext === 'bin') ext = await sniffImage(blob);
        return {fileId, blob, path:`assets/${fileId}.${ext}`};
      } catch (e) {
        if (e?.name === 'AbortError') throw e;
        return {fileId, error:e.message};
      } finally {onProgress?.({done:++done,total:unique.length});}
    });
  }
  // Image URLs the server resolved into Intelligent UI data (AsyncImage etc.).
  function dilImageUrls(dil) {
    const urls = new Set();
    const walk = (value, key, parent) => {
      if (typeof value === 'string') {
        if (!/^https:\/\//.test(value))return;
        if (/image|img|src|thumb|photo|logo|icon/i.test(key) ||
            /url/i.test(key)&&!/product|page|link|href|offer|merchant|checkout|site|web|source|canonical|share|redirect/i.test(key+' '+parent))urls.add(value);
      }
      else if (Array.isArray(value)) value.forEach(item => walk(item, key, parent));
      else if (value && typeof value === 'object') for (const [k, item] of Object.entries(value)) walk(item, k, key);
    };
    // Server-resolved components: only search images are images (content_url);
    // links, citations and entities point at web pages.
    const results = dil?.appData?.opGenui?.componentResults || {};
    for (const r of Object.values(results)) if (/^(?:AsyncImage|Carousel|Gallery)/.test(r?.componentName || '')&&Array.isArray(r.state?.images))
      for (const i of r.state.images) {
        const src=i?.image_result?.content_url||i?.content_url;
        if (typeof src==='string'&&/^https:\/\//.test(src))urls.add(src);
      }
    const appData = dil?.appData?.opGenui ? {...dil.appData, opGenui:{...dil.appData.opGenui, modelDataBindings:undefined, modelDataBindingSafeUrls:undefined, componentResults:undefined,linkMetadataByUrl:undefined}} : dil?.appData;
    walk(appData, '');walk(dil?.constants, '');
    return [...urls];
  }
  // The interpreter accepts a decoded, absolute sandbox path, never a host
  // path, URL or basename. Validate after decoding, before deduplication.
  const hasSandboxRoot = s => s.includes('sandbox:/mnt/data/') || s.includes('sandbox:/workspace/');
  function sandboxPath(value) {
    if (typeof value !== 'string' || !/^\/(?:mnt\/data|workspace)\//.test(value)) return null;
    let ref;
    try {ref = decodeURIComponent(value);} catch {return null;}
    return validSandboxPath(ref) ? ref : null;
  }
  function validSandboxPath(ref) {
    if (typeof ref !== 'string' || !/^\/(?:mnt\/data|workspace)\//.test(ref)) return false;
    if (/[\x00-\x1f\x7f\\]|%/.test(ref) || ref.includes('${')) return false;
    return !ref.slice(1).split('/').some(part => !part || part === '.' || part === '..');
  }
  // Follow Reader's source scanner: fenced, indented and inline examples
  // (including quoted ones) are not requests for files. Keep source offsets
  // instead of replacing strings globally or scanning once per attachment.
  function* proseRanges(text) {
    let fence,depth,base=0;
    function* inlineRanges(from,to){
      const paragraph=text.slice(from,to);
      if(!paragraph.includes('`')){yield [from,to];return;}
      const last=new Map();
      for(const r of paragraph.matchAll(/`+/g))last.set(r[0].length,r.index);
      let inline=0,cursor=from;
      for(const r of paragraph.matchAll(/`+/g)){
        const size=r[0].length,at=from+r.index;
        if(inline===size){inline=0;cursor=at+size;}
        else if(!inline&&last.get(size)>r.index){
          if(cursor<at)yield [cursor,at];
          inline=size;
        }
      }
      if(cursor<to)yield [cursor,to];
    }
    function* paragraphs(from,to){
      let cursor=from;
      for(const br of text.slice(from,to).matchAll(/\n[ \t\r]*\n/g)){
        yield* inlineRanges(cursor,from+br.index);
        cursor=from+br.index+br[0].length;
      }
      if(cursor<to)yield* inlineRanges(cursor,to);
    }
    function* scan(from,to){
      // HTML code can cross blank lines. Only paired tags hide content.
      const starts=new Map(),hidden=[];
      for(const tag of text.slice(from,to).matchAll(/<(\/?)(code|pre)\b[^<>]*>/gi)){
        const name=tag[2].toLowerCase();
        if(tag[1]){
          if(starts.has(name))hidden.push([starts.get(name),from+tag.index+tag[0].length]);
          starts.delete(name);
        }else if(!tag[0].endsWith('/>')&&!starts.has(name))starts.set(name,from+tag.index);
      }
      let cursor=from;
      for(const [start,end] of hidden.sort((a,b)=>a[0]-b[0])){
        if(cursor<start)yield* paragraphs(cursor,start);
        cursor=Math.max(cursor,end);
      }
      if(cursor<to)yield* paragraphs(cursor,to);
    }
    for (const line of text.matchAll(/[^\n]+\n?|\n/g)) {
      const lead=/^(?: {0,3}>[ \t]?)*/.exec(line[0])[0],quotes=lead.split('>').length-1;
      const body=line[0].slice(lead.length).replace(/^ {0,3}(?:[-+*]|\d+[.)])[ \t]+/,'');
      const mark = /^\s*(`{3,}|~{3,})(.*)/.exec(body);
      if(fence&&quotes<depth)fence=null;
      if(!mark&&!fence&&!/^(?: {4}|\t)/.test(body))continue;
      if(base<line.index)yield* scan(base,line.index);
      base=line.index+line[0].length;
      if (mark) {
        if (!fence) {fence = mark[1];depth=quotes;}
        else if (mark[1][0] === fence[0] && mark[1].length >= fence.length && !mark[2].trim()) fence = null;
      }
    }
    if(base<text.length)yield* scan(base,text.length);
  }
  function* proseMatches(text,pattern,group=0){
    const ranges=proseRanges(text);
    let range;
    for(const m of text.matchAll(pattern)){
      const [start,end]=m.indices[group];
      while(!range||range[1]<=start){
        range=ranges.next().value;
        if(!range)return;
      }
      if(range[0]<=start&&(group===0||end<=range[1]))yield m;
    }
  }
  function* resourceLinks(text) {
    if (typeof text!=='string'||!text.includes(']('))return;
    const link=/(?<!\\)(!?)\[((?:\\.|[^\[\]\\\r\n]|\[[^\[\]\r\n]*\])*)\]\([ \t]*(?:<([^<>\r\n]+)>|((?:[^()\s<>]|\([^()\r\n]*\))+))(?:[ \t]+(?:"[^"\r\n]*"|'[^'\r\n]*'))?[ \t]*\)/dg;
    for(const m of proseMatches(text,link)){
      yield {target:m[3]??m[4],image:!!m[1],open:m.index,start:m.indices[2][1],end:m.index+m[0].length};
    }
  }
  // Reader's archive scanner treats the first ] as the end of the label,
  // including \]. Entities retain the printed name in Markdown readers.
  const archiveLabel=raw=>raw.replace(/\\?([\[\]])/g,(_,b)=>b==='['?'&#91;':'&#93;');
  const archiveTarget=target=>/^(?:(?:assets|files)\/|(?:asset|attachment|datatable|sandbox|cr-asset|cr-archive-member):)/i.test(target);
  function* sandboxLinks(text) {
    if (typeof text !== 'string' || !hasSandboxRoot(text)) return;
    for(const {target,image,start,end} of resourceLinks(text)){
      if(!target.startsWith('sandbox:'))continue;
      const written=target.slice(8),ref=sandboxPath(written);
      if(ref)yield {ref,image,start,end,written};
    }
  }
  function pictureUrl(src){
    if(typeof src!=='string'||!/^https:\/\//i.test(src))return null;
    try{
      const u=new URL(src);
      if(u.username||u.password||u.port||u.hash)return null;
      return u.hostname==='images.openai.com'||/(?:^|\.)(?:oaiusercontent\.com|oaistatic\.com)$/.test(u.hostname)?u.href:null;
    }catch{return null;}
  }
  const hasSandboxLink = text => !sandboxLinks(text).next().done;
  function unknownImage(body,known) {
    for(const {target,image} of resourceLinks(body)){
      // Pseudo-links are accounted for by the binding pass. Do not also
      // report an unidentified file when a link has no matching metadata.
      if(!image||archiveTarget(target)||/^learning:\d+$/.test(target)||known?.has(target)||pictureUrl(target))continue;
      return true;
    }
    return false;
  }
  // The ZIP exporter discovers interpreter files in UI source/constants, not
  // just in the fallback Markdown. Keep paired parentheses and URL spelling.
  // Adapted from letheli710 fast-content.js cardSandboxPaths (MIT, 0a371469).
  function cardResources(m) {
    if (!m.dil) return [];
    const source = [m.dilSource,m.dil.code!==m.dilSource?m.dil.code:null,JSON.stringify(m.dil.constants||{})]
      .filter(part=>typeof part==='string').join('\n');
    const paths = [...new Set([...source.matchAll(/sandbox:(\/(?:mnt\/data|workspace)\/(?:[^"'`\n\\()\]<>]|\([^()"'`\n\\]*\))+)/g)].map(x => x[1].trim()))].filter(p => !p.includes('${'));
    return [
      ...dilImageUrls(m.dil).map(url => ({src:url, ref:url, url:true, image:true})),
      ...paths.flatMap(path => {
        const ref = sandboxPath(path);
        if (!ref) return [];
        return {src:'sandbox:' + path, ref, sandbox:true, name:ref.split('/').pop(), image:/\.(?:png|jpe?g|gif|webp|svg|avif)$/i.test(ref)};
      })
    ];
  }
  function unidentifiedAssets(m,resources=[]) {
    if(!m.needsAssets||m.unidentifiedAsset===false)return false;
    if(m.unidentifiedPointer!==false||!resources.length)return true;
    return unknownImage(m.md||'',new Set(resources.map(r=>r.src)));
  }
  // The first rows of a CSV as a Markdown table (a DataFrame preview); rows counts all data rows.
  function csvTable(text, limit = 10) {
    const rows = [];let row = [], value = '', quoted = false;
    const s = String(text).replace(/^﻿/, '');
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (quoted) {if (c === '"' && s[i + 1] === '"') {value += '"';i++;} else if (c === '"') quoted = false; else value += c;}
      else if (c === '"' && value === '') quoted = true;
      else if (c === ',') {row.push(value);value = '';}
      else if (c === '\n' || c === '\r') {if (c === '\r' && s[i + 1] === '\n') i++;row.push(value);rows.push(row);row = [];value = '';}
      else value += c;
    }
    if (value !== '' || row.length) {row.push(value);rows.push(row);}
    const [head, ...body] = rows.filter(r => r.some(v => v !== ''));
    if (!head) return {md:'', rows:0, cols:0};
    const esc = v => cell(v).replace(/[\\*`$[\]_~]/g, '\\$&') || ' ';
    const line = r => `| ${head.map((_, k) => esc(r[k])).join(' | ')} |`;
    return {md:[line(head), `| ${head.map(() => '---').join(' | ')} |`, ...body.slice(0, limit).map(line)].join('\n'), rows:body.length, cols:head.length};
  }
  // Leave room for Reader's identity prefix or a collision suffix within a
  // filesystem's 255-byte component. Keep the original extension and NFC.
  function archiveName(value){
    const name=String(value).normalize('NFC').replace(/[^\p{L}\p{N}_.-]/gu,'_').replace(/\.+$/,'')||'file';
    const points=Array.from(name.slice(-200)).slice(-100);
    let bytes=0;
    for(let i=points.length-1;i>=0;i--){
      const n=points[i].codePointAt(0);bytes+=n<128?1:n<2048?2:n<65536?3:4;
      if(bytes>220){points.splice(0,i+1);break;}
    }
    return points.join('');
  }
  // The set also includes names supplied with explicit suffixes. Remember
  // how far each base has advanced so N identical uploads need O(N) probes.
  function fileMembers(taken=new Set()){
    const last=new Map();
    return value=>{
      const name=archiveName(value).replace(/^(?:(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)|\.)/i,'_$&');
      const base='files/'+name,key=base.toLowerCase();
      let path=base,n=last.get(key)||1;
      if(taken.has(key)){
        const dot=base.lastIndexOf('.'),stem=dot<0?base:base.slice(0,dot),ext=dot<0?'':base.slice(dot);
        do{path=stem+'-'+(++n)+ext;}while(taken.has(path.toLowerCase()));
        last.set(key,n);
      }
      taken.add(path.toLowerCase());return path;
    };
  }
  // Files the code interpreter wrote (sandbox:/mnt/data/...), linked from a message.
  async function downloadSandboxFiles({items, conversationId, fetch:request, signal, concurrency = 4, cached = new Map(), streamMedia=false}) {
    if (!items.length) return [];
    const sessionResponse = await request('/api/auth/session',{credentials:'same-origin',signal});
    if (!sessionResponse.ok) error(t('err.session', sessionResponse.status));
    const token = (await sessionResponse.json()).accessToken;
    if (!token) error(t('err.login'));
    const headers = {Authorization:`Bearer ${token}`}, member=fileMembers();
    // An item can carry the file's readable name (a card's path is still URL-encoded).
    const members=items.map(({path,name})=>member(name||path.split('/').pop()||'file'));
    return pool(items, concurrency, async ({messageId, path, written},index) => {
      try {
        signal?.throwIfAborted();
        // Charts a card shows were already downloaded to draw the card.
        const blob = cached.get(`${messageId}\n${path}`) || await (async () => {
          const get=p=>request(`/backend-api/conversation/${encodeURIComponent(conversationId)}/interpreter/download?message_id=${encodeURIComponent(messageId)}&sandbox_path=${encodeURIComponent(p)}`,{credentials:'same-origin',headers,signal});
          let meta=await get(path);
          // Some interpreter stores key /mnt/data by the literal spelling in
          // Markdown. Retry only that same validated path, never on 401/403.
          if(meta.status===404&&path.startsWith('/mnt/data/')&&written&&written!==path&&sandboxPath(written)===path){
            signal?.throwIfAborted();meta=await get(written);
          }
          if (!meta.ok) throw Error(`HTTP ${meta.status}`);
          const url = (await meta.json()).download_url;
          if (typeof url !== 'string' || !url) throw Error(t('err.noDownloadUrl'));
          const sameOrigin = url.startsWith('/') || url.startsWith(root.location?.origin + '/');
          const file = await request(url,{credentials:sameOrigin ? 'include' : 'omit',signal});
          if (!file.ok) throw Error(t('err.downloadHttp', file.status));
          if (streamMedia && file.body) return {stream:file.body, headers:file.headers};
          return file.blob();
        })();
        return {messageId, path, ...(streamMedia && blob.stream && !(blob instanceof Blob) ? blob : {blob}), localPath:members[index]};
      } catch (e) {
        if (e?.name === 'AbortError') throw e;
        return {messageId, path, error:e.message};
      }
    });
  }
  // fetchImage (optional) downloads hosts the page cannot reach cross-origin.
  async function downloadUrls({urls, fetch:request, fetchImage, signal, concurrency = 6, prefix = 'assets/ui-'}) {
    return pool(urls, concurrency, async (url, index) => {
      try {
        signal?.throwIfAborted();
        let blob, type;
        if (fetchImage && /^https:\/\/images\.openai\.com\//.test(url)) {blob = await fetchImage(url);type = blob.type;}
        else {
          const file = await request(url,{credentials:'omit',signal});
          if (!file.ok) throw Error(`HTTP ${file.status}`);
          blob = await file.blob();type = blob.type || file.headers?.get?.('content-type');
        }
        const ext=await imageExtension(blob,type);
        if(!ext)throw Error('not an image');
        return {url, blob, path:`${prefix}${index + 1}.${ext}`};
      } catch (e) {
        if (e?.name === 'AbortError') throw e;
        return {url, error:e.message};
      }
    });
  }
  // Runs fn on each line outside fenced code and $$ math blocks, including those
  // inside a quote (a card's folded text).
  function proseLines(md, fn) {
    let fence = null, math = false;
    return md.split('\n').map(line => {
      const inner = line.replace(/^(?:[ \t]*>[ \t]?)+/, ''), open = inner.match(/^\s*(`{3,}|~{3,})/);
      if (fence) {if (open && open[1][0] === fence[0] && open[1].length >= fence.length && !inner.trim().slice(open[1].length).trim()) fence = null;return line;}
      if (open) {fence = open[1];return line;}
      if (/^\s*\$\$\s*$/.test(inner)) {math = !math;return line;}
      return math ? line : fn(line);
    }).join('\n');
  }
  // The document uses # for its title and ## per message, so headings inside a
  // message start at ### (capped at ######) and the outline stays in order.
  const demoteHeadings = md => proseLines(md, line => line.replace(/^(#{1,6})(?=\s)/, h => '#'.repeat(Math.min(6, h.length + 2))));
  // ChatGPT tags every link it cites with ?utm_source=chatgpt.com; the archive keeps the plain address.
  const stripTracking = md => proseLines(md, line => line.replace(/\?utm_source=chatgpt\.com&/g, '?').replace(/[?&]utm_source=chatgpt\.com(?![\w%.~-])/g, ''));
  const pad = n => String(n).padStart(2, '0');
  const stamp = seconds => {const d = new Date(seconds * 1000);return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;};
  // Obsidian properties at the top of the file instead of the source line (the panel's Markdown settings).
  function properties(conversation, selected, url, {model = true, created}) {
    const counts=new Map();
    for(const m of conversation.messages)if(selected.has(m.id)&&m.model)counts.set(m.model,(counts.get(m.model)||0)+1);
    let used;
    for(const [model,n] of counts)if(!used||n>counts.get(used))used=model;
    const lines = ['---', `title: ${JSON.stringify(conversation.title.replace(/\s+/g,' ').trim())}`, `source: ${JSON.stringify(url)}`];
    if (Number.isFinite(created)) lines.push(`created: ${new Date(created * 1000).toISOString()}`);
    if (model && used) lines.push(`model: ${JSON.stringify(used)}`);
    lines.push('tags:', '  - chatgpt', '---');
    return lines.join('\n');
  }
  // options: yaml (properties instead of the source line), model, timestamps, roles {user, assistant}, created (seconds).
  // The fixed words (the source line, the role names left empty, the notes heading) are in the language picked.
  function markdown(conversation, ids, url, options = {}) {
    const {yaml = false, timestamps = false, roles = {}} = options;
    const name = role => role === 'user' ? roles.user || t('md.roleUser') : roles.assistant || 'ChatGPT';
    const selected = new Set(ids);
    // One answer can arrive as several messages (a note before a tool call, the tool's
    // image, the final text); consecutive messages of one role form one section.
    let body = '', last = null;
    for (const m of conversation.messages.filter(m => selected.has(m.id))) {
      // The legacy exporter has no native-page capture adapter. It must not
      // emit Reader's unresolved image protocol as a broken downloadable link.
      const md = nativePicture(stripTracking(demoteHeadings(m.md)),null,'[Interactive visualization unavailable]');
      const time = timestamps && Number.isFinite(m.createTime) ? ` · ${stamp(m.createTime)}` : '';
      body += m.role === last ? `\n\n${md}` : `${last ? '\n\n---\n\n' : ''}## ${name(m.role)}${time}\n\n${md}`;
      last = m.role;
    }
    if (!body) error(t('err.selectOne'));
    const warnings=(conversation.warnings||[]).filter(w=>[...selected].some(id=>w.startsWith(`${id}:`)));
    const note=warnings.length ? `\n\n## ${t('md.notes')}\n\n${warnings.map(w=>`- ${w}`).join('\n')}\n` : '';
    const title = `# ${conversation.title.replace(/\s+/g,' ').trim()}`;
    return `${yaml ? `${properties(conversation, selected, url, options)}\n\n${title}` : `${title}\n\n${t('md.source', url)}`}\n\n${body}\n${note}`;
  }
  const api = {resourceLinks,proseMatches,archiveTarget,archiveLabel,pictureUrl,sandboxPath,sandboxLinks,archiveName,fileMembers,validSandboxPath,fileIdOf,textOf,normalizeText,applyReferences,nativePicture,toolImages,assetsOf,navigationHint,records,samePageRecord,parseTree,loadConversation,downloadFiles,downloadSandboxFiles,sniffImage,imageExtension,dilImageUrls,cardResources,unidentifiedAssets,downloadUrls,csvTable,markdown};
  root.FastTextExporter = api;
  if (typeof module !== 'undefined') module.exports = api;
})(globalThis);
