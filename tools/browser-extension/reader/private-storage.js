// Both chrome.storage.local and .session cross the split-mode boundary.
// IndexedDB, OPFS and BroadcastChannel follow the private browser context.
// Never fall back to the regular profile when temporary storage is unavailable.
function ReaderPrivateStorage(){
  const listeners=new Set(),channel=new BroadcastChannel("reader-private-local-v1");
  function emit(changes){
    for(const listener of listeners)listener(changes,"local");
  }
  channel.onmessage=event=>emit(event.data);
  let pending;
  function open(){
    if(!pending)pending=new Promise((resolve,reject)=>{
      const request=indexedDB.open("reader-private",1);
      request.onupgradeneeded=()=>{
        request.result.createObjectStore("local");
        request.result.createObjectStore("session");
      };
      request.onerror=()=>reject(request.error);
      request.onsuccess=()=>{
        const db=request.result;
        db.onclose=()=>{pending=null;};
        db.onversionchange=()=>{db.close();pending=null;};
        resolve(db);
      };
    }).catch(error=>{pending=null;throw error;});
    return pending;
  }
  function area(name){
    // Read previous values and commit the entire patch in one transaction.
    // Only local changes have subscribers. Session grants never leave their store.
    async function run(operation,keys,patch){
      const db=await open(),write=operation!=="get";
      const tx=db.transaction(name,write?"readwrite":"readonly"),store=tx.objectStore(name);
      const result=Object.create(null),changes=Object.create(null);
      return new Promise((resolve,reject)=>{
        tx.onabort=()=>reject(tx.error||Error("Private storage unavailable"));
        tx.oncomplete=()=>{
          resolve(write?undefined:result);
          if(Object.keys(changes).length){
            channel.postMessage(changes);
            emit(changes);
          }
        };
        function visit(list){
          for(const key of list){
            if(!write||name==="local"){
              const before=store.get(key);
              before.onsuccess=()=>{
                const oldValue=before.result;
                if(!write){if(oldValue!==undefined)result[key]=oldValue;}
                else{
                  // Other views only need the display identity. Refresh
                  // credentials are read under the device lock by the client.
                  const notifyValue=value=>{
                    if(key!=="device"||!value)return value;
                    const {id,user,origin,name,email}=value;
                    return {id,user,origin,name,email};
                  };
                  if(patch)changes[key]={oldValue:notifyValue(oldValue),newValue:notifyValue(patch[key])};
                  else if(oldValue!==undefined)changes[key]={oldValue:notifyValue(oldValue)};
                }
              };
            }
            if(write){
              if(patch)store.put(patch[key],key);
              else store.delete(key);
            }
          }
        }
        if(keys!=null)visit([].concat(keys));
        else if(write&&name==="session")store.clear();
        else{
          const all=store.getAllKeys();
          all.onsuccess=()=>visit(all.result);
        }
      });
    }
    return {
      get:keys=>run("get",keys),
      set:patch=>run("set",Object.keys(patch),structuredClone(patch)),
      remove:keys=>run("remove",keys),
      clear:()=>run("clear",null)
    };
  }
  return {local:area("local"),session:area("session"),
    onChanged:{addListener:fn=>listeners.add(fn),removeListener:fn=>listeners.delete(fn)}};
}
