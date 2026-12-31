// Read an explicitly picked archive without unzipping it into memory or fetching resources.
// Names are never filesystem paths. Each extracted member gets an opaque OPFS handle.
globalThis.ReaderZipSource = (() => {
  const utf8 = new TextDecoder("utf-8", {fatal:true});
  const bad = () => { throw Error("archive-format"); };
  const view = b => new DataView(b.buffer, b.byteOffset, b.byteLength);
  const table = Uint32Array.from({length:256}, (_,n) => {
    for(let k=0;k<8;k++)n=(n&1)?0xedb88320^(n>>>1):n>>>1;return n>>>0;
  });
  const safe = n => {if(!Number.isSafeInteger(n)||n<0)bad();return n;};
  const u64 = (v,n) => safe(Number(v.getBigUint64(n,true)));
  const IO=256*1024, DEFLATE_INPUT=4096;
  function name(bytes) {
    const s=utf8.decode(bytes).normalize("NFC");
    if(!s||s.startsWith("/")||s.includes("\\")||/[\x00-\x1f\x7f]/.test(s)||
      s.split("/").some(p=>p===".."||p==="."||p.includes(":")))bad();
    return s;
  }
  async function open(file,check=()=>{}) {
    const read=async(a,n)=>{check();if(a<0||safe(a+n)>file.size)bad();
      const b=new Uint8Array(await file.slice(a,a+n).arrayBuffer());if(b.length!==n)bad();return b;};
    const tail=await read(Math.max(0,file.size-65557),Math.min(file.size,65557)),tv=view(tail);
    let e=-1;for(let p=tail.length-22;p>=0;p--)
      if(tv.getUint32(p,true)===0x06054b50&&p+22+tv.getUint16(p+20,true)===tail.length){e=p;break;}
    if(e<0||tv.getUint16(e+4,true)||tv.getUint16(e+6,true))bad();
    let count=tv.getUint16(e+10,true),bytes=tv.getUint32(e+12,true),offset=tv.getUint32(e+16,true);
    const end=file.size-tail.length+e;
    // A classic single-disk ZIP can use all 65535 entries. It has no room
    // for a ZIP64 record between its complete directory and the end record.
    if((count===65535&&offset+bytes!==end)||bytes===0xffffffff||offset===0xffffffff){
      const loc=view(await read(end-20,20));
      if(loc.getUint32(0,true)!==0x07064b50||loc.getUint32(4,true)||loc.getUint32(16,true)!==1)bad();
      const zipEnd=u64(loc,8),z=view(await read(zipEnd,56));
      if(z.getUint32(0,true)!==0x06064b50||z.getUint32(16,true)||z.getUint32(20,true)||u64(z,24)!==u64(z,32))bad();
      if(u64(z,4)<44||safe(zipEnd+12+u64(z,4))!==end-20)bad();
      count=u64(z,32);bytes=u64(z,40);offset=u64(z,48);
      if(safe(offset+bytes)>zipEnd)bad();
    }else if(tv.getUint16(e+8,true)!==count)bad();
    const limit=safe(offset+bytes);
    if(limit>end||count>bytes/46)bad();
    // Each variable field has a 16-bit length. A single read-ahead window
    // fits even the longest field without materializing the whole directory.
    let base=offset,windowBytes=new Uint8Array();
    async function directory(at,length){
      if(at<offset||safe(at+length)>limit)bad();
      if(at<base||at+length>base+windowBytes.length){
        base=at;windowBytes=await read(at,Math.min(IO,limit-at));
      }
      return windowBytes.subarray(at-base,at-base+length);
    }
    const members=new Map();let pos=offset;
    for(let n=0;n<count;n++){
      check();
      const b=view(await directory(pos,46));if(b.getUint32(0,true)!==0x02014b50)bad();
      const flags=b.getUint16(8,true),method=b.getUint16(10,true),nl=b.getUint16(28,true),xl=b.getUint16(30,true),cl=b.getUint16(32,true);
      if(flags&1||flags&0x40||![0,8].includes(method)||b.getUint16(34,true))bad();
      if((b.getUint32(38,true)>>>16&0xf000)===0xa000)bad();
      let size=b.getUint32(24,true),packed=b.getUint32(20,true),at=b.getUint32(42,true);
      const filename=name(await directory(pos+46,nl)),extra=view(await directory(pos+46+nl,xl));
      if(size===0xffffffff||packed===0xffffffff||at===0xffffffff){
        let found=false;
        for(let p=0;p+4<=xl;){
          const tag=extra.getUint16(p,true),len=extra.getUint16(p+2,true);p+=4;if(p+len>xl)bad();
          if(tag===1){let j=p;const take=()=>{if(j+8>p+len)bad();const v=u64(extra,j);j+=8;return v;};
            if(size===0xffffffff)size=take();if(packed===0xffffffff)packed=take();if(at===0xffffffff)at=take();found=true;}
          p+=len;
        }
        if(!found)bad();
      }
      if(members.has(filename)||at>=offset||size<0||packed<0)bad();
      members.set(filename,{name:filename,flags,method,size,packed,at,crc:b.getUint32(16,true)});
      pos+=46+nl+xl+cl;if(pos>limit)bad();
    }
    if(pos!==limit)bad();
    windowBytes=null;
    async function extractTo(member,handle,report=()=>{},guard=check) {
      const active=()=>{check();if(guard!==check)guard();};
      active();if(members.get(member?.name)!==member)bad();
      const h=view(await read(member.at,30));
      if(h.getUint32(0,true)!==0x04034b50||h.getUint16(6,true)!==member.flags||h.getUint16(8,true)!==member.method)bad();
      const nl=h.getUint16(26,true),xl=h.getUint16(28,true),start=member.at+30+nl+xl;
      if(name(await read(member.at+30,nl))!==member.name||safe(start+member.packed)>offset)bad();
      if(!member.method&&member.size!==member.packed)bad();
      // An origin-wide estimate is neither exact nor a reservation. Let OPFS
      // report a real quota failure at write/close; keep size and CRC checks.
      active();
      const out=await handle.createWritable();let crc=0xffffffff,done=0,written=0;
      async function write(bytes){
        await out.write(bytes);written+=bytes.length;
        report({stage:"source",done:written,total:member.size});active();
      }
      function accept(bytes){
        done+=bytes.length;if(done>member.size)bad();
        for(let i=0;i<bytes.length;i++)crc=table[(crc^bytes[i])&255]^(crc>>>8);
      }
      try{
        // Disk I/O and deflate use independent units. Drain every 4 KiB
        // input before advancing, even for highly compressible members.
        const queued=[];
        const inflate=member.method===8?new fflate.Inflate(part=>{accept(part);queued.push(part);}):null;
        let buffer,used=0;
        async function drain(){
          for(const part of queued){
            for(let j=0;j<part.length;){
              buffer??=new Uint8Array(Math.min(IO,member.size-written));
              const n=Math.min(buffer.length-used,part.length-j);
              buffer.set(part.subarray(j,j+n),used);used+=n;j+=n;
              if(used===buffer.length){await write(buffer);buffer=null;used=0;}
            }
          }
          queued.length=0;
        }
        for(let p=0;p<member.packed;p+=IO){
          active();
          const bytes=await read(start+p,Math.min(IO,member.packed-p));
          active();
          if(!inflate){accept(bytes);await write(bytes);continue;}
          for(let i=0;i<bytes.length;i+=DEFLATE_INPUT){
            const input=bytes.subarray(i,i+DEFLATE_INPUT);
            inflate.push(input,p+i+input.length===member.packed);
            await drain();
          }
        }
        if(!member.packed&&inflate)inflate.push(new Uint8Array(),true);
        if(written!==member.size||done!==member.size||((crc^0xffffffff)>>>0)!==member.crc)bad();
        active();
        await out.close();
      }catch(e){await out.abort().catch(()=>{});throw e;}
    }
    async function extract(member,handle,report,guard){
      await extractTo(member,handle,report,guard);
      return handle.getFile();
    }
    return {members,extract,extractTo};
  }
  return {open};
})();
