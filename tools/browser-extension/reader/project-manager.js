// On-demand, device-scoped project metadata. No generic URL/method forwarding,
// implicit authorization, destructive delete or conversation movement.
globalThis.ReaderProjectManager=function({root,L,current,onChange,onReconnect}){
  let generation=0,owner=null,items=[],allowed=false,busy=false,editing=null,showArchived=false;
  const same=(a,b)=>a&&b&&a.id===b.id&&a.user===b.user&&a.origin===b.origin;
  const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e;};
  const button=(text,fn)=>{const b=node("button",text);b.type="button";b.disabled=busy;b.onclick=fn;return b;};
  const status=node("p",null,"project-manager-status");status.setAttribute("role","status");
  const controls=node("div",null,"project-manager-controls"),list=node("div",null,"project-manager-list");
  root.replaceChildren(controls,status,list);
  const live=async(n,d)=>{const now=await current();return n===generation&&same(d,owner)&&same(d,now);};
  const message=text=>{status.textContent=text;status.hidden=!text;};
  const error=e=>e?.status===401?L("Reader 授权已失效，请重新连接。","Reader authorization expired. Reconnect."):
    e?.status===403?L("项目管理权限已关闭。可重新授权，或仅选择已有项目。","Project management is off. Authorize it again or select an existing project."):
    e?.status===409?L("项目或名称已改变，请刷新后核对。","Project or name changed. Refresh and review."):
    e?.status===404?L("项目已不可用，请刷新。","Project unavailable. Refresh projects."):
    L("结果尚未确认，请刷新核对；不会自动重复提交。","Result unconfirmed. Refresh to check; nothing will be resubmitted automatically.");
  async function load(n=generation,d=owner){
    const result=await (await ReaderClient.request(d.id,"project-management")).json();
    if(!await live(n,d))return false;
    if(!Array.isArray(result.items))throw Error("invalid-projects");
    items=result.items;allowed=result.allowed===true;
    onChange(items.filter(p=>!p.archived),d);
    // Reconcile an uncertain create only by its original identity, never by name.
    if(editing?.creating&&items.some(p=>p.id===editing.id))editing=null;
    return true;
  }
  async function run(fn){
    if(busy||!owner)return;
    const n=generation,d=owner,active=document.activeElement,focus=root.contains(active)?{text:active.textContent,project:active.closest("[data-project]")?.dataset.project}:null;
    busy=true;message("");render();
    try{
      if(!await live(n,d))return;
      await fn(n,d);
    }catch(e){if(await live(n,d)){if(e.status===403)allowed=false;message(error(e));
      if(e.status===401)status.append(button(L("重新连接","Reconnect"),onReconnect));}}
    finally{if(n===generation){busy=false;render();
      for(const b of status.querySelectorAll("button"))b.disabled=false;
      if(focus&&document.activeElement===document.body){
        const buttons=[...root.querySelectorAll("button:not(:disabled)")];
        (buttons.find(b=>b.textContent===focus.text&&b.closest("[data-project]")?.dataset.project===focus.project)||buttons[0])?.focus({preventScroll:true});
      }
    }}
  }
  async function mutate(path,data){
    return run(async(n,d)=>{
      if(!allowed)return;
      await ReaderClient.request(d.id,path,{method:path.endsWith("/projects")?"POST":"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
      if(!await live(n,d))return;
      editing=null;
      if(await load(n,d))message(L("已保存","Saved"));
    });
  }
  function render(){
    controls.replaceChildren();list.replaceChildren();root.setAttribute("aria-busy",String(busy));
    if(!allowed)controls.append(button(L("授权项目管理","Authorize project management"),()=>run(async(n,d)=>{
      await ReaderClient.authorizeProjects(d);if(await live(n,d))await load(n,d);
    })));
    else controls.append(button(L("新建项目","New project"),()=>{editing={creating:true,id:crypto.randomUUID(),name:""};message("");render();list.querySelector("input")?.focus();}));
    controls.append(button(L("刷新","Refresh"),()=>run((n,d)=>load(n,d))));
    const filter=node("label",null,"check"),check=node("input");check.type="checkbox";check.checked=showArchived;check.disabled=busy;
    check.onchange=()=>{showArchived=check.checked;render();};filter.append(check,L("已归档","Archived"));controls.append(filter);
    if(allowed){const revoke=button(L("关闭管理权限","Turn off permission"),()=>run(async(n,d)=>{
      await ReaderClient.request(d.id,"project-management/access",{method:"DELETE"});if(await load(n,d))message(L("已关闭项目管理权限，导入和资料库不受影响。","Project management is off. Imports and library access are unchanged."));
    }));revoke.className="project-permission";controls.append(revoke);}
    if(editing?.creating)list.append(editor(editing));
    const visible=items.filter(p=>!p.default&&!!p.archived===showArchived);
    for(const p of visible){
      const row=node("div",null,"project-manager-row");row.dataset.project=p.id;row.setAttribute("role","group");row.setAttribute("aria-label",p.name);
      if(editing?.id===p.id&&!editing.creating){row.append(editor(editing,p));list.append(row);continue;}
      const label=node("span",p.name,"project-manager-name");row.append(label);
      if(allowed){row.append(button(L("改名","Rename"),()=>{editing={id:p.id,name:p.name,version:p.version};message("");render();list.querySelector("input")?.focus();}),
        button(p.archived?L("恢复","Restore"):L("归档","Archive"),()=>{editing={id:p.id,name:p.name,version:p.version,archive:!p.archived};message("");render();list.querySelector("form button")?.focus();}));}
      list.append(row);
    }
    if(!visible.length&&!editing?.creating)list.append(node("p",showArchived?L("没有归档项目","No archived projects"):L("暂无项目，可使用未分类。","No projects yet. Unclassified is available."),"meta"));
  }
  function editor(draft,project){
    const form=node("form",null,"project-manager-editor"),actions=node("div",null,"mapping-actions");
    form.dataset.project=draft.id;
    if(draft.archive!==undefined){
      form.append(node("p",draft.archive?L(`归档「${draft.name}」？保留其中的对话，不再作为导入位置。`,`Archive “${draft.name}”? Conversations stay intact; it will no longer be an import destination.`):L(`恢复「${draft.name}」为可用项目？`,`Restore “${draft.name}” as an available project?`)));
    }else{
      const label=node("label",L("项目名称","Project name")),input=node("input");input.type="text";input.value=draft.name;input.autocomplete="off";input.disabled=busy||!allowed;label.append(input);form.append(label);
      input.oninput=()=>{draft.name=input.value;save.disabled=busy||!allowed||!validName(draft.name);};
    }
    const save=button(draft.archive===true?L("确认归档","Archive project"):draft.archive===false?L("恢复项目","Restore project"):draft.creating?L("创建","Create"):L("保存","Save"),()=>{});
    save.type="submit";save.disabled=busy||!allowed||(draft.archive===undefined&&!validName(draft.name));
    form.onsubmit=e=>{e.preventDefault();if(save.disabled)return;
      void mutate("project-management/projects"+(draft.creating?"":"/"+draft.id),draft.creating?{id:draft.id,name:draft.name.trim()}:
        {version:draft.version,...(draft.archive===undefined?{name:draft.name.trim()}:{archived:draft.archive})});};
    actions.append(save,button(L("取消","Cancel"),()=>{editing=null;message("");render();}));form.append(actions);return form;
  }
  function validName(name){return name.trim()&&Array.from(name.trim()).length<=120&&!/[\x00-\x1f\x7f]/.test(name);}
  return {
    async open(d){generation++;owner=d;items=[];allowed=false;busy=false;editing=null;showArchived=false;message("");await run((n,who)=>load(n,who));},
    close(){generation++;owner=null;busy=false;editing=null;root.replaceChildren(controls,status,list);},
  };
};
