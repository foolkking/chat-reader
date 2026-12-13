// One source group's destination. Draft names never enter the import plan.
globalThis.ReaderProjectRow = function({id,label,name,sample,count,projects,value,draft,webCreate,inlineCreate,L,selectValue,edit,cancel,submit}){
  const node=(tag,copy,cls)=>{
    const element=document.createElement(tag);
    if(copy)element.textContent=copy;
    if(cls)element.className=cls;
    return element;
  };
  const button=(copy,click)=>{const b=node("button",copy);b.type="button";b.onclick=click;return b;};
  const line=node("div",null,"mapping-row"),from=node("div",null,"mapping-source"),title=node("label",label);
  title.htmlFor=id;from.append(title);
  if(Number.isSafeInteger(count)&&count>0)from.append(node("span",L(`${count} 条`,`${count} conversation${count===1?"":"s"}`),"mapping-count"));
  const example=node("small",null,"meta");from.append(example);
  line.setAttribute("role","group");line.setAttribute("aria-label",label);
  const to=node("div",null,"mapping-target"),select=node("select");select.id=id;
  const uniqueSame=value=>{const matches=value?projects.filter(p=>p.name===value):[];return matches.length===1?matches[0]:null;};
  let same=uniqueSame(name);
  if(value===undefined){const first=new Option(L("选择保存位置…","Choose destination…"),"unset");first.disabled=true;select.add(first);}
  select.add(new Option(L("未分类","Unclassified"),""));
  const options=new Map();
  const add=p=>{const option=new Option("",p.id);options.set(p.id,option);select.add(option);};
  if(same)add(same);
  for(const p of projects)if(p!==same)add(p);
  const available=value===""||projects.some(p=>p.id===value);
  if(!available&&value!==undefined){
    const option=new Option(L("项目不可用，请重新选择","Project unavailable — choose again"),"unavailable");
    option.disabled=true;select.add(option);
  }
  select.value=available?value:value===undefined?"unset":"unavailable";
  // Keep creation in the existing destination picker once a choice is made.
  // This is an edit action, never a project ID or an import authorization.
  const create=new Option("","create");select.add(create);
  select.onchange=()=>select.value==="create"?edit():selectValue(select.value);
  to.append(select);line.dataset.ready=String(available&&!draft);
  if(draft){
    const form=node("form",null,"mapping-editor"),field=node("input"),fieldLabel=node("label",L("Reader 项目名称","Reader project name"));
    form.setAttribute("aria-busy",String(!!draft.busy));
    field.type="text";field.autocomplete="off";field.id=id+"-name";field.value=draft.name;fieldLabel.htmlFor=field.id;
    field.placeholder=L("输入项目名称","Enter project name");
    const action=node("button"),dismiss=button(L("取消","Cancel"),cancel),status=node("p",null,"meta");
    action.type="submit";status.setAttribute("role","status");
    function update(){
      const wanted=field.value.trim(),valid=wanted&&Array.from(wanted).length<=120&&!/[\x00-\x1f\x7f]/.test(wanted);
      const exists=projects.some(p=>p.name===wanted);
      field.disabled=!!draft.busy;
      action.disabled=!!draft.busy||!valid;
      action.textContent=exists?L("选用已有项目","Use existing project"):
        inlineCreate?L("创建项目","Create project"):draft.legacy?L("刷新项目","Refresh projects"):webCreate?L("在 Reader 确认","Confirm in Reader"):L("打开 Reader 新建","Open Reader to create");
      status.textContent=draft.busy?(inlineCreate?L("正在创建…","Creating…"):L("正在等待 Reader 确认…","Waiting for Reader confirmation…")):
        wanted&&!valid?L("项目名称最多 120 个字符，不能含控制字符。","Use up to 120 characters without control characters."):draft.note||"";
      status.hidden=!status.textContent;
    }
    field.oninput=()=>{draft.name=field.value;draft.note="";draft.legacy=false;draft.result=null;draft.requestId=null;update();};
    form.onsubmit=event=>{event.preventDefault();if(!action.disabled)return submit();};
    const actions=node("div",null,"mapping-actions");actions.append(action,dismiss);
    update();form.append(fieldLabel,field,actions,status);to.append(form);
  }
  line.updateSource=(nextLabel,nextName,nextSample)=>{
    title.textContent=nextLabel;line.setAttribute("aria-label",nextLabel);
    example.hidden=!nextSample;example.textContent=nextSample?L(`含「${nextSample}」`,`Includes “${nextSample}”`):"";
    name=nextName;same=uniqueSame(name);
    for(const p of projects){
      const option=options.get(p.id);
      if(option)option.textContent=(p.label||p.name)+(p===same?L("（同名）"," (same name)"):"");
    }
    create.textContent=name&&!projects.some(p=>p.name===name)?L("新建同名项目…","Create same-name project…"):L("新建项目…","Create project…");
  };
  line.updateSource(label,name,sample);
  const arrow=node("span","→","mapping-arrow");arrow.setAttribute("aria-hidden","true");
  line.append(from,arrow,to);return line;
};
