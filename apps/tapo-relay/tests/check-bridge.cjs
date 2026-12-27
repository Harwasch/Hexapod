'use strict';
const vm=require('node:vm');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const dir=path.join(__dirname,'RealityViewPlayer');
const code=fs.readFileSync(path.join(dir,'rv-player.js'),'utf8');
const origin='https://f452540cb96c8191a1182b8c8f4ae68f--3000--preview.chatgpt.site';
const loop='http://127.0.0.1:1984';
function init(search, ownOrigin=loop, framed=true) {
    const parent={}, self=framed ? {} : parent;
    let receiver;
    const context={location:{search,origin:ownOrigin},parent,self,URLSearchParams,
        document:{createElement(tag){assert.equal(tag,'canvas');return {getContext(){return {};}};},
           querySelector(query){assert.equal(query,'video-stream video');return null;}},
        window:{addEventListener(evt,cb){assert.equal(evt,'message');receiver=cb;}}};
    vm.runInNewContext(code,context,{timeout:500});
    return {receiver,parent};
}
(async()=>{
    for(const search of ['','?src=view-04','?src=view-01&src=view-02','?src=view-03&src=view-03','?src=not-a-view']) {
        assert.equal(init(search).receiver,undefined);
    }
    assert.equal(init('?src=view-01',loop,false).receiver,undefined);
    assert.equal(init('?src=view-01','http://localhost:1984').receiver,undefined);
    for(const id of ['view-01','view-02','view-03']) {
        const {parent,receiver}=init('?src='+id);
        const results=[];
        const port={postMessage(value){assert.ok(value==='waiting'||value==='ready');results.push(value);},close(){results.push('closed');}};
        const base={origin,source:parent,ports:[port],data:{id,probe:true,op:'rv.frame.1'}};
        for(const patch of [{origin:'null'},{origin:origin+'.example.invalid'},{source:{}},{ports:[]},{ports:[port,port]},
                            {data:{...base.data,id:'view-04'}},{data:{...base.data,op:'other'}}]) {
            await receiver({...base,...patch});
            assert.equal(results.length,0);
        }
        await receiver(base);
        await receiver({...base,data:{...base.data,probe:false}});
        assert.deepEqual(results,['ready','closed','waiting','closed']);
    }
    console.log('Local simulation passed for all three aliases, exact origin, parent, port, operation, probe and no-input waiting. No network, frame or media APIs.');
})().catch(()=>{console.error('Guard simulation failed');process.exitCode=1;});
