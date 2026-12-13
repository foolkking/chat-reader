// End-to-end synthetic boundaries; actual product modules and original assertions.
const test=require("node:test"),assert=require("node:assert/strict"),fflate=require("../reader/vendor/fflate-0.8.3.js");
const {capture,unpack,sha,iid}=require("./support/reader-wire.cjs");
test("extended append must pass the actual host, archive and uploader with all 251 messages and a staged receipt",async()=>{
  const run=await capture({image:false,text:"First question",excerptCount:251,hostExtended:true});
  const zip=fflate.unzipSync(run.bytes);
  const rows=Buffer.from(zip["reader/source.jsonl"]).toString().trim().split("\n").map(line=>JSON.parse(line));
  assert.deepEqual(rows.map(row=>row.id),["u","a",...Array.from({length:249},(_,i)=>"m"+(i+2))]);
  assert.equal(run.binding.excerpt,true);assert.equal(run.binding.sha256,sha(run.bytes));
  assert.equal(run.jobs[0].phase,"append-ready");assert.equal(run.jobs[0].iid,iid);
  assert.ok(!run.requests.some(r=>r.route.endsWith("/commit")));
});
test("a source claiming extended selection cannot exceed a legacy host ticket",async()=>{
  await assert.rejects(capture({image:false,text:"First question",excerptCount:251}),/250|connection closed|cancelled/i);
});
test("image-only missing media survives actual capture -> host -> package -> upload as explicitly partial",async()=>{
  const run=await capture(),{manifest,bodies}=unpack(run);
  assert.equal(bodies[0],run.expectedFallback);assert.equal(bodies[1],"Synthetic answer 🪐 must survive.");
  assert.equal(run.finish.partial,true);assert.equal(manifest.partial,true);assert.equal(run.jobs[0].partial,true);
  assert.equal(run.finish.losses.files,1);assert.equal(run.finish.losses.interactions,1);
});
test("whitespace beside unsupported image cannot silently remove the source message from the completed ZIP",async()=>{
  const run=await capture({text:" \n\t"}),{manifest,bodies}=unpack(run);
  assert.equal(bodies[0],run.expectedFallback);assert.equal(manifest.partial,true);
  assert.equal(run.finish.losses.files,1);assert.equal(run.finish.losses.interactions,1);
});
test("normal text control keeps complete status through the same real host and wire path",async()=>{
  const run=await capture({image:false,text:"Keep exact text 潮汐 🪐."}),{manifest,bodies}=unpack(run);
  assert.equal(bodies[0],"Keep exact text 潮汐 🪐.");assert.equal(manifest.partial,false);
  assert.equal(run.finish.partial,false);assert.deepEqual(run.finish.losses,{files:0,interactions:0,links:0});
});
test("explicit DOM mapping-node aliases keep canonical message IDs through the complete wire path",async()=>{
  const run=await capture({image:false,text:"Node identity is not message identity.",nodeIDs:true}),{bodies}=unpack(run);
  assert.equal(bodies[0],"Node identity is not message identity.");assert.equal(run.finish.partial,false);
});

test("generated workspace files survive full, excerpt and batch upload; missing files count once per message",async()=>{
  const file="/workspace/session/sub/dir/example%20(1).zip",link="[ZIP](sandbox:"+file+")",literal="`"+link+"`";
  const answerText=[link,link,literal,"[Other](sandbox:/mnt/data/plain.md)","[bad](sandbox:/workspace/%2e%2e/no.txt)"].join("\n");
  for(const options of [{},{excerptCount:2,hostExtended:true},{batch:true},{textOnly:true},{denied:true}]){
    const calls=[];
    const run=await capture({image:false,text:"Question",answerText,...options,media:async input=>{
      if(input.includes("/interpreter/download?")){
        const u=new URL(input,"https://chatgpt.com"),ref=u.searchParams.get("sandbox_path");
        calls.push([u.searchParams.get("message_id"),ref]);
        if(options.denied&&ref.startsWith("/workspace/"))return new Response(null,{status:404});
        return Response.json({download_url:"https://files.oaiusercontent.com/"+(ref.endsWith(".zip")?"zip":"md")});
      }
      if(input.startsWith("https://files.oaiusercontent.com/"))return new Response("content-"+input.split("/").pop());
    }});
    assert.deepEqual(calls,options.textOnly?[]:[["a",decodeURIComponent(file)],["a","/mnt/data/plain.md"]]);
    const zip=fflate.unzipSync(run.bytes),manifest=JSON.parse(Buffer.from(zip["manifest.json"]));
    const row=Buffer.from(zip["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse)[1];
    const body=Buffer.from(zip["conversation.md"]).subarray(row.offset,row.offset+row.bytes).toString();
    assert.equal(sha(Buffer.from(body)),row.sha256);assert.ok(body.includes(literal));
    assert.equal(run.finish.losses.files,options.denied?1:0);
    assert.equal(run.finish.partial,!!options.denied);
    assert.equal(manifest.assets.length,options.textOnly?0:options.denied?1:2);
    assert.equal(row.assets.length,manifest.assets.length);
    if(options.textOnly||options.denied)assert.equal(body.split(options.textOnly?"[ZIP] [text only]":"[ZIP] [unavailable]").length,3);
    else{
      assert.equal(Buffer.from(zip[row.assets[0]]).toString(),"content-zip");
      assert.equal(body.split("[ZIP]("+row.assets[0]+")").length,3);
    }
  }
});

test("same workspace path in two messages uses each message's own file, not a global cache",async()=>{
  const link="![chart](sandbox:/workspace/session/chart.png)",ids=[];
  const run=await capture({image:false,text:link,answerText:link,media:async input=>{
    if(input.includes("/interpreter/download?")){
      const id=new URL(input,"https://chatgpt.com").searchParams.get("message_id");ids.push(id);
      return Response.json({download_url:"https://files.oaiusercontent.com/"+id});
    }
    if(input.startsWith("https://files.oaiusercontent.com/"))return new Response("png-"+input.split("/").pop());
  }});
  assert.deepEqual(ids,["u","a"]);assert.equal(run.finish.partial,false);
  const zip=fflate.unzipSync(run.bytes);
  const rows=Buffer.from(zip["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse);
  assert.deepEqual(rows.map(r=>Buffer.from(zip[r.assets[0]]).toString()),["png-u","png-a"]);
});
