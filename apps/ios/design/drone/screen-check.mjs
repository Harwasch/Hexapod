import assert from "node:assert/strict";
import { preview,sizes,states } from "./screen-preview.mjs";

function inspect(web){
  const problems=[];
  const box=e=>e.getBoundingClientRect();
  const intersect=(a,b)=>a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom;
  const outside=(a,b)=>a.left<b.left-1||a.top<b.top-1||a.bottom>b.bottom+1||a.right>b.right+1;
  const screen={left:0,top:0,right:innerWidth,bottom:innerHeight};
  const buttons=[...document.querySelectorAll("button")];
  const stop=document.querySelector('[data-action="stop"]');
  for(const b of buttons){
    const r=box(b);
    if(web&&!["follow","room","camera","no","yes","mute"].includes(b.dataset.action))problems.push("pilot action "+b.dataset.action);
    if(outside(r,screen)||r.width<44||r.height<44)problems.push(b.dataset.action+" target "+r.width+"x"+r.height);
    if(stop&&b.closest("article")&&box(stop).top-r.bottom<24)problems.push("Stop clearance");
    if(stop&&b!==stop&&!b.matches(".pick")&&r.height*r.width>=box(stop).height*box(stop).width)problems.push("Stop too small");
    for(const other of buttons)if(b!==other&&intersect(r,box(other)))problems.push(b.dataset.action+" meets "+other.dataset.action);
  }
  const text=[];
  const it=document.createTreeWalker(document.querySelector("main"),NodeFilter.SHOW_TEXT);
  while(it.nextNode()){
    const n=it.currentNode;
    if(!n.data.trim())continue;
    const range=document.createRange();
    range.selectNodeContents(n);
    for(const r of range.getClientRects()){
      if(outside(r,screen)||outside(r,box(n.parentElement.closest("button,article,.activity,.instruments,.live,.place,.notice"))))problems.push("cut "+n.data);
      for(const [other,rect] of text)if(intersect(rect,r))problems.push(other+" overlaps "+n.data);
      for(const b of buttons)if(!b.contains(n)&&intersect(r,box(b)))problems.push(n.data+" under "+b.dataset.action);
      text.push([n.data,r]);
    }
  }
  if(document.querySelector(".missing")&&(document.querySelector(".route *, .heightValue,.estimate,.pick")||/\d+ (?:m|min|sec)\b/.test(document.body.innerText)))problems.push("lost position");
  if(!document.fonts.check("600 16px Instrument"))problems.push("font");
  return {stop:stop&&box(stop).toJSON(),problems};
}
await preview(async(page,open)=>{
  let count=0,problems=[];
  for(const dir of ["a","b"])for(const web of [false,true])
    for(const size of web?[[390,844],[1280,800],[320,568]]:sizes)for(const big of [false,true]){
      let anchor;
      for(const id of web?["question","lost"]:states.concat(["clear","wait","stop","land","closer"])){
        await open(dir,size,id,big,web);
        const result=await page.evaluate(inspect,web);
        if(!web){
          assert.ok(result.stop);
          anchor??=result.stop;
          assert.deepEqual(result.stop,anchor);
        }
        if(result.problems.length)problems.push([dir,web?"web":"phone",size[0],big,id,...result.problems].join(" "));
        count++;
      }
    }
  console.log(count,"layouts checked",problems.length,"with issues");
  if(problems.length)console.log(problems.slice(0,15));
  assert.equal(problems.length,0,problems.join("\n"));
});
