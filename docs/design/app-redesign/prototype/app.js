import * as T from "https://cdn.jsdelivr.net/npm/three@0.180.0/build/three.module.js"
import {MeshoptDecoder} from "https://cdn.jsdelivr.net/npm/three@0.180.0/examples/jsm/libs/meshopt_decoder.module.js"

const $=s=>document.querySelector(s)
const canvas=$('#world')
const renderer=new T.WebGLRenderer({canvas,alpha:true,antialias:true})
renderer.autoClear=false
renderer.setClearColor(0,0)
const camera=new T.PerspectiveCamera(34,1,.025,80)
camera.up.set(0,0,1)
const clamp=T.MathUtils.clamp
const focus=new T.Vector3(2.5,2.3,1)
const natural={yaw:.66,pitch:.44,zoom:1}
let orbit={...natural}
let width,height,frame
const motion=matchMedia('(prefers-reduced-motion: reduce)')
function invalidate(){if(!frame)frame=requestAnimationFrame(draw)}
function resize(){
width=innerWidth;height=innerHeight
renderer.setPixelRatio(Math.min(devicePixelRatio,2))
renderer.setSize(width,height)
invalidate()
}
addEventListener('resize',resize)
resize()

// The GLBs share one layout: quantized position and UV, triangle indices, baked WebP.
async function loadModel(key){
const response=await fetch('./models/'+key+'.glb')
if(!response.ok)throw Error(key)
const data=await response.arrayBuffer()
const length=new DataView(data).getUint32(12,true)
const gltf=JSON.parse(new TextDecoder().decode(new Uint8Array(data,20,length)))
function bytes({byteOffset,byteLength}){return new Uint8Array(data,28+length+byteOffset,byteLength)}
const [pos,idx,pic]=gltf.bufferViews
const image=createImageBitmap(new Blob([bytes(pic)],{type:'image/webp'}))
await MeshoptDecoder.ready
function decode(view){
const ext=view.extensions.EXT_meshopt_compression
const out=new Uint8Array(view.byteLength)
MeshoptDecoder.decodeGltfBuffer(out,ext.count,ext.byteStride,bytes(ext),ext.mode)
return out.buffer
}
const raw=new Uint16Array(decode(pos))
const points=new Float32Array(raw.length/2)
const {translation,scale}=gltf.nodes[0]
for(let i=0;i<points.length;i++){
 const axis=i%3
 points[i]=translation[axis]+scale[axis]*raw[i*2-axis]/65535
}
const geo=new T.BufferGeometry()
geo.setAttribute('position',new T.BufferAttribute(points,3))
geo.setAttribute('uv',new T.InterleavedBufferAttribute(new T.InterleavedBuffer(raw,6),2,4,true))
const index=new Uint32Array(decode(idx))
geo.setIndex(new T.BufferAttribute(index,1))
const {parts}=gltf.meshes[0].extras
const wall=new Uint8Array(raw.length/6)
for(const p of parts)if(['shell','pane','art','door'].includes(p.name)){
for(let i=p.start;i<p.start+p.count;i++)wall[index[i]]=1
}
geo.setAttribute('wall',new T.BufferAttribute(wall,1))
const texture=new T.Texture(await image)
texture.flipY=false
texture.anisotropy=4
texture.needsUpdate=true
const material=new T.ShaderMaterial({
side:T.DoubleSide, uniforms:{sweep:{value:0},mini:{value:0},picture:{value:texture},cut:{value:new T.Vector2(4,4)}},
vertexShader:`attribute float wall;
varying vec3 point; varying vec2 st; varying float surface;
void main(){
point=position;st=uv;surface=wall;
gl_Position=projectionMatrix*modelViewMatrix*vec4(point,1.);
}`,
fragmentShader:`uniform sampler2D picture;uniform float sweep,mini;
uniform vec2 cut;
varying vec3 point; varying vec2 st; varying float surface;
void main(){
float h=4.;
if(surface>.5){
 float trim=step(1.45,point.z)*.16;
 if(point.x<.26+trim)h=cut.x;
 if(point.y>4.46-trim)h=min(h,cut.y);
 if(point.z>h)discard;
}
vec3 color=texture2D(picture,st).rgb;
color=(color-.36)*1.065+.376;
if(h<2.7 && point.z>.012)color=mix(vec3(.18),vec3(.76),smoothstep(h-.028,h-.01,point.z));
if(sweep>0.){
 vec2 v=point.xy-vec2(4.45,.38);
 float angle=atan(v.y,v.x);if(angle<0.)angle+=6.283;
 float d=sweep-angle+.001*sin(point.z*86.)+.001*sin(point.y*61.);
 float seen=smoothstep(-.014,.014,d);
 if(mini>.5&&d<0.)discard;
 float l=dot(color,vec3(.2126,.7152,.0722));
 color=mix(vec3(.08+.68*l),color,seen);
 color+=.24*(1.-smoothstep(.001,.006,abs(d)));
}
gl_FragColor=vec4(color,1.);
}`})
const mesh=new T.Mesh(geo,material)
mesh.userData={parts,key}
return mesh
}

// Feather the footprint in world space so the contact shadow turns with the floor.
const shadow=new T.Mesh(new T.PlaneGeometry(10,10),new T.ShaderMaterial({
transparent:true,depthWrite:false,
vertexShader:`varying vec2 p;void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
fragmentShader:`varying vec2 p;void main(){
float d=length(max(vec2(0.),abs(p)-vec2(2.35,2.15)));
gl_FragColor=vec4(0.,0.,0.,.68*exp(-d*d*3.)+.24*exp(-d*d*16.));}`
}))
shadow.position.set(2.5,2.3,-.145)
function pose(view,box){
const {pitch,yaw,zoom}=view
const r=12
camera.position.set(Math.sin(yaw)*Math.cos(pitch),-Math.cos(yaw)*Math.cos(pitch),Math.sin(pitch)).multiplyScalar(r).add(focus)
camera.lookAt(focus)
camera.zoom=zoom
camera.fov=34
camera.setViewOffset(box.w,box.h,box.w/2-box.x,box.h/2-box.y,width,height)
}
const phone=matchMedia('(max-width:699px), (max-height:500px) and (max-width:950px)')
let camerasShown=true
function stage(){
 if(document.body.classList.contains("building")&&height>500){const s=Math.min(width*.935,(height-197)*1.18);return {w:s,h:s,x:width*.512,y:height*.43}}
 const landscape=phone.matches&&width>height
 const w=landscape?width*.52:phone.matches?width:width-clamp(width*.20,216,290)
 const top=phone.matches?(past()?107:68):past()?100:74
 const base=landscape?44:phone.matches?166+(expanded?105:0)+(camerasShown?96:0):125+(expanded?104:0)
 const space=height-top-base
 const s=Math.min(w*.935,space*1.23)
 return {w:s,h:s,x:w*.512,y:top+space*.45}
}
function renderRoom(model,view,box){
 pose(view,box)
 renderer.render(shadow,camera)
 const cut=model.material.uniforms.cut.value
 const x=camera.position.x<0?.08:4,y=camera.position.y>4.6?.08:4
 const step=motion.matches?4:Math.min(1,delta*.016)
 cut.x+=clamp(x-cut.x,-step,step)
 cut.y+=clamp(y-cut.y,-step,step)
 if(Math.abs(cut.x-x)+Math.abs(cut.y-y)>.001)invalidate()
 renderer.render(model,camera)
}
let room
let lastFrame=0,delta=0
function draw(time){
 if(frame)cancelAnimationFrame(frame)
delta=clamp(time-lastFrame,10,48);lastFrame=time
 frame=0
 renderer.clear()
 if(transition){drawTransition(time);return}
 if(gallery){drawGallery();return}
 if(!room)return
 if(capturing)drawScan(time);else drawPlace(time)
 document.body.dataset.ready='true'
}

const fingers=new Map()
function distance(){const [a,b]=fingers.values();return Math.hypot(a.x-b.x,a.y-b.y)}
canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);fingers.set(e.pointerId,e)}
canvas.onpointerup=canvas.onpointercancel=e=>fingers.delete(e.pointerId)
canvas.onpointermove=e=>{
if(activeCam>=0)return
if(capturing){panScan(e);return}
const last=fingers.get(e.pointerId)
if(!last)return
const d=fingers.size===2?distance():0
fingers.set(e.pointerId,e)
if(d)moved()
if(d)orbit.zoom=clamp(orbit.zoom*distance()/d,.6,2.7)
else{
moved()
orbit.yaw-=(e.x-last.x)*.008
orbit.pitch=clamp(orbit.pitch+(e.y-last.y)*.006,.12,1.48)
}
invalidate()
}
canvas.onwheel=e=>{if(activeCam>=0)return;moved();orbit.zoom=clamp(orbit.zoom*Math.exp(-e.deltaY*.001),.6,2.7);invalidate()}
canvas.onkeydown=e=>{
if(!e.key.startsWith("Arrow"))return;moved()
if(e.key==='ArrowRight')orbit.yaw+=.16
if(e.key==='ArrowLeft')orbit.yaw-=.16
if(e.key==='ArrowDown')orbit.pitch=Math.max(.12,orbit.pitch-.1)
if(e.key==='ArrowUp')orbit.pitch=Math.min(1.48,orbit.pitch+.1)
invalidate()
}

const main=$('main'),dialog=$('dialog')
// The source is an open dollhouse. Finish the missing faces for interior views.
const lining=new T.Mesh(new T.BoxGeometry(5.16,4.62,2.68),new T.ShaderMaterial({
side:T.BackSide,vertexShader:`varying vec3 p;void main(){p=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
fragmentShader:`varying vec3 p;void main(){
vec3 d=vec3(2.58,2.31,1.34)-abs(p);
float edge=max(max(min(d.x,d.y),min(d.x,d.z)),min(d.y,d.z));
vec3 tint=p.z>1.33?vec3(.77,.74,.7):vec3(.68,.65,.61);
gl_FragColor=vec4(tint*(.78+.21*smoothstep(0.,.55,edge)-.045*p.x),1.);}`}))
lining.position.set(2.5,2.3,1.31)
function renderInterior(){
 renderer.render(room,camera)
 if(current.id==='living'||current.id==='factory')renderer.render(lining,camera)
}
const paths={
 cameras:'M3 6h12v12H3zM15 10l6-3v10l-6-3',
 back:'M20 12H4m7-7-7 7 7 7',
 close:'M6 6l12 12M6 18 18 6',
 scan:'M3 8V5a2 2 0 0 1 2-2h3m8 0h3a2 2 0 0 1 2 2v3m0 8v3a2 2 0 0 1-2 2h-3M8 21H5a2 2 0 0 1-2-2v-3M7 9l5-2.7L17 9v6l-5 2.7L7 15zm0 0 5 3 5-3m-5 3v5.7',
 box:'M3 7l9-5 9 5v10l-9 5-9-5zm0 0 9 5 9-5m-9 5v10',
 more:'M5 12h.1m6.9 0h.1m6.9 0h.1',
 plus:'M5 12h14M12 5v14',
 centre:'M2 12h5m10 0h5M12 2v5m0 10v5M4 12a8 8 0 1 0 16 0 8 8 0 1 0-16 0',
 bell:'M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zm6 3q2 3 4 0',
}
function icon(name){
return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${name==='more'?3.5:1.7}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`
}
function button(action,label,symbol='',style=''){
return `<button type="button" class="${style}" data-act="${action}" ${label?'':'aria-label="'+action+'"'}>${symbol?icon(symbol):''}${label}</button>`
}
const scanButton=()=>button('scan','Scan','scan','primary scan')
const dot='<i class="dot"></i>'
const closeButton=()=>button('Close','','close','round')
const backButton=()=>button('Back','','back','glass round')
function sheet(title,content){
 dialog.innerHTML=`<header><h2>${title}</h2>${closeButton()}</header>${content}`
 if(!dialog.open)dialog.showModal()
}
dialog.onclick=e=>{if(e.target===dialog&&e.clientX>=0){
const r=dialog.getBoundingClientRect()
if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()
}}
const escapeText=value=>{const node=document.createElement('span');node.textContent=value;return node.innerHTML}
let current={name:'Living room',id:'living',model:'living-now'}
const feeds=[
{name:'Shelf',eye:[4.74,4.06,2.1],target:[1,2.15,.54]},
{name:'Door',eye:[4.78,.44,1.36],target:[1.78,3.54,.68]}
]
const cache=new Map()
const models=new Map()
function getModel(key){
 if(!cache.has(key))cache.set(key,loadModel(key).then(m=>{models.set(key,m);invalidate();return m}))
 return cache.get(key)
}
let activeCam=-1,scrub=1,expanded=false,changed=false,flight=0,flightCam=0
const past=()=>scrub<.995
function datedKey(){
 if(!past()||!['living','factory'].includes(current.id))return current.model
 return current.id+'-'+(scrub<.33?'mar':scrub<.67?'jul':'dec')
}
let wanted
function refreshModel(){
 const key=datedKey()
 wanted=key
 getModel(key).then(model=>{if(wanted===key){room=model;invalidate()}})
}
function cameraTiles(){
return `<svg class="leaders" aria-hidden="true">${feeds.map(()=>'<path/><circle r="5"/>').join('')}</svg>
<section class="feeds" aria-label="Cameras">${feeds.map((c,i)=>`<button class="feed" data-act="view-${i}"><canvas width="400" height="240"></canvas><span>${dot}${c.name}</span></button>`).join('')}${button('add-camera','Camera','plus','add')}</section>`
}
function interior(cam){
 const {eye,target}=cam
 camera.clearViewOffset()
 camera.aspect=5/3;camera.zoom=1;camera.fov=61
 camera.position.fromArray(eye);camera.lookAt(...target);camera.updateProjectionMatrix()
}
function paintTiles(){
const tiles=[...document.querySelectorAll('.feed canvas')]
const large=$(".enlarged canvas")
if(large){if(large.dataset.key===room.userData.key)return;tiles.splice(0,tiles.length,large)}else if(!tiles.length||tiles[0].dataset.key===room.userData.key)return
const cut=room.material.uniforms.cut.value,save=cut.clone()
cut.set(4,4)
const scale=renderer.getPixelRatio(),w=Math.min(tiles[0].width,canvas.width,canvas.height/.6),h=w*.6
renderer.setViewport(0,0,w/scale,h/scale)
tiles.forEach((target,i)=>{
 interior(feeds[large?activeCam:i])
 renderer.clear()
 renderInterior()
 const ctx=target.getContext('2d')
 ctx.fillStyle='#282929';ctx.fillRect(0,0,target.width,target.height)
 ctx.drawImage(canvas,0,canvas.height-h,w,h,0,0,target.width,target.height)
 target.dataset.key=room.userData.key
})
renderer.setViewport(0,0,width,height)
renderer.clear()
cut.copy(save)
}
function leaders(){
const svg=$('.leaders')
if(!svg||flight||!$('.feeds').offsetWidth)return
const row=getComputedStyle($('.feeds')).flexDirection==='row'
const rail=$('.feeds').getBoundingClientRect()
document.querySelectorAll('.feed').forEach((el,i)=>{
const p=new T.Vector3(...feeds[i].eye).project(camera)
const x=(1+p.x)*width/2,y=(1-p.y)*height/2,r=el.getBoundingClientRect()
const tx=row?r.x+r.width/2:r.left,ty=row?(height<width&&i===1?r.bottom:r.top):r.y+r.height/2
const path=svg.children[i*2],point=path.nextElementSibling
const hide=row?(tx<rail.left||tx>rail.right||(height>width&&y>ty-10)):x>tx-10
path.style.display=point.style.display=hide?'none':''
path.setAttribute('d',`M${x} ${y}L${tx} ${ty}`)
point.setAttribute('cx',x);point.setAttribute('cy',y)
})
}
function drawPlace(){
 paintTiles()
 const dest=activeCam>=0?1:0
 flight+=clamp(dest-flight,-delta/360,delta/360)
 if(motion.matches||Math.abs(dest-flight)<.001)flight=dest
 if(flight!==dest)invalidate()
 if(!flight){renderRoom(room,orbit,stage());leaders();return}
 const t=flight*flight*(3-2*flight)
 pose(orbit,stage())
 const c=feeds[flightCam]
 const aim=focus.clone().lerp(new T.Vector3(...c.target),t)
 camera.position.lerp(new T.Vector3(...c.eye),t);camera.lookAt(aim)
 camera.clearViewOffset()
 camera.aspect=width/height
 camera.fov=T.MathUtils.lerp(34,61,t)
 camera.zoom=T.MathUtils.lerp(orbit.zoom*stage().h/height,1,t)
 camera.updateProjectionMatrix()
 room.material.uniforms.cut.value.set(4,4)
 renderInterior()
}
function moved(){
 if(!changed){changed=true;$('.centre')?.removeAttribute('hidden')}
}
function openCamera(i){
 if(i>=0)flightCam=i
 activeCam=i
 document.body.classList.toggle('viewing',i>=0)
 $('.enlarged')?.remove()
 if(i>=0){
 main.insertAdjacentHTML('beforeend',`<button class="feed enlarged" data-act="exit-camera"><canvas width="1200" height="720"></canvas><span>${dot}${feeds[i].name}</span>${icon('close')}</button>`)
 $('.enlarged').classList.remove('feed')
 }
 invalidate()
}
const events=[[.12,'Door opened'],[.29,'Scan'],[.44,'Motion'],[.44,'Door opened'],[.62,'Scan'],[.79,'Motion'],[.91,'Door opened']]
function phoneActions(){
 return button('cameras','Cameras','cameras','mobile')+button('scan','Scan','scan','primary shutter mobile')
}
function timeline(){
return `<section class="dock glass">
<div class="history">
<div class="detail">${button('alerts','Tell me when…','bell')}<div class="names">${feeds.map(f=>`<span>${f.name}</span>`).join('')}</div></div>
<div class="track" role="slider" tabindex="0" aria-label="Time line" aria-valuemin="0" aria-valuemax="100">
<div class="rails">${feeds.map(()=>'<i></i>').join('')}</div>
${events.map(([x,label],i)=>`<b title="${label}" class="mark ${events[i-1]?.[0]===x?'stack':''}" style="left:${100*x}%"></b>`).join('')}
<div class="handle"><span></span></div>
<div class="hours"><span>Mar · 09:00</span><span>Jul · 12:00</span><span>Dec · 18:00</span><span>Live</span></div>
</div></div>
<nav>${button('live',dot+'Live','','go-live')}${phoneActions()}${button('simulate','Simulate','box')}</nav></section>`
}
function updateTime(){
 const t=$('.track')
 if(!t)return
 document.body.classList.toggle('past',past())
 $('.dock').classList.toggle('open',expanded)
 const month=scrub<.33?'Mar':scrub<.67?'Jul':'Dec'
 const day=1+Math.floor((scrub*3%1)*28)
 const date=day+' '+month
 const stamp=String(Math.floor(scrub*84%1*24)).padStart(2,'0')+':00'
 $('.date').innerHTML=past()?date+` <span>${stamp}</span>`:''
 t.setAttribute('aria-valuenow',Math.round(scrub*100))
 t.setAttribute('aria-valuetext',past()?date+' '+stamp:'Live')
 const handle=$('.handle')
 handle.style.left=scrub*100+'%'
 const labels=events.filter(([x])=>Math.abs(scrub-x)<.035).map(([,label])=>label)
 handle.firstChild.textContent=labels.join(' · ')
 handle.classList.toggle('end',scrub>.5)
 refreshModel()
 invalidate()
}
function wireTime(){
 const track=$('.track')
 let start
 function seek(e){
 const r=track.getBoundingClientRect()
 scrub=clamp((e.x-r.x)/r.width,0,1)
 updateTime()
 }
 track.onpointerdown=e=>{
 start=e.x
 track.setPointerCapture(e.pointerId)
 if(expanded)seek(e)
 else{expanded=true;updateTime()}
 }
 track.onpointermove=e=>{if(track.hasPointerCapture(e.pointerId)&&Math.abs(start-e.x)>2)seek(e)}
 track.onkeydown=e=>{
 if(!['ArrowLeft','ArrowRight','Home','End','Enter',' '].includes(e.key))return
 e.preventDefault()
 expanded=true
 if(e.key.startsWith('Arrow'))scrub=clamp(scrub+(e.key==='ArrowLeft'?-.01:.01),0,1)
 if(e.key==='Home')scrub=0
 if(e.key==='End')scrub=1
 updateTime()
 }
 updateTime()
}
function place(){
 document.body.classList.toggle('no-feeds',!camerasShown)
 main.innerHTML=`<header class="place-head"><div>${backButton()}<h1>${escapeText(current.name)}</h1>${dot}</div><div>${scanButton()}${button('more','','more','glass round')}</div></header>
<div class="date"></div>
${button('centre','Centre','centre','glass centre')}
${cameraTiles()}${timeline()}`
 $('.centre').hidden=!changed
 $('.feeds').onscroll=invalidate
 wireTime()
 openCamera(activeCam)
}
function form(title,label,action,value=''){
 sheet(title,`<form data-form="${action}"><input required aria-label="${title}" maxlength="48" autofocus/>${button('submit',label,'','primary')}</form>`)
 $("dialog button[data-act=submit]").type="submit"
 $('dialog input').value=value
 $('dialog input').focus()
}
let alertText=''
dialog.onsubmit=e=>{
 e.preventDefault()
 if(e.target.dataset.form==='alert')alertText=$('dialog input').value
 dialog.close()
}
function act(a){
 if(a==='scan'||a==='again')startScan()
 if(a==='record')toggleRecord()
 if(a==='cancel-scan')cancelScan()
 if(a==='choose'&&!recording)choosePlace()
 if(a.startsWith('choose-')){current=places[+a.slice(7)]??newPlace();dialog.close();startScan()}
 if(a==='built')finishBuild()
 if(a.startsWith("pick-"))enterPlace(+a.slice(5))
 if(a==="Back")leavePlace()
 if(a.startsWith("options-")){current=places[+a.slice(8)];act("more")}
 if(a.startsWith('view-'))openCamera(+a.split('-')[1])
 if(a==='exit-camera')openCamera(-1)
 if(a==='Close')dialog.close()
 if(a==='cameras'){
 camerasShown=!camerasShown
 document.body.classList.toggle('no-feeds',!camerasShown)
 invalidate()
 }
 if(a==='live'){scrub=1;expanded=false;updateTime()}
 if(a==='centre'){changed=false;orbit={...natural};$('.centre').hidden=true;invalidate()}
 if(a==='alerts')form('Tell me when…','Save','alert',alertText)
 if(a==='add-camera'&&feeds.length<5){
 feeds.push({name:'Window',eye:[.3,2,1.8],target:[3.8,3.6,.85]})
 place()
 }
}
document.addEventListener('click',e=>{
 const el=e.target.closest('button')
 if(el)act(el.dataset.act)
})
document.addEventListener('pointerdown',e=>{
 if(expanded&&!e.target.closest('.dock,dialog')){expanded=false;updateTime()}
})
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&!dialog.open){
 if(activeCam>=0)openCamera(-1)
 else if(expanded){expanded=false;updateTime()}
 }
})

const brand=`<div class="brand"><svg viewBox="0 0 26 26" width="26" height="26" aria-hidden="true"><path d="M13 2 23 7.5v11L13 24 3 18.5v-11z" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/><path d="M13 13 23 7.5v11L13 24z" fill="currentColor"/></svg>Teloverse</div>`
const catalog=[current,...['factory','garden','warehouse','farm','store','construction','depot','lumberyard','substation','recovery','living'].map((id,i)=>({
 id,model:id+'-dec',name:['Factory','Garden','Warehouse','Farm','Store','Construction site','Depot','Lumberyard','Substation','Recovery centre','Studio'][i],
 status:['Building 60%','2 days ago','Live','3 days ago'][i%4]
}))]
let places=catalog.slice(0,3),gallery=false,scrollTop=0,transition
function card(p,i){
const status=p.status||'Live'
return `<article>
<button class="pick" data-act="pick-${i}">
<div class="preview"></div>
<div class="caption"><strong>${escapeText(p.name)}</strong>
<span>${status==='Live'?dot:''}${status}${status.startsWith('Building')?'<i class="progress"></i>':''}</span></div>
</button>${button('options-'+i,'','more','options round glass')}</article>`
}
function showPlaces(){
 gallery=true
 document.body.className='gallery'
 canvas.tabIndex=-1
 main.innerHTML=`<header class="gallery-head">${brand}<div>${scanButton()}${button('account','H','','round glass account')}</div></header>
 <section class="collection" aria-label="Places"><div class="grid ${places.length===1?'solo':''}">${places.map(card).join('')}</div></section>`
 const collection=$('.collection')
 collection.scrollTop=scrollTop
 collection.onscroll=invalidate
 let hold
 document.querySelectorAll('.pick').forEach((el,i)=>{
 const p=places[i]
 p.view={...natural,pitch:p.id==='living'?.44:.51}
 const menu=e=>{e.preventDefault();clearTimeout(hold);act('options-'+i)}
 el.oncontextmenu=menu
 el.onpointerdown=e=>{if(e.pointerType==='touch')hold=setTimeout(()=>menu(e),520)}
 el.onpointerup=el.onpointercancel=()=>clearTimeout(hold)
 el.onpointermove=e=>{
 if(e.pointerType==='touch')return
 const r=el.getBoundingClientRect()
 p.view.yaw=natural.yaw+((e.x-r.left)/r.width-.5)*.76
 invalidate()
 }
 el.onpointerleave=()=>{p.view.yaw=natural.yaw;invalidate()}
 })
 invalidate()
}
function bounds(el){
 const r=el.getBoundingClientRect()
 const hero=width>900&&el.closest("article").matches(":first-child")
 const lead=width>height&&phone.matches&&el.closest("article").matches(":first-child")
 const s=Math.min(r.width*(hero?.78:.94),r.height*(lead?1.22:hero?1.04:1.15))
 return {w:s,h:s,x:r.left+r.width*.51,y:r.top+r.height*.455}
}
function drawGallery(){
 let ready=true
 document.querySelectorAll('.preview').forEach((el,i)=>{
 const box=bounds(el)
 if(box.y-box.h/2>height||box.y+box.h/2<0)return
 const p=places[i],m=models.get(p.model)
 if(!m){getModel(p.model);ready=false;return}
 renderRoom(m,p.view,box)
 })
 if(ready)document.body.dataset.ready='true'
}
function tween(a,b,t){
 return Object.fromEntries(Object.keys(a).map(k=>[k,T.MathUtils.lerp(a[k],b[k],t)]))
}
function drawTransition(time){
 const {from,to,start,mesh}=transition
 const t=motion.matches?1:clamp((time-start)/360,0,1)
 const ease=t*t*(3-2*t)
 renderRoom(mesh,tween(from.view,to.view,ease),tween(from.box,to.box,ease))
 if(t===1)transition=null
 invalidate()
}
function cardPose(i){
 const el=document.querySelectorAll('.preview')[i]
 return {view:{...places[i].view},box:bounds(el)}
}
function setHash(name){history.replaceState(null,'','#'+name)}
async function enterPlace(i){
 if(dialog.open||!gallery)return
 const p=places[i]
 const mesh=await getModel(p.model)
 if(!gallery)return
 current=p
 scrollTop=$('.collection').scrollTop
 const from=cardPose(i)
 gallery=false;changed=false
 orbit={...natural}
 room=mesh;scrub=1;expanded=false;flight=0;activeCam=-1
 document.body.className=''
 canvas.tabIndex=0
 canvas.setAttribute('aria-label',p.name)
 setHash('place')
 place()
 transition={from,to:{box:stage(),view:orbit},start:performance.now(),mesh}
 invalidate()
}
function leavePlace(){
 clearInterval(buildTimer)
 const from={box:stage(),view:orbit},i=places.indexOf(current)
 setHash('places')
 showPlaces()
 if(i>=0&&room)transition={from,to:cardPose(i),mesh:room,start:performance.now()}
}
function route(){
 capturing=false;recording=0;clearInterval(buildTimer)
 const name=location.hash.slice(1)||'places'
 dialog.close()
 transition=null
 document.body.className=''
 if(['places','one','twelve','empty'].includes(name)){
 places=catalog.slice(0,({one:1,twelve:12,empty:0})[name]??3)
 scrollTop=0;showPlaces();return
 }
 gallery=false
 current=catalog[0]
 canvas.tabIndex=0
 scrub=name==='past'?.44:1
 expanded=name==='past'
 activeCam=name==='camera'?1:-1
 if(name==='scan'){startScan();return}
 if(name==='building'){startBuild();return}
 place()
}

// Scan previews are synthetic. The same angular mask reveals both the room and the miniature.
let capturing=false,recording=0,buildTimer,pan=0,scanStart,origin
paths.down='M6 9l6 6 6-6'
function newPlace(){
 return {name:'New place',id:'living',model:'living-now',fresh:true}
}
function choosePlace(){
 sheet('Places',places.map((p,i)=>button('choose-'+i,escapeText(p.name),'','row')).join('')+button('choose-new','New place','plus','row'))
}
function startScan(){
 if(!capturing){
 origin={gallery,current}
 if(gallery)current=places[0]||newPlace()
 }
 clearInterval(buildTimer)
 setHash('scan')
 gallery=false;transition=null;activeCam=-1;flight=0;expanded=false;scrub=1;pan=0
 capturing=true;recording=0;scanStart=performance.now()
 document.body.className='capturing'
 dialog.close()
 main.innerHTML=`<header class="scan-head">${button('cancel-scan','','close','round glass')}${button('choose',escapeText(current.name),'down','glass choice')}<span class="sim-label">Simulated</span></header>
 <div class="mini"><canvas width="360" height="300"></canvas></div>
 <div class="recorder"><time>00:00</time><button class="record" data-act="record"><span>Record</span></button></div>`
 refreshModel()
 invalidate()
}
function cancelScan(){
 capturing=false;recording=0
 current=origin.current
 document.body.className=''
 if(origin.gallery){setHash('places');showPlaces()}
 else{setHash('place');place()}
}
function panScan(e){
 const last=fingers.get(e.pointerId)
 if(!last)return
 pan=clamp(pan+(e.x-last.x)*.003,-.76,.76)
 fingers.set(e.pointerId,e)
 invalidate()
}
function toggleRecord(){
 if(recording){
 if(current.fresh){current.fresh=false;places.unshift(current)}
 dissolve()
 startBuild()
 return
 }
 recording=performance.now()
 document.body.classList.add('recording')
 $('.choice').disabled=true
 $('.record span').textContent='Stop'
 invalidate()
}
function drawScan(time){
 const elapsed=recording?Math.max(0,(time-recording)/1000):0
 const wait=motion.matches?0:(time-scanStart)/1000
 const sweep=recording?Math.min(6.4,2.25+elapsed*.175):2.25+.12*Math.sin(wait*.8)
 const heading=clamp((recording&&!motion.matches?Math.min(2.84,2.17+elapsed*.13):2.28+.08*Math.sin(wait*.8))+pan,1.45,3.12)
 const u=room.material.uniforms
 u.cut.value.set(4,4)
 u.sweep.value=sweep
 if(recording){
 const map=$('.mini canvas')
 const w=Math.min(canvas.width,360),h=w*5/6
 renderer.setViewport(0,0,w/renderer.getPixelRatio(),h/renderer.getPixelRatio())
 u.mini.value=1
 pose({...natural,zoom:1.12},{w:1.2,h:1,x:.6,y:.45})
 // Match the miniature's viewport instead of the full canvas.
 camera.clearViewOffset();camera.aspect=1.2;camera.updateProjectionMatrix()
 renderer.render(room,camera)
 const ctx=map.getContext('2d')
 ctx.clearRect(0,0,360,300)
 ctx.drawImage(canvas,0,canvas.height-h,w,h,0,0,360,300)
 u.mini.value=0
 renderer.setViewport(0,0,width,height);renderer.clear()
 $('time').textContent=[Math.floor(elapsed/60),Math.floor(elapsed%60)].map(t=>String(t).padStart(2,'0')).join(':')
 }
 interior({eye:[4.45,.38,1.42],target:[4.45+Math.cos(heading)*3,.38+Math.sin(heading)*3,.91]})
 camera.aspect=width/height
 camera.fov=clamp(78/Math.sqrt(camera.aspect),52,82)
 camera.updateProjectionMatrix()
 renderInterior()
 u.sweep.value=0
 if(recording||!motion.matches)invalidate()
}
function dissolve(){
 if(motion.matches||!room)return
 const layer=document.createElement('canvas')
 layer.width=canvas.width;layer.height=canvas.height
 layer.className='dissolve'
 draw(performance.now())
 layer.getContext('2d').drawImage(canvas,0,0)
 document.body.append(layer)
 layer.addEventListener('animationend',()=>layer.remove())
}
function startBuild(){
 setHash('building')
 capturing=false;recording=0;activeCam=-1;expanded=false;scrub=1
 orbit={...natural};changed=false
 document.body.className='building'
 place()
 $('.dock').remove()
 main.insertAdjacentHTML('beforeend',`<section class="build glass"><div><span role="status"></span><div class="meter"><i></i></div></div>${button('again','Scan more','scan','primary')}</section>`)
 const start=performance.now()
 function progress(){
 const t=Math.min(1,(performance.now()-start)/11000)
 const status=t<.18?'Uploading':t<.38?'Aligning':t<1?'Building':'Ready'
 $('.build span').textContent=status
 $('.meter i').style.width=t*100+'%'
 if(t===1){
 clearInterval(buildTimer)
 current.status='Live'
 $('.build').insertAdjacentHTML('beforeend',button('built','','close','round'))
 }
 }
 progress()
 clearInterval(buildTimer)
 buildTimer=setInterval(progress,120)
}
function finishBuild(){
 clearInterval(buildTimer)
 document.body.classList.remove('building')
 setHash('place');place()
}
window.onhashchange=route
route()
