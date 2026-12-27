// Synthetic conversation and network boundary shared by the ZIP round trip
// and the optional Reader parser check. No ChatGPT session or browser profile.
const {capture}=require("./reader-wire.cjs");
const {deflateSync,crc32}=require("node:zlib");
require("../../reader/static-capture.js");

function png(width,height){
  const chunk=(name,body)=>{
    const header=Buffer.alloc(8),tail=Buffer.alloc(4);
    header.writeUInt32BE(body.length);header.write(name,4);
    tail.writeUInt32BE(crc32(body,crc32(header.subarray(4))));
    return Buffer.concat([header,body,tail]);
  };
  const info=Buffer.alloc(13);
  info.writeUInt32BE(width);info.writeUInt32BE(height,4);info[8]=8;info[9]=2;
  const stride=width*3+1,rows=Buffer.alloc(stride*height);
  for(let p=0;p<rows.length;p++)if(p%stride)rows[p]=(p*13)^(p>>>11);
  return Buffer.concat([Buffer.from("89504e470d0a1a0a","hex"),chunk("IHDR",info),
    chunk("IDAT",deflateSync(rows,{level:0})),chunk("IEND",Buffer.alloc(0))]);
}
const tiny=png(3,3),large=png(1024,512);
const svg=Buffer.from('<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text y="9">潮</text></svg>');
const gif=Buffer.from("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==","base64");
const origin="https://images.openai.com/",message="普通文字 🪐\n\n> 保留引用\n\n$$\nE=mc^2\n$$\n\n| 名称 | 数值 |\n| --- | --- |\n| 潮汐 | 5 |";
const example="[example](assets/not-an-attachment.svg)";
const mermaid="```mermaid\nflowchart LR\n  A[开始] --> B[完成]\n```";
const sandbox="[输出](sandbox:/mnt/data/%E7%BB%93%E6%9E%9C%20%231%20(2).csv)";
const chart={type:"client_defined_widget",matched_text:"\uE200chart\uE201",category:"visualization",
  data:{widget_type:"charts_widget_v2",content:{chartType:"bar",xKey:"city",series:[{dataKey:"n",label:"数量"}],
    data:[{city:"上海",n:42}],meta:{title:"分布",footer:"统计口径"}}}};
const group={type:"image_group",matched_text:"\uE200gallery\uE201",layout:"bento",
  images:["a","vector","c","hidden","a","gone"].map(id=>({image_result:{title:`图 [${id}]`,content_url:origin+id}}))};
const slide={type:"carousel",layout:"carousel",matched_text:"\uE200carousel\uE201",
  images:[{image_result:{title:"轮播末尾",content_url:origin+"carousel?x=(tide)"}}]};
const code="PRIVATE_DIL_PROGRAM_DO_NOT_ARCHIVE";
function fixture(continued=false){
  const messages=[
    {author:{role:"user"},content:{content_type:"multimodal_text",parts:[message,{asset_pointer:"file-service://picture"}]},
      metadata:{attachments:[{id:"first",name:"报告 [中文] #1.csv"},{id:"second",name:"报告 [中文] #1.csv"},
        {id:"unicode",name:"测".repeat(96)+"特殊?.txt"}]}},
    {author:{role:"assistant"},content:{content_type:"text",parts:[[mermaid,chart.matched_text,group.matched_text,slide.matched_text,
      sandbox,sandbox,"`"+example+"`","> ```md\n> "+example+"\n> "+sandbox+"\n> ```",
      "`![ignored](https://images.openai.com/not-an-image)`"].join("\n\n")]},
      metadata:{content_references:[group,slide,chart]}},
    {author:{role:"tool",name:"python"},metadata:{ada_visualizations:[{type:"table",title:"数据表",file_id:"dataframe"}],
      aggregate_result:{messages:[{message_type:"image",image_url:"sediment://plot"}]}}},
    {author:{role:"assistant"},content:{content_type:"text",parts:[code]},
      metadata:{model_dil_v2:{code,fallbackMarkdown:"卡片文字",constants:{image_url:origin+"card"}}}},
    {author:{role:"assistant"},content:{content_type:"text",parts:[code]},
      metadata:{model_dil_v2:{code,fallbackMarkdown:"未渲染时的可检索文字"}}},
    {author:{role:"assistant"},content:{content_type:"text",parts:["前文 \uE200unknown\uE201 后文"]},
      metadata:{content_references:[{type:"client_defined_widget",matched_text:"\uE200unknown\uE201",
        data:{widget_type:"unknown",title:"新组件",content:"PRIVATE_WIDGET_BODY"}}]}}
  ];
  const source={conversation_id:"synthetic-image",title:"合成档案 ZIP",mapping:{},current_node:"n"+(messages.length-1)};
  messages.forEach((m,i)=>{
    source.mapping["n"+i]={parent:i?"n"+(i-1):null,children:i+1<messages.length?["n"+(i+1)]:[],
      message:{...m,id:["u","a","table","card","broken","unknown"][i],create_time:1700000000+i}};
  });
  if(continued){
    source.mapping.n5.children=["n6"];
    source.current_node="n6";
    source.mapping.n6={parent:"n5",children:[],message:{id:"next",create_time:1700000006,
      author:{role:"user"},content:{content_type:"text",parts:["新增的消息"]},
      metadata:{attachments:[{id:"later",name:"报告 [中文] #1.csv"}]}}};
  }
  return source;
}
async function archive({continued=false,...options}={}){
  const requests=[];
  const payloads={first:"first file",second:"second file",later:"new file",unicode:"portable",picture:large,plot:tiny,
    dataframe:"city,n\n上海,42\n",generated:"answer,2\n"};
  const run=await capture({image:false,deviceMemory:8,...options,media:async (url,opts,side)=>{
    const u=new URL(url);
    if(u.pathname==="/backend-api/conversation/synthetic-image")return Response.json(fixture(continued));
    if(u.pathname==="/api/auth/session")return;
    requests.push({url,side});
    if(u.origin==="https://images.openai.com"){
      if(u.pathname==="/gone")return new Response(null,{status:410});
      return new Response(u.pathname==="/vector"?svg:u.pathname==="/c"?gif:tiny);
    }
    if(u.pathname.startsWith("/backend-api/files/download/"))
      return Response.json({download_url:"https://fixture.oaiusercontent.com/"+u.pathname.split("/").pop()});
    if(u.pathname.endsWith("/interpreter/download")){
      const path=u.searchParams.get("sandbox_path");
      if(path==="/mnt/data/结果 #1 (2).csv")return new Response(null,{status:404});
      if(path==="/mnt/data/%E7%BB%93%E6%9E%9C%20%231%20(2).csv")return Response.json({download_url:"https://fixture.oaiusercontent.com/generated"});
      throw Error("unexpected interpreter path");
    }
    if(u.hostname==="fixture.oaiusercontent.com")return new Response(payloads[u.pathname.slice(1)]);
  },renderStatic:async (m,opts)=>ReaderStatic.capture(m,{...opts,pictures:[],render:async()=>{
    if(m.id==="broken")throw Error("synthetic renderer failure");
    // Only the raster/renderer boundary is fake. Use actual static assembly,
    // asset ownership checks, OPFS writer, resumable transport and receipt.
    const picture=()=>Uint8Array.from(tiny).buffer;
    return {parts:[{kind:"md",md:"卡片之前"},{kind:"card",png:picture(),md:"卡片文字\n\n其他状态"},
      {kind:"app",png:picture(),md:"AppBlock 静态内容"},{kind:"md",md:"卡片之后"}]};
  }})});
  return {run,requests,payloads};
}
async function ordinary({tail=""}={}){
  const {runExport}=require("../../scripts/edge-harness.cjs");
  const raw=fixture();
  raw.current_node="n2";raw.mapping.n2.children=[];
  for(const id of ["n3","n4","n5"])delete raw.mapping[id];
  const user=raw.mapping.n0.message;
  user.metadata.attachments.push({id:"third",name:"报告 [中文] #1.CSV"},{id:"fourth",name:"NUL.txt"});
  raw.mapping.n1.message.content.parts.push("[缺件](sandbox:/mnt/data/expired.csv)");
  if(tail)raw.mapping.n1.message.content.parts.push(tail);
  return runExport(raw,{realZip:true,message(m){
    if(m.type!=="archive:image")return;
    if(m.url===origin+"gone")return {error:"expired"};
    if(m.url===origin+"vector")return {type:"image/svg+xml",data:svg.toString("base64")};
    if(m.url===origin+"c")return {type:"image/gif",data:gif.toString("base64")};
    return {type:"image/png",data:tiny.toString("base64")};
  },respond(path,w){
    if(path.includes("interpreter/download?")&&path.includes("expired.csv"))return {status:410,ok:false};
    if(path.startsWith("https://files.example/")){
      const src=decodeURIComponent(path.slice("https://files.example/".length));
      const id=/\/files\/download\/([\w-]+)/.exec(src)?.[1]||"generated";
      const data={first:"x\n1\n",second:"x\n2\n",third:"x\n3\n",fourth:"fourth",unicode:"portable",
        dataframe:"city,n\n上海,42\n",generated:"answer,2\n",picture:large,plot:tiny}[id];
      return {ok:true,blob:async()=>new w.Blob([data],{type:Buffer.isBuffer(data)?"image/png":"text/plain"})};
    }
  }});
}
module.exports={archive,ordinary,example,message,mermaid,sandbox,origin,tiny,svg,gif,group,slide,chart,png};
