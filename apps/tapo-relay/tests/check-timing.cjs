'use strict';
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm'), assert=require('node:assert/strict');
const script=fs.readFileSync(path.join(__dirname,'RealityViewPlayer','rv-player.js'),'utf8');
// No real browser, sockets, images, camera data or media APIs. Only timestamps and inert sentinels.
function runMock(options={}) {
  const clock={now:1000,pts:1234000,end:2.35,cb:null,draws:0,closes:0,fail:false,transfers:0};
  const parent={},token=Object.freeze({sentinel:true});
  const context2d={drawImage(){clock.draws++;}};
  const v={currentTime:2,paused:false,seeking:false,readyState:4,videoWidth:1280,videoHeight:720,
    buffered:{length:1,start:()=>1.3,end:()=>clock.end},parentElement:{mode:'mse',mseCodecs:'video/mp4'},
    currentSrc:'blob:mock',requestVideoFrameCallback(cb){clock.cb=cb;}};
  let listener;
  class MockFrame {constructor(){this.timestamp=clock.pts;}close(){clock.closes++;}}
  class MockSurface {getContext(){return context2d;}transferToImageBitmap(){clock.transfers++;if(clock.fail) throw new Error('fallback');return token;}}
  const mock={self:{},parent,URLSearchParams,location:{origin:'http://127.0.0.1:1984',search:'?src=view-02'},
      document:{createElement(){return {getContext:()=>context2d};},querySelector(){return v;}},
      navigator:{userAgent:'Chromium/123'},window:{addEventListener(type,fn){listener=fn;}},
      VideoFrame:options.legacy?undefined:MockFrame,OffscreenCanvas:options.legacy?undefined:MockSurface,
      createImageBitmap:async()=>token,performance:{now:()=>clock.now,timeOrigin:100000}};
  vm.runInNewContext(script,mock,{timeout:500});
  async function ask(extra={}) {
    let sent=0,closed=0,reply;
    const channel={postMessage(x,transfers){
        if(typeof x!=='string') {assert.equal(transfers[0],token);assert.equal(x.image||x,token);}
        sent++;reply=x;
    },close(){closed++;}};
    await listener({source:parent,origin:'https://f452540cb96c8191a1182b8c8f4ae68f--3000--preview.chatgpt.site',
      data:{op:'rv.frame.1',id:'view-02',timing:true,...extra},ports:[channel]});
    assert.equal(sent,1);assert.equal(closed,1);return reply;
  }
  return {clock,v,ask,token};
}
(async()=>{
  let {clock:c,v,ask,token}=runMock();
  const a=await ask();assert.equal(a.clock,'arrival');assert.equal(a.media,1.234);assert.equal(a.time,undefined);assert.ok(Math.abs(a.bufferMs-350)<.001);
  v.currentTime+=.03;c.now+=25;
  assert.equal(await ask({afterMedia:1.234}),'unchanged');assert.equal(c.draws,1);assert.equal(c.transfers,1);assert.equal(c.closes,2);
  c.pts=1277000;c.cb(c.now,{mediaTime:1.277,presentationTime:1010});
  const display=await ask();assert.equal(display.clock,'display');assert.equal(display.time,101010);
  c.now+=260;assert.equal((await ask()).clock,'arrival');
  c.end=3;v.currentTime=2;await ask({liveEdge:true});c.now+=220;c.end=3.2;
  assert.equal(await ask({liveEdge:true}),'waiting');assert.ok(Math.abs(v.currentTime-2.92)<1e-6);
  c.now+=200;c.end=4;let next=await ask({liveEdge:true});assert.equal(next.catchups,1);
  c.now+=200;c.end=4.2;await ask({liveEdge:true});assert.ok(Math.abs(v.currentTime-2.92)<1e-6);
  c.fail=true;assert.equal(await ask(),'waiting');assert.equal((await ask()).image,token);
  v.paused=true;assert.equal(await ask(),'waiting');
  const old=runMock({legacy:true});assert.equal((await old.ask()).clock,'arrival');assert.equal(await old.ask({timing:false}),old.token);
  const gap=runMock();gap.v.buffered.start=()=>4;gap.clock.end=5;assert.equal((await gap.ask({liveEdge:true})).bufferMs,null);
  gap.clock.now+=300;gap.clock.end+=.2;await gap.ask({liveEdge:true});assert.equal(gap.v.currentTime,2);
  console.log('No-media simulations passed: duplicate rejection, presentation and arrival timing, contiguous buffer, catch-up and cooldown, pause, fallback and legacy requests.');
})().catch(()=>{console.error('Timing simulation failed');process.exitCode=1;});

