// Only measured counters cross the source/extension boundary. Titles, file names and URLs stay private.
globalThis.ReaderProgress = (() => {
  const cardStages = new Set(["card-images", "card-text", "card-render", "card-states", "native", "native-wait", "restore"]);
  const stages = new Set(["source", "index", "messages", "asset", "package", "upload", "upload-wait", ...cardStages]);
  const numeric = ["done", "total", "pages", "messages", "files"];
  const cumulative = ["sourceBytes", "sourcePages", "indexedNodes", "messageCount", "textBytes",
    "assetBytes", "filesStarted", "filesSucceeded", "filesFailed", "filesDiscovered", "filesTotal",
    "unresolvedResources", "packageBytes", "uploadBytes"];
  const count = n => Number.isSafeInteger(n) && n >= 0;
  function measurements(value) {
    const result = {};
    for (const key of cumulative) if (count(value?.[key])) result[key] = value[key];
    if (count(value?.serverProgress) && value.serverProgress <= 100) result.serverProgress = value.serverProgress;
    return result;
  }
  // These are explicit measurements, not deltas. Page/file-local done resets
  // cannot establish bytes read, successful files, or a final resource total.
  function accumulate(previous, next) {
    const result = measurements(previous), incoming = measurements(next);
    if (next?.stage === "index" && count(next.done))
      incoming.indexedNodes = Math.max(incoming.indexedNodes || 0, next.done);
    for (const [key, value] of Object.entries(incoming)) {
      result[key] = key === "uploadBytes" || key === "serverProgress" ? value : Math.max(result[key] || 0, value);
    }
    return result;
  }
  const categories = new Set(["network", "auth", "permission", "source", "cancelled", "local-storage",
    "server-storage", "limit", "conflict", "protocol", "unavailable", "server", "unknown"]);
  const failureCodes = new Set(["APPEND_REVIEW_CHANGED", "DOCUMENT_NOT_TRANSCRIPT", "IMPORT_MESSAGE_TOO_LARGE", "IMPORT_PLAN_INVALID",
    "IMPORT_ATTACHMENT_BLOCKED", "IMPORT_ATTACHMENT_UNAVAILABLE", "IMPORT_SCANNER_UNAVAILABLE",
    "ACCOUNT_STORAGE_EXCEEDED", "STORAGE_POLICY_CHANGED", "IMPORT_RESOURCE_WAIT_EXPIRED", "IMPORT_SOURCE_EXPIRED", "IMPORT_STORAGE_FULL", "IMPORT_WORKSPACE_EXCEEDED", "MANIFEST_ASSET_MISSING",
    "MANIFEST_ASSET_PATH_INVALID", "MARKDOWN_EMPTY", "MARKDOWN_ENCODING_INVALID", "MARKDOWN_FENCE_UNCLOSED",
    "MARKDOWN_RESOURCE_MISSING", "NO_MESSAGE_STRUCTURE", "READER_PACKAGE_INVALID", "SMALL_IMPORT_BUDGET_EXCEEDED",
    "SOURCE_CHANGED", "SOURCE_MISSING", "SOURCE_PATH_INVALID", "TASK_FAILED", "UPLOAD_MEMORY_PRESSURE",
    "UPLOAD_QUEUE_FULL", "UPLOAD_QUEUE_TIMEOUT", "ZIP_COMPRESSION_UNSAFE", "ZIP_CRC_INVALID", "ZIP_ENTRY_LIMIT",
    "ZIP_EXPANDED_LIMIT", "ZIP_INVALID", "ZIP_MANIFEST_INVALID", "ZIP_MARKDOWN_REQUIRED", "ZIP_MEMBER_TOO_LARGE",
    "ZIP_MEMBER_UNSUPPORTED", "ZIP_METADATA_LIMIT", "ZIP_PATH_DEPTH_LIMIT", "ZIP_PATH_DUPLICATE",
    "ZIP_PATH_UNSAFE", "ZIP_SOURCE_CHANGED"]);
  const failureStages = new Set(["admission", "analysis", "archive", "commit", "file", "grouping",
    "mapping", "normalization", "validation"]);
  const sourceCodes = new Set(["SOURCE_FORMAT_INVALID","SOURCE_PAGE_INVALID","SOURCE_PAGE_CHANGED","SOURCE_BRANCH_UNVERIFIED",
    "SOURCE_ATTACHMENT_FAILED","SOURCE_HTTP_FAILED","SOURCE_READ_FAILED","CAPTURE_CANCELLED","NETWORK_UNAVAILABLE","CAPTURE_INTERRUPTED"]);
  const codes = new Set([...failureCodes,...sourceCodes, "ACCESS_RENEWED", "IMPORT_DISABLED", "READER_TRANSFER_PENDING", "READER_TRANSFER_CANCELED", "READER_TRANSFER_OFFSET",
    "IMPORT_UPLOAD_REQUEST_PENDING", "FILE_TOO_LARGE", "UPLOAD_RECEIPT_INVALID", "UPLOAD_OFFSET_INVALID",
    "UPLOAD_RECEIPT_UNCONFIRMED", "PACKAGE_MISSING", "CAPTURE_INTERRUPTED", "CAPTURE_CANCELLED",
    "LOCAL_STORAGE_FULL","STAGING_FOLDER_UNAVAILABLE", "SOURCE_UNAVAILABLE", "NETWORK_UNAVAILABLE","EXTENSION_IMPORT_RETRY_REVIEW","TASK_EXECUTION_STOPPING"]);
  const statuses = new Set([400, 401, 403, 404, 408, 409, 410, 413, 415, 422, 429, 500, 502, 503, 504, 507]);
  const recoveries = new Set(["retry_existing", "free_storage", "reconnect", "review_in_reader", "system_support","check_source"]);
  function diagnostic(value) {
    if (!value || !categories.has(value.category)) return null;
    const result = {category: value.category};
    if (stages.has(value.stage) || failureStages.has(value.stage) || value.stage === "server") result.stage = value.stage;
    if (statuses.has(value.status)) result.status = value.status;
    if (codes.has(value.code)) result.code = value.code;
    if (recoveries.has(value.recovery)) result.recovery = value.recovery;
    if (["READER_PACKAGE_INVALID","IMPORT_ATTACHMENT_BLOCKED","IMPORT_ATTACHMENT_UNAVAILABLE"].includes(result.code))
      result.recovery = "system_support";
    if (result.code === "IMPORT_SOURCE_EXPIRED") result.recovery = "check_source";
    if (result.category === "server" && result.code === "ACCOUNT_STORAGE_EXCEEDED") {
      const {remaining_bytes,shortage_bytes}=value.space||{};
      if(count(remaining_bytes)&&count(shortage_bytes)&&shortage_bytes>0)
        result.space={remaining_bytes,shortage_bytes};
    }
    return result;
  }
  function failure(value) {
    if (!value || typeof value !== "object") return null;
    const known = failureCodes.has(value.code) && failureStages.has(value.stage);
    return diagnostic({category: "server", code: known ? value.code : "TASK_FAILED",
      stage: known ? value.stage : "analysis",
      recovery: known && recoveries.has(value.recovery) ? value.recovery : "system_support",space:value.space});
  }
  function storageBlocked(d) {
    return d?.category==="server"&&["IMPORT_STORAGE_FULL","ACCOUNT_STORAGE_EXCEEDED"].includes(d.code);
  }
  function failureLabel(job,zh) {
    if(!["attention","append-attention"].includes(job?.phase)||job.receiptIssue)return "";
    const d=diagnostic(job.diagnostic);
    if(d?.code==="IMPORT_SOURCE_EXPIRED")return zh?"导入原件已过期":"Source upload expired";
    if(d?.code==="IMPORT_ATTACHMENT_BLOCKED")return zh?"安全检查已拦截附件":"Attachment blocked by a security check";
    if(d?.code==="IMPORT_ATTACHMENT_UNAVAILABLE")return zh?"附件暂不可用":"Attachment unavailable";
    if(d?.code==="IMPORT_SCANNER_UNAVAILABLE")return zh?"附件安全检查未完成":"Attachment scan incomplete";
    if(!storageBlocked(d))return "";
    const saving=d.stage==="commit",disk=d.code==="IMPORT_STORAGE_FULL";
    if(zh)return (saving?"保存未完成":"分析未完成")+" · "+(disk?"服务器磁盘空间不足":"账户空间不足");
    return (saving?"Save incomplete":"Analysis incomplete")+" · "+(disk?"Server disk full":"Account storage full");
  }
  function failureHelp(job,zh) {
    if(!failureLabel(job,zh))return "";
    const d=diagnostic(job.diagnostic),s=d.space;
    if(d.code==="IMPORT_ATTACHMENT_BLOCKED")
      return zh?"未保存本次内容。请检查原对话中的附件，再重新选择来源。":"Nothing was saved. Review the original attachments before choosing the source again.";
    if(d.code==="IMPORT_ATTACHMENT_UNAVAILABLE")
      return zh?"未保存本次内容。请联系管理员检查附件存储。":"Nothing was saved. Ask an administrator to check attachment storage.";
    if(d.code==="IMPORT_SCANNER_UNAVAILABLE")
      return job.recoveryAction==="retry"&&!job.retryRefused?
        (zh?"请联系管理员检查扫描服务，恢复后继续原导入。":"Ask an administrator to check the scanner, then resume the original import."):
        (zh?"请联系管理员检查扫描服务，恢复后到 Reader 核对原任务。":"Ask an administrator to check the scanner, then review the task in Reader.");
    if(d.code==="IMPORT_SOURCE_EXPIRED"){
      return job.phase==="append-attention"?
        (zh?"请重新选择节选，再到 Reader 核对目标对话。":"Choose the excerpt again, then check the destination in Reader."):
        (zh?"原件只保留 24 小时。请重新选择来源并上传。":"Uploads expire after 24 hours. Choose the source again to upload it.");
    }
    const gap=s?(zh?`当时可用 ${size(s.remaining_bytes)}，还差 ${size(s.shortage_bytes)}。`:
      `At the time, ${size(s.remaining_bytes)} was available. ${size(s.shortage_bytes)} more was needed. `):"";
    const fix=d.code==="IMPORT_STORAGE_FULL"?
      (zh?"请联系管理员清理服务器磁盘。":"Ask the administrator to free server disk space. "):
      (zh?"请在 Reader「数据与备份」中释放空间，或申请提额。":"Free space in Reader under Data & backup or request a higher limit. ");
    const next=job.retryRefused?(zh?"请在 Reader 核对原任务，原件已过期时需重新选择来源。":"Check the original task in Reader. Choose the source again if it expired."):
      job.mode==="append"?(zh?"随后在 Reader 核对追加。":"Then review the append in Reader."):
      job.recoveryAction==="retry"?(zh?"随后继续原导入。":"Then resume the original import."):"";
    return (gap+fix+next).trim();
  }
  function waitReason(value) {
    const reason=value?.wait?.reason;
    return value?.phase==="waiting_resources"&&["queued","analyzing","processing"].includes(value.status)&&
      ["UPLOAD_MEMORY_PRESSURE","UPLOAD_QUEUE_TIMEOUT","UPLOAD_QUEUE_FULL"].includes(reason)?reason:null;
  }
  function retryTime(value) {
    const stamp=value?.wait?.next_retry_at;
    if(!waitReason(value)||typeof stamp!=="string"||stamp.length>40||!/(Z|[+-]\d\d:\d\d)$/.test(stamp))return null;
    const ms=Date.parse(stamp);
    return Number.isFinite(ms)?ms:null;
  }
  // A source port cannot declare a server failure, resumable upload, or arbitrary diagnostic text.
  const sourceReasons={SOURCE_FORMAT_INVALID:["来源格式无法识别","Unrecognized source format"],SOURCE_PAGE_INVALID:["分页信息无效","Invalid history page"],
    SOURCE_PAGE_CHANGED:["重叠分页记录不一致","Overlapping history records differ"],SOURCE_BRANCH_UNVERIFIED:["无法确认当前分支","Branch not verified"],
    SOURCE_ATTACHMENT_FAILED:["附件读取失败","File read failed"],SOURCE_HTTP_FAILED:["来源请求失败","Source request failed"],NETWORK_UNAVAILABLE:["网络中断","Network interrupted"]};
  function sourceReason(code,zh){
    return Object.hasOwn(sourceReasons,code)?sourceReasons[code][zh?0:1]:"";
  }
  function scheduledCheck(job){
    if(job?.active||!["check","upload-paused","upload-unknown"].includes(job?.phase))return false;
    return Number.isSafeInteger(job.nextCheckAt)&&job.nextCheckAt>0;
  }
  function holdsSource(job){
    return !!job&&!["cancelled","done","append-complete","result-unavailable"].includes(job.phase)&&(job.active||job.packageReady||!!job.review||job.phase==="attention"&&job.recoveryAction==="retry"||
      ["source-starting","review","check","upload-unknown","reconnect","access-denied"].includes(job.phase)||!!job.receiptIssue);
  }
  function effectiveJob(job,jobs){
    if(job?.phase!=="superseded"||!job.useOriginal)return job;
    return jobs.find(p=>p.key===job.useOriginal&&p.device===job.device&&p.sourceKey===job.sourceKey&&
      ["done","cancelled","result-unavailable"].includes(p.phase))||job;
  }
  function watchReceipt(job){
    return !!job&&!job.active&&!job.replacedBy&&job.diagnostic?.code!=="IMPORT_SOURCE_EXPIRED"&&!["cancelled","done","append-complete","result-unavailable"].includes(job.phase)&&
      (job.packageReady&&job.phase==="upload-paused"&&(job.transferStarted||!job.diagnostic)||["attention","append-attention","append-ready","review","check","upload-unknown","reconnect","access-denied"].includes(job.phase)||!!job.receiptIssue);
  }
  function recoveryAction(receipt){
    if(!receipt||receipt.mode==="selective_append"||receipt.review||receipt.failure?.code==="IMPORT_SOURCE_EXPIRED")return null;
    if(receipt.status==="paused"&&receipt.user_paused===true)return "manual-resume";
    const d=failure(receipt.failure);
    if(receipt.status==="paused"||receipt.status==="failed"&&(d?.recovery==="retry_existing"||
        d?.code==="IMPORT_STORAGE_FULL"&&d.recovery==="free_storage"))return "retry";
    const f=receipt.failure;
    return receipt.status==="failed"&&f?.code==="TASK_FAILED"&&["analysis","commit"].includes(f.stage)&&f.recovery==="system_support"?"recapture":null;
  }
  function canRecapture(job){
    const intent=job?.intent;
    return job?.recoveryAction==="recapture"&&job.phase==="attention"&&!job.active&&!job.packageReady&&!job.review&&
      !job.receiptIssue&&!job.contentDecision&&!job.recaptureUsed&&!job.replacementOf&&!job.replacedBy&&job.mode!=="append"&&!job.partial&&!Object.values(job.losses||{}).some(Number)&&
      !!intent&&intent.version===1&&/^[a-f0-9]{64}$/.test(intent.scope)&&/^[a-f0-9]{64}$/.test(intent.branch)&&
      typeof intent.user==="string"&&!!intent.user&&typeof intent.textOnly==="boolean"&&
      [intent.project,intent.existing].every(id=>id===null||typeof id==="string"&&/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(id));
  }
  function sourceDiagnostic(error,stage="source"){
    if(error?.code==="STAGING_FOLDER_UNAVAILABLE")return diagnostic({code:error.code,stage,category:"local-storage"});
    const code=error?.name==="AbortError"?"CAPTURE_CANCELLED":sourceCodes.has(error?.code)?error.code:"SOURCE_READ_FAILED";
    const status=code==="SOURCE_HTTP_FAILED"?error?.status:undefined;
    return diagnostic({code,stage:["source","index","messages","asset"].includes(stage)||cardStages.has(stage)?stage:"source",status,
      category:code==="CAPTURE_CANCELLED"?"cancelled":status===401?"auth":status===403?"permission":
        code==="NETWORK_UNAVAILABLE"||status===429||status>=500?"network":"source",
      recovery:code==="CAPTURE_CANCELLED"?undefined:"check_source"});
  }
  // The device only observes. In particular, a committed legacy receipt with
  // no measured outcome is not proof that every selected item was appended.
  function appendReceipt(value) {
    if(value?.mode!=="selective_append")return null;
    const out={phase:"check",active:false,diagnostic:null,appendResult:null},result=value.result;
    if(value.status==="committed"){
      out.phase="append-complete";
      if(count(result?.added)&&count(result.skipped)&&typeof result.partial==="boolean")
        out.appendResult={added:result.added,skipped:result.skipped,partial:result.partial,
          ...(result.created===true?{created:true}:{})};
    }else if(value.status==="failed"||value.status==="paused"&&value.failure?.code==="IMPORT_SOURCE_EXPIRED"){
      out.phase="append-attention";
      out.diagnostic=failure(value.failure)||{category:"server",stage:"server"};
    }else if(["canceled","cancelled"].includes(value.status)){out.phase="cancelled";}
    else if(["analyzing","queued","processing"].includes(value.status)){
      out.waitReason=waitReason(value);
      if(out.waitReason)out.resourceRetryAt=retryTime(value);
      out.phase=out.waitReason?"resource-wait":"processing";out.active=true;
      if(count(value.progress)&&value.progress<=100)out.percent=value.progress;
    }else if(["previewed","resolving","needs_grouping","paused","blocked"].includes(value.status)){
      out.phase="append-ready";
    }
    return out;
  }
  function snapshot(value) {
    if (!value || !stages.has(value.stage)) return null;
    const step = {stage: value.stage};
    for (const key of numeric) {
      if (count(value[key])) step[key] = value[key];
    }
    if (!step.total || step.done > step.total) delete step.total;
    if(step.stage==="index"&&count(value.checkedBytes)&&count(value.checkTotal)&&value.checkedBytes<=value.checkTotal){
      step.checkedBytes=value.checkedBytes;step.checkTotal=value.checkTotal;
    }
    return Object.assign(step, measurements(value));
  }
  function size(n) {
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${(n / 1024).toFixed(1)} KiB`;
    return `${(n / 1048576).toFixed(1)} MiB`;
  }
  function describe(value, zh) {
    const step = snapshot(value);
    if (!step) return "";
    const L = (c, e) => zh ? c : e;
    const labels = {
      source: L("读取对话", "Reading conversation"), index: L("核对来源", "Indexing source"),
      messages: L("整理消息", "Preparing messages"), asset: L("接收附件", "Receiving file"),
      package: L("生成导入包", "Preparing archive"), upload: L("上传到 Reader", "Uploading to Reader"),
      "upload-wait": L("已排队，等待上传", "Queued for upload"),
      "card-images": L("准备本条回答的卡片图片", "Preparing this reply’s card images"),
      "card-text": L("恢复卡片文字", "Recovering card text"),
      "card-render": L("渲染本条回答的卡片", "Rendering this reply’s cards"),
      "card-states": L("读取卡片其他状态", "Reading other card states"),
      native: L("保存本条回答的交互画面", "Capturing this reply’s interactive views"),
      "native-wait": L("回到此对话页后继续保存交互画面", "Return to this tab to capture its interactive view"),
      restore: L("恢复阅读位置", "Restoring reading position")
    };
    const parts = [labels[step.stage]];
    if ((step.stage === "source" || step.checkedBytes!==undefined) && step.pages) parts.push(L(`第 ${step.pages} 页`, `page ${step.pages}`));
    if(step.checkedBytes!==undefined)parts.push(size(step.checkedBytes)+" / "+size(step.checkTotal));
    if (step.stage === "asset" && step.files) parts.push(L(`第 ${step.files} 个`, `file ${step.files}`));
    if (step.done !== undefined) {
      const format = ["index","messages"].includes(step.stage)||cardStages.has(step.stage) ? String : size;
      parts.push(format(step.done) + (step.total ? " / " + format(step.total) : ""));
    }
    return parts.join(" · ");
  }
  function serverUnits(value){
    if(value?.stage==="search"&&count(value.done)&&value.done>0&&value.total===undefined)return {stage:"search",done:value.done};
    if(!value||!["archives","recognition","validation","draft","messages","checking_draft","checking_sources","saving_attachments"].includes(value.stage)||!count(value.done)||!count(value.total)||!value.total||value.done>value.total)return null;
    return {stage:value.stage,done:value.done,total:value.total};
  }
  function batchText(job,zh){
    if(!["received","processing","queued","resource-wait"].includes(job.phase))return currentText(job,zh);
    const units=job.phase==="processing"&&serverUnits(job.serverUnits);
    if(!units)return currentText({...job,step:null,stats:{}},zh);
    if(units.stage==="search")return zh?`构建搜索索引 · 已索引 ${units.done} 项`:`Building search index · ${units.done} documents indexed`;
    if(units.stage==="checking_sources")return `${zh?"校验来源文件":"Verifying source files"} · ${size(units.done)} / ${size(units.total)}`;
    const stages={messages:["写入消息","Saving messages"],archives:["读取归档","Reading archive"],recognition:["识别内容","Recognizing content"],validation:["核对内容","Checking content"],draft:["准备写入","Preparing to save"],
      checking_draft:["核对消息","Checking messages"],saving_attachments:["保存附件","Saving attachments"]};
    return `${stages[units.stage][zh?0:1]} · ${units.done}/${units.total}`;
  }
  function currentText(job,zh){
    const {phase,step}=job,stats=accumulate(job.stats,step);
    if(phase==="upload-wait")return zh?"已排队，等待上传":"Queued for upload";
    if(["received","processing","queued","resource-wait"].includes(phase)){
      if(phase==="resource-wait"){
        const reason=job.waitReason==="UPLOAD_MEMORY_PRESSURE"?(zh?"等待可用内存":"Waiting for memory"):
          ["UPLOAD_QUEUE_FULL","UPLOAD_QUEUE_TIMEOUT"].includes(job.waitReason)?(zh?"正在排队":"Queued"):
          (zh?"等待 Reader 可用资源":"Waiting for Reader resources");
        const time=Number.isSafeInteger(job.resourceRetryAt)&&job.resourceRetryAt>Date.now()
          ?new Date(job.resourceRetryAt).toLocaleTimeString(zh?"zh-CN":"en-US"):null;
        return reason+(time?(zh?` · 计划于 ${time} 自动重试`:` · Automatic retry scheduled for ${time}`):
          (zh?" · 自动重试":" · Automatic retry"));
      }
      const label=
        phase==="received"?(zh?"Reader 已接收":"Received by Reader"):(zh?"Reader 正在处理":"Reader is processing");
      return label+(count(stats.serverProgress)&&stats.serverProgress>0?` · ${stats.serverProgress}%`:"");
    }
    const label=describe(step,zh);
    return [label,(count(stats.sourceBytes)||count(stats.assetBytes))&&(zh?"累计读取 ":"Total read ")+size((stats.sourceBytes||0)+(stats.assetBytes||0))].filter(Boolean).join(" · ");
  }
  async function sourceKey(id){
    const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode("Reader source v1\0"+id));
    return Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
  }
  // A preview is evidence, never user consent. The click is tied to the
  // specific received package (request key), device, selection and destination.
  function captureApproval(t,m){
    const hex=v=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
    if(t.batch||t.replacementOf||t.mode!=="save"||m.lineage!=="tree"||!hex(t.sourceKey)||!t.user)return null;
    // A verified browser document can authorize continuing THIS immutable upload,
    // even when ChatGPT omits workspace identity. It cannot attest freshness or
    // authorize a future recapture/account guess (those still require intent).
    const scope=hex(m.scope)&&hex(m.branch)?m.scope:typeof t.doc==="string"&&t.doc?"capture-document:"+t.doc:null;
    if(!scope)return null;
    return {version:1,device:t.device,user:t.user,scope,key:t.attempt,sourceKey:t.sourceKey,
      project:t.project,existing:t.existing,textOnly:t.textOnly,rebind:t.rebind||null,generation:t.generation||null,
      recoverTarget:t.recoverTarget||null};
  }
  function sourceSnapshotValid(s){return !!s&&s.version===1&&Number.isSafeInteger(s.count)&&s.count>0&&
    [s.scope,s.digest].every(v=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v));}
  function updateTargetLabel(t,zh){
    const at=t.saved_at&&new Date(t.saved_at),date=at&&Number.isFinite(at.getTime())?at.toLocaleString():null;
    return [date,`${t.messages} ${zh?"条消息":"messages"}`,t.title].filter(Boolean).join(" · ");
  }
  function reviewPolicy(j,r){
    const a=j.approval,hex=v=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
    const id=v=>typeof v==="string"&&/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(v);
    const bound=!!a&&a.version===1&&j.mode==="save"&&a.device===j.device&&a.key===j.key&&
      !!a.user&&!!a.scope&&typeof a.textOnly==="boolean"&&hex(a.sourceKey)&&a.sourceKey===j.sourceKey&&
      r.source_key===a.sourceKey&&Object.hasOwn(r,"project_id")&&a.project===r.project_id&&
      (a.project===null||id(a.project))&&(a.existing===null||id(a.existing));
    const rebind=bound&&a.existing===null&&r.action==="conflict"&&r.reason==="cleared_target"&&hex(a.rebind)&&hex(a.generation)&&a.generation===r.cleared_generation?a.rebind:null;
    const destination=bound&&!a.lookupPending&&(rebind||(r.action==="new"?a.existing===null:
      ["unchanged","append"].includes(r.action)&&id(a.existing)&&a.existing===r.conversation_id));
    const expectedOmission=bound&&a.textOnly&&j.intent?.textOnly===true&&j.intent.user===a.user&&j.intent.scope===a.scope&&
      j.partial===true&&r.partial===true&&count(j.losses?.files)&&j.losses.files>0&&j.losses.interactions===0&&j.losses.links===0&&
      j.stats?.filesStarted===0&&j.stats?.filesFailed===0;
    const complete=r.partial===false&&!j.partial&&!Object.values(j.losses||{}).some(Number);
    const clean=!!destination&&(complete||expectedOmission)&&r.live_share===false&&!j.recoveryReview&&!j.replacementOf;
    return {bound,rebind,clean,expectedOmission,decision:{receipt:r.receipt,...(expectedOmission?{accept_partial:true}:{}),...(rebind?{rebind}:{})}};
  }
  function contentWarnings(data,textOnly){
    const list=data.warnings||[];
    if(!textOnly)return list.length;
    return Math.max(0,list.length-(data.imageWarnings||list.filter(w=>w==="image").length));
  }
  function reviewReasons(j,zh){
    const r=j.review;if(!r)return [];
    const L=(c,e)=>zh?c:e,{rebind,bound,expectedOmission}=reviewPolicy(j,r),parts=[];
    if(!expectedOmission&&(r.partial||j.partial)){
      const facts=j.coverage,known=facts?.version===1?facts.files:j.stats?.filesFailed;
      if(count(known)&&known>0)parts.push(L(`缺 ${known} 个附件`,`${known} missing file${known===1?"":"s"}`));
      if(facts?.unidentified||!known&&j.losses?.files)parts.push(L("有附件无法确认","Some attachments could not be identified"));
      if(j.losses?.interactions)parts.push(L("部分正文或交互内容未能读取","Some text or interactive content could not be read"));
      if(j.losses?.links)parts.push(L("部分图片或临时链接无法保留","Some images or temporary links could not be retained"));
      if(!parts.length)parts.push(L("原包标为部分内容，缺失范围不明","The package is incomplete; the missing content is unknown"));
    }
    if(r.live_share)parts.push(L("新增消息将进入实时分享","New messages will be visible in a live share"));
    if(r.action==="conflict"&&!rebind)parts.push(({
      cleared_target:L("原件已清除","The original was deleted"),
      other_source_record:L("还有同来源资料，无法确定原件","Other records match this source"),
      target_unavailable:L("原件已不可用","The original is unavailable"),
      target_changed:L("Reader 原文已更改","The saved original was edited"),
      update_target_changed:L("所选原件已改变，请重新选择","The chosen original changed; choose again"),
      source_changed:L("来源分支或正文已更改","The source branch or text changed"),
    })[r.reason]||L("来源与原件不一致","The source does not match the original"));
    if(j.approval&&(!bound||["append","unchanged"].includes(r.action)&&r.conversation_id!==j.approval.existing||
      r.action==="new"&&j.approval.existing))parts.push(L("保存位置或来源已改变","The source or destination changed"));
    if(!parts.length&&j.blockedReceipt===r.receipt)parts.push(L("Reader 未接受上次保存，请按当前状态选择","Reader did not accept the previous save; choose how to proceed"));
    if(j.recoveryReview)parts.push(L("原任务状态已改变","The original task changed"));
    return parts;
  }
  // One trailing update, even if the transfer stalls just after a burst. A phase change is immediate.
  function throttle(publish, delay = 300) {
    let pending, timer, last = -Infinity, stage, totals = {};
    const flush = () => {
      clearTimeout(timer); timer = null;
      if (!pending) return;
      const step = pending; pending = null; last = performance.now(); stage = step.stage;
      publish(step);
    };
    return {
      update(value) {
        const next = snapshot(value);
        if (!next) return;
        // Aggregate explicit totals before coalescing; old callers retain their
        // original step shape and do not acquire guessed cumulative counters.
        totals = accumulate(totals, measurements(next));
        Object.assign(next, totals);
        // A new phase cannot erase the previous phase's last measured bytes.
        // Receivers use that trailing value to distinguish finished reading
        // from a stalled or partial transfer.
        if (pending && pending.stage !== next.stage) flush();
        pending = next;
        const left = delay - (performance.now() - last);
        if (stage !== pending.stage || left <= 0) flush();
        else if (!timer) timer = setTimeout(flush, left);
      },
      flush, close() { clearTimeout(timer); pending = timer = null; }
    };
  }
  function stateTime(job,patch,now=Date.now()){
    const signature=j=>JSON.stringify([j.phase,j.recoveryAction,j.receiptIssue?.category,j.review?.receipt,j.diagnostic?.code,j.result?.action,!!j.replacedBy]);
    return !job||signature(job)!==signature({...job,...patch})?now:job.changedAt||job.settledAt||job.finishedAt||job.startedAt||0;
  }
  return {stateTime,snapshot, describe, throttle, accumulate, diagnostic, sourceDiagnostic, sourceReason, scheduledCheck, failure, appendReceipt,
    storageBlocked,failureLabel,failureHelp,waitReason,retryTime,
    serverUnits,batchText,holdsSource,watchReceipt,recoveryAction,canRecapture,size,currentText,sourceKey,effectiveJob,captureApproval,sourceSnapshotValid,updateTargetLabel,reviewPolicy,reviewReasons,contentWarnings};
})();
