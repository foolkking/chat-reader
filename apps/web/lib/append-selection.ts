/** Half-open source ranges. Large selections never expand into per-message sets. */
export type AppendRange = [number, number];
export type AppendSelection =
  | {indexes:number[];ranges?:never;selected_count?:never}
  | {ranges:AppendRange[];selected_count:number;indexes?:never};

export const LEGACY_APPEND_LIMIT = 250;
export const APPEND_RANGE_LIMIT = 4096;

// Only selection coordinates. Review receipts, permissions, message bodies and
// the destination of a plugin excerpt must come from a fresh interaction.
export type AppendDraft = {
  edition:string; target:string|null; volume:number; count:number;
  page:number; ranges:AppendRange[];
};
// Mirrors the append choices endpoint. A changed page size can safely reset
// the page without changing the selected indexes.
export const APPEND_PAGE_SIZE=40;

export function appendDraftKey(owner:string,id:string) {
  return `chat-reader:append-selection:v1:${owner}:${id}`;
}

export function discardAppendDraft(owner:string|null,id?:string) {
  if(!owner||!id)return;
  try { sessionStorage.removeItem(appendDraftKey(owner,id)); } catch { /* unavailable in this tab */ }
}

export function decodeAppendDraft(raw:string|null,source:{
  edition:string|null; target:string|null; sources:{ordinal:number;count:number}[];
  selection_capabilities?:{ranges:boolean;max_ranges:number;legacy_max_indexes:number};
}):AppendDraft|"invalid"|null {
  if(raw===null)return null;
  try {
    const d=JSON.parse(raw) as AppendDraft;
    if(!d||!source.edition||d.edition!==source.edition||d.target!==source.target
      ||!source.sources.some(s=>s.ordinal===d.volume&&s.count===d.count)
      ||!Number.isSafeInteger(d.page)||d.page<0||d.page>=Math.ceil(d.count/APPEND_PAGE_SIZE)
      ||!Array.isArray(d.ranges))return "invalid";
    let previous=-1;
    for(const pair of d.ranges){
      if(!Array.isArray(pair)||pair.length!==2)return "invalid";
      const [start,end]=pair;
      if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<=previous||end<=start||end>d.count)return "invalid";
      previous=end;
    }
    const caps=source.selection_capabilities;
    const {canRange,canIndex}=appendEncodings(d.ranges,!!caps?.ranges,{
      max_ranges:caps?.max_ranges??APPEND_RANGE_LIMIT,legacy_max_indexes:caps?.legacy_max_indexes??LEGACY_APPEND_LIMIT,
    });
    if(d.ranges.length&&!canRange&&!canIndex)return "invalid";
    return d;
  } catch { return "invalid"; }
}

export function mergeAppendRanges(values:ReadonlyArray<AppendRange>):AppendRange[] {
  const merged:AppendRange[]=[];
  for(const [start,end] of [...values].sort((a,b)=>a[0]-b[0])){
    if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<0||end<=start)throw new Error("Invalid source range");
    const last=merged.at(-1);
    if(last&&start<=last[1])last[1]=Math.max(last[1],end);
    else merged.push([start,end]);
  }
  return merged;
}

export function appendSelectionRanges(value:AppendSelection):AppendRange[] {
  return mergeAppendRanges(value.ranges??value.indexes.map(index=>[index,index+1]));
}

export function appendSelectedCount(ranges:ReadonlyArray<AppendRange>):number {
  return ranges.reduce((total,[start,end])=>total+(end-start),0);
}

export function appendSelectionHas(ranges:ReadonlyArray<AppendRange>,index:number):boolean {
  return ranges.some(([start,end])=>start<=index&&index<end);
}

export function removeAppendRange(ranges:ReadonlyArray<AppendRange>,start:number,end:number):AppendRange[] {
  return ranges.flatMap(([left,right]):AppendRange[]=>{
    if(right<=start||left>=end)return [[left,right]];
    return [...(left<start?[[left,start] as AppendRange]:[]),...(right>end?[[end,right] as AppendRange]:[])];
  });
}

export function equalAppendRanges(left:ReadonlyArray<AppendRange>,right:ReadonlyArray<AppendRange>):boolean {
  return left.length===right.length&&left.every(([start,end],i)=>start===right[i][0]&&end===right[i][1]);
}

type SelectionLimits = {max_ranges:number; legacy_max_indexes:number};

export function appendEncodings(ranges:ReadonlyArray<AppendRange>,supportsRanges:boolean,limits:SelectionLimits) {
  const selected_count=appendSelectedCount(ranges);
  const valid=Number.isSafeInteger(selected_count)&&selected_count>0;
  return {
    selected_count,
    canRange:valid&&supportsRanges&&(!limits.max_ranges||ranges.length<=limits.max_ranges),
    canIndex:valid&&selected_count<=(limits.legacy_max_indexes||LEGACY_APPEND_LIMIT),
  };
}

export function appendSelectionPayload(ranges:ReadonlyArray<AppendRange>,supportsRanges:boolean, limits={max_ranges:APPEND_RANGE_LIMIT,legacy_max_indexes:LEGACY_APPEND_LIMIT}):AppendSelection {
  const {selected_count,canRange,canIndex}=appendEncodings(ranges,supportsRanges,limits);
  if(!canRange&&!canIndex)throw new Error("Selection encoding limit");
  // Only materialize a large index list when it is the sole valid encoding.
  if(canIndex&&(!canRange||selected_count<=LEGACY_APPEND_LIMIT)){
    const indexes:number[]=[];
    for(const [start,end] of ranges)for(let i=start;i<end;i++)indexes.push(i);
    // Prefer the shorter encoding so a compact interval can still fit a
    // small configured decision budget. Never expand a large range to compare.
    if(!canRange||JSON.stringify({indexes}).length<=JSON.stringify({ranges,selected_count}).length)return {indexes};
  }
  return {ranges:ranges.map(([start,end])=>[start,end]),selected_count};
}
