// Execute the actual Offline Reader exporter against synthetic storage.
// No API responses, package structure or serialized records are forged.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {createRequire} from "node:module";
import {mkdirSync,readFileSync,writeFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import {join} from "node:path";
const root=fileURLToPath(new URL("../../",import.meta.url));
const require=createRequire(join(root,"apps/web/package.json")),ts=require("typescript");
const compile=file=>ts.transpileModule(readFileSync(join(root,"apps/web/lib",file),"utf8"),{
  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;
const stable="2026-12-03T00:00:00.000Z";
class FixedDate extends Date {constructor(...args){super(...(args.length?args:[stable]));}}
const cid="11111111-1111-4111-8111-111111111111",aid="22222222-2222-4222-8222-222222222222";
const mid="33333333-3333-4333-8333-333333333333",vid="44444444-4444-4444-8444-444444444444";
const bytes=Buffer.from("Synthetic offline attachment\n"),sha=createHash("sha256").update(bytes).digest("hex");
const conversation={id:cid,title:"Synthetic offline recovery",display_title:"Synthetic offline recovery",
  description_markdown:"Offline description",created_at:stable,updated_at:stable,offline_revision:"synthetic"};
const messages=[{id:mid,conversation_id:cid,role:"assistant",order_key:"000001",created_at:stable,
  current_version:{id:vid,version_number:1,display_text:`Offline **answer**.\n[report](cr-asset://${aid})`,created_at:stable}}];
const attachment={id:aid,conversation_id:cid,original_filename:"offline.txt",display_name:"Offline report",
  sha256:sha,byte_size:bytes.length,detected_mime_type:"text/plain",status:"available",scan_status:"clean",
  occurrences:[{message_id:mid,message_version_id:vid,placement:"inline",display_order:0,occurrence_key:"synthetic"}]};
const query=rows=>({where:()=>({equals:()=>({toArray:async()=>rows,sortBy:async()=>rows,first:async()=>rows[0]})})});
let missing=false;
const db={transaction:async(_mode,_tables,read)=>read(),conversations:{get:async()=>conversation},
  messages:query(messages),annotations:query([]),notebooks:query([]),attachments:query([attachment])};
const annotation={exports:{}};
new Function("module","exports",compile("annotation-document.ts"))(annotation,annotation.exports);
const sha256Module={},streamModule={};
new Function("exports",compile("offline-sha256.ts"))(sha256Module);
new Function("require","exports",compile("offline-export-stream.ts"))(name=>name==="./offline-sha256"?sha256Module:require(name),streamModule);
const output={exports:{}};
new Function("require","module","exports","Date",compile("offline-export.ts"))(name=>{
  if(name==="./offline-access")return{captureOfflineAccess:()=>({}),assertOfflineAccess:()=>{}};
  if(name==="./offline-db")return{offlineDb:db,getOfflineAttachmentResponse:async()=>missing?null:new Response(bytes)};
  if(name==="./offline-sha256")return sha256Module;
  if(name==="./offline-export-stream")return streamModule;
  if(name==="./offline-continuation")return{readOfflineContinuation:async()=>null};
  if(name==="./annotation-document")return annotation.exports;
  return require(name);
},output,output.exports,FixedDate);
const fixtures=join(root,"apps/api/tests/fixtures/context-offline");
for(const mode of ["full","metadata","missing"]){
  missing=mode==="missing";
  const value=await output.exports.exportOfflineConversation(cid,{format:"context",includeAttachments:mode!=="metadata",
    includeDescription:true,includeAnnotations:true,includeNotebook:true,includeContinuation:false});
  const data=Buffer.from(await value.blob.arrayBuffer()),file=join(fixtures,`${mode}.context.zip`);
  assert.equal(value.missingAttachmentCount,missing?1:0);
  if(process.argv.includes("--write-fixtures")){mkdirSync(fixtures,{recursive:true});writeFileSync(file,data);}
  else assert.deepEqual(require("fflate").unzipSync(data),require("fflate").unzipSync(readFileSync(file)),
    "Actual exporter content no longer matches the cross-language restore fixture (ZIP timestamps may differ).");
}
console.log("3 actual Offline Reader exports verified against API restore fixtures.");
