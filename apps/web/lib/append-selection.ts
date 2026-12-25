/** Half-open source ranges. Large selections never expand into per-message sets. */
export type AppendRange = [number, number];
export type AppendSelection =
  | {indexes:number[];ranges?:never;selected_count?:never}
  | {ranges:AppendRange[];selected_count:number;indexes?:never};

export const LEGACY_APPEND_LIMIT = 250;
export const APPEND_RANGE_LIMIT = 4096;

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

export function appendSelectionPayload(ranges:ReadonlyArray<AppendRange>,supportsRanges:boolean, limits={max_ranges:APPEND_RANGE_LIMIT,legacy_max_indexes:LEGACY_APPEND_LIMIT}):AppendSelection {
  const selected_count=appendSelectedCount(ranges);
  if(!Number.isSafeInteger(selected_count)||selected_count<=0||(limits.max_ranges>0&&ranges.length>limits.max_ranges))throw new Error("Selection encoding limit");
  // Zero lifts the quota on a range-capable Reader. An older Reader still
  // needs a bounded index list, even if it sends no usable index budget.
  const legacyLimit=limits.legacy_max_indexes||LEGACY_APPEND_LIMIT;
  if(selected_count<=legacyLimit&&(!supportsRanges||selected_count<=LEGACY_APPEND_LIMIT)){
    const indexes:number[]=[];
    for(const [start,end] of ranges)for(let i=start;i<end;i++)indexes.push(i);
    // Prefer the shorter encoding so a compact interval can still fit a
    // small configured decision budget. Never expand a large range to compare.
    if(!supportsRanges||JSON.stringify({indexes}).length<=JSON.stringify({ranges,selected_count}).length)return {indexes};
  }
  if(!supportsRanges)throw new Error(`Reader supports up to ${legacyLimit} selected messages`);
  return {ranges:ranges.map(([start,end])=>[start,end]),selected_count};
}
