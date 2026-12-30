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
side:T.DoubleSide, uniforms:{picture:{value:texture},cut:{value:new T.Vector2(4,4)}},
vertexShader:`attribute float wall;
varying vec3 point; varying vec2 st; varying float surface;
void main(){
point=position;st=uv;surface=wall;
gl_Position=projectionMatrix*modelViewMatrix*vec4(point,1.);
}`,
fragmentShader:`uniform sampler2D picture;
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
camera.setViewOffset(box.w,box.h,box.w/2-box.x,box.h/2-box.y,width,height)
}
function stage(){
const s=Math.min(width*.935,height*.99)
return {w:s,h:s,x:width*.512,y:height*.45}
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
delta=clamp(time-lastFrame,10,48);lastFrame=time
 frame=0
 renderer.clear()
 if(!room)return
 renderRoom(room,orbit,stage())
 document.body.dataset.ready='true'
}
loadModel('living-now').then(model=>{room=model;invalidate()})

const fingers=new Map()
function distance(){const [a,b]=fingers.values();return Math.hypot(a.x-b.x,a.y-b.y)}
canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);fingers.set(e.pointerId,e)}
canvas.onpointerup=canvas.onpointercancel=e=>fingers.delete(e.pointerId)
canvas.onpointermove=e=>{
const last=fingers.get(e.pointerId)
if(!last)return
const d=fingers.size===2?distance():0
fingers.set(e.pointerId,e)
if(d)orbit.zoom=clamp(orbit.zoom*distance()/d,.6,2.7)
else{
orbit.yaw-=(e.x-last.x)*.008
orbit.pitch=clamp(orbit.pitch+(e.y-last.y)*.006,.12,1.48)
}
invalidate()
}
canvas.onwheel=e=>{orbit.zoom=clamp(orbit.zoom*Math.exp(-e.deltaY*.001),.6,2.7);invalidate()}
canvas.onkeydown=e=>{
if(e.key==='ArrowRight')orbit.yaw+=.16
if(e.key==='ArrowLeft')orbit.yaw-=.16
if(e.key==='ArrowDown')orbit.pitch=Math.max(.12,orbit.pitch-.1)
if(e.key==='ArrowUp')orbit.pitch=Math.min(1.48,orbit.pitch+.1)
invalidate()
}
