// Poll only states in which Reader can still make progress without the user.
globalThis.ReaderTransferState = s => {
  const percent=Number.isSafeInteger(s.progress)&&s.progress>=0&&s.progress<=100?s.progress:null;
  if(s.status==="committed") return /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(s.conversation_id||"")
    ? {phase:"done",active:false,cid:s.conversation_id,title:String(s.title||"").slice(0,512),review:null,
       result:s.result?.version===1?s.result:null,settledAt:Date.now(),diagnostic:null,
       ...(typeof s.source_digest==="string"&&/^[a-f0-9]{64}$/.test(s.source_digest)?{savedSourceDigest:s.source_digest}:{})}
    : {phase:"result-unavailable",active:false,cid:null,title:null,review:null,diagnostic:{category:"unavailable",stage:"server"}};
  if(s.status==="canceled"||s.status==="cancelled"||s.state==="CANCELED")
    return {phase:"cancelled",active:false,review:null,diagnostic:{category:"cancelled",stage:"server"}};
  if(["paused","blocked","failed","needs_grouping","resolving"].includes(s.status)||
    ["PAUSED","BLOCKED","FAILED","NEEDS_GROUPING","RESOLVING"].includes(s.state))
    return {phase:"attention",active:false,review:null,
      diagnostic:globalThis.ReaderProgress?.failure?.(s.failure)||{category:"server",stage:"server"}};
  const waitReason=globalThis.ReaderProgress?.waitReason?.(s);
  if(waitReason)return {phase:"resource-wait",active:true,percent,waitReason,resourceRetryAt:ReaderProgress.retryTime(s),diagnostic:null};
  if(["analyzing","queued","processing"].includes(s.status)||
    ["COLLECTING","ANALYZING","IMPORTING","CANCELING"].includes(s.state))return {phase:"processing",active:true,percent,serverUnits:globalThis.ReaderProgress?.serverUnits?.(s.progress_units)||null,diagnostic:null};
  return {phase:"check",active:false,review:null,diagnostic:{category:"unknown",stage:"server"}};
};
