// Offline build against the local Mochi2D source tree; nothing is installed globally.
import { createRequire } from 'node:module';
import { mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
process.chdir(fileURLToPath(new URL('.', import.meta.url)));
const src = resolve('../.runtime/web-stage-build');
const deps = resolve('../.runtime/stage-deps/node_modules');
const require = createRequire(import.meta.url);
const { buildSync } = require(`${deps}/esbuild`);
const { Resvg } = require(`${deps}/@resvg/resvg-js`);
const version = JSON.parse(readFileSync(`${src}/package.json`)).version;
if (version !== '0.24.1') throw Error(`Unexpected Mochi2D ${version}`);
const bundle = { bundle:true, nodePaths:[deps], define:{__MOCHI2D_VERSION__:JSON.stringify(version)} };
mkdirSync('public/lin',{recursive:true});
buildSync({...bundle, stdin:{contents:`export {MochiView} from './src/lib/index.ts';
  export {createIcons, FolderOpen, RotateCcw, Play, Square, AudioLines, Music2, Smile, Move, Crown, RefreshCw} from 'lucide';`,
  resolveDir:src},format:'esm',minify:true,outfile:'public/runtime.js',legalComments:'eof'});
for (const [file, dest] of [[`${src}/LICENSE`,'mochi'],[`${src}/THIRD_PARTY_NOTICES.md`,'notices'],
    [`${deps}/fflate/LICENSE`,'fflate'],[`${deps}/lucide/LICENSE`,'lucide']])
  copyFileSync(file, `public/${dest}.txt`);
buildSync({...bundle,entryPoints:[`${src}/test/support/synth.ts`],platform:'node',outfile:`${src}/synth.cjs`});
const {Synth} = require(`${src}/synth.cjs`);
const rig = new Synth(5);
rig.canvas = {pixelsPerUnit:320, originX:320, originY:360, width:640, height:720, flags:0};
rig.part({id:'PartMain'});
const bind = (name, min=0, max=1, def=0) => rig.binding(rig.param(name,min,max,def),[min,max]);
const breath=bind('ParamBreath'), wave=bind('ParamWave'), blush=bind('ParamBlush');
const mouth=bind('ParamMouthOpenY'), gaze=bind('ParamEyeBallX',-1,1);
const blink=[bind('ParamEyeLOpen',0,1,1),bind('ParamEyeROpen',0,1,1)];
const tilt=bind('ParamChessTilt',-1,1), nod=bind('ParamChessNod',-1,1);
const focus=bind('ParamChessFocus',-1,1);
const outline='#352943';
const gradient=(id,a,b)=>`<linearGradient id="${id}" x2="0" y2="1"><stop stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient>`;
const defs=gradient('hair','#363248','#935874')+gradient('eye','#443664','#43c4ba')+
  gradient('coat','#fbfcff','#c4e5e1')+gradient('skin','#ffc6b5','#fff1dc');
const path=(d,fill,stroke=outline,width=4)=>`<path d="${d}" fill="${fill}" stroke="${stroke}" stroke-width="${width}" stroke-linejoin="round" stroke-linecap="round"/>`;
const oval=(x,y,rx,ry,fill)=>`<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="${fill}"/>`;
const pair=shape=>shape+`<g transform="translate(640 0) scale(-1 1)">${shape}</g>`;
const art=[];
// One texture atlas. The first binding varies fastest within each keyform run.
function layer(id,shape,drivers=[],transform=(x,y)=>[x,y]){
  const n=art.length, u=n%4,v=Math.floor(n/4);
  const headLayer=id!=='Body' && id!=='Wave';
  if(headLayer)drivers=[...drivers,tilt,nod];
  art.push(`<g transform="translate(${640*u} ${720*v})" clip-path="url(#tile)">${shape}</g>`);
  const keyforms=Array.from({length:2**drivers.length},(_,k)=>{
    const bits=drivers.map((_,i)=>(k>>i)&1);
    const positions=[[0,0],[640,0],[0,720],[640,720]].flatMap(([x,y])=>{
      let [px,py]=transform(x,y,...bits);
      if(headLayer){
        const lean=bits.at(-2)*2-1;
        [px,py]=[px-(py-452)*.155*lean,py+(px-320)*.155*lean+34*(bits.at(-1)*2-1)];
      }
      return [(px-320)/320,(py-360)/320];
    });
    return {positions,opacity:id==='Blush'?bits[0]:1,drawOrder:400+n};
  });
  const l=(640*u+5)/2560,r=(640*u+635)/2560,t=(720*v+5)/2880,b=(720*v+715)/2880;
  rig.mesh({id,band:drivers.length?rig.band(drivers):0,keyforms,uvs:[l,t,r,t,l,b,r,b],triangles:[0,2,1,1,2,3]});
}
const lift=(x,y,b)=>[x,y-10*b];
const head=(id,shape)=>layer(id,shape,[breath],lift);
head('HairBack',path('M135 235 Q120 39 316 40 Q516 27 503 248 Q492 413 564 522 Q501 570 430 551 L416 510 L407 566 L220 564 Q153 576 86 536 Q136 480 135 235Z','url(#hair)')+
  pair(path('M155 326 Q143 496 104 526 Q140 528 168 501','none','#be7d8b',5)));
layer('Body',path('M116 719 L136 572 Q144 503 278 477 L284 418 L356 418 L362 477 Q495 500 504 572 L524 719Z','url(#skin)')+
  path('M96 719 L122 570 Q134 506 260 481 L320 535 L380 481 Q510 503 518 570 L547 719Z','url(#coat)')+
  pair(path('M170 516 L251 471 L320 540 L320 592 Q234 538 170 516Z','#294c59')+
    path('M195 515 L248 485 L302 541','none','#78caba',5)+path('M165 718 L180 603','none','#728d9a',4))+
  pair(path('M319 578 Q230 516 234 549 L239 619 Q250 632 317 592 L251 664 L291 668 L322 588Z','#e86378'))+
  path('M320 553 L343 584 L320 615 L297 584Z','#ffc966')+oval(320,584,8,10,'#fff7ce'),
  [breath],(x,y,b)=>[x,y-(720-y)*b/24]);
head('Face',pair(oval(167,320,30,42,'#f7ac9f'))+
  path('M154 229 Q150 92 321 95 Q495 91 486 240 L467 341 Q453 424 338 465 Q320 474 302 465 Q189 424 173 341Z','#ffebdb')+
  pair(oval(219,356,39,16,'#ffd3c6'))+
  path('M319 344 L316 349 L322 350','none','#d29085',3));
layer('Blush',pair(oval(220,358,44,18,'#ffb4ac')+path('M201 361 l7 -9 M217 362 l7 -9 M233 362 l7 -9','none','#ee828c',3)),[blush,breath],(x,y,_,b)=>lift(x,y,b));
for(let i=0;i<2;i++){
  const x=i?398:242;
  const brow=path('M193 245 Q225 224 277 237','none','#805264',6);
  layer(`Brow${i}`,i?`<g transform="translate(640 0) scale(-1 1)">${brow}</g>`:brow,
    [focus,breath],(X,Y,f,b)=>[X,Y+(f*2-1)*(12+(X-x)*(i?-.3:.3))-10*b]);
  const eye=(X,Y,o,b)=>[X,315+(Y-315)*(.04+.96*o)-10*b];
  layer(`Eye${i}`,oval(x,304,44,37,'white'),[blink[i],breath],eye);
  layer(`Iris${i}`,oval(x,302,29,38,outline)+oval(x,302,25,34,'url(#eye)')+oval(x,296,14,23,'#302941')+
    oval(x-12,284,10,10,'white')+oval(x+14,311,5,5,'#fff')+oval(x,327,10,4,'#c2ffda'),
    [blink[i],breath,gaze],(X,Y,o,b,g)=>eye(X+16*g-8,Y,o,b));
  const lash=path('M286 294 Q255 248 203 285 L183 271 L195 291 L181 287 L199 304 Q241 252 286 300Z',outline);
  layer(`Lash${i}`,i?`<g transform="translate(640 0) scale(-1 1)">${lash}</g>`:lash,
    [blink[i],breath],(X,Y,o,b)=>[X,315+(Y-315)*(.28+.72*o)-10*b]);
}
layer('Mouth',path('M288 388 Q320 398 352 388 Q346 429 320 430 Q294 429 288 388Z','#863a56')+
  path('M300 411 Q319 401 340 411 Q320 438 300 411','#ff96a0','none'),[mouth,breath],
  (x,y,m,b)=>[x,388+(y-388)*(.10+.9*m)-10*b]);
head('Fringe',path('M141 246 Q106 113 221 68 Q266 32 346 51 Q468 38 494 166 Q517 229 477 317 L456 226 Q377 195 352 132 Q356 197 416 225 Q294 202 288 130 Q271 207 190 230 L171 306Z','url(#hair)')+
  path('M309 63 Q328 4 404 25 Q351 24 338 63','#483750')+
  path('M183 154 Q207 107 256 101 L238 120 L271 111 L260 125 Q207 130 183 154 M383 102 Q433 109 455 157 L422 137 L428 149Z','#966986','none')+
  pair(path('M157 214 Q146 359 219 453 Q173 419 161 368 Q162 425 194 456 Q117 392 136 225','url(#hair)'))+
  path('M430 153 l15 19 22 -10 -6 24 19 15 -25 1 -9 23 -8 -24 -24 -2 19 -14Z','#ffd572'));
layer('Wave',path('M504 584 Q526 551 521 508 L511 481 Q494 454 501 446 Q510 439 528 461 L529 412 Q530 398 542 406 L545 443 L553 394 Q558 386 566 395 L563 445 L578 409 Q587 400 591 414 L579 455 L598 438 Q610 434 609 449 L578 498 L568 546 L561 590Z','#ffead7')+
  path('M456 665 Q465 552 509 519 L589 542 L567 668 Q542 718 482 693Z','url(#coat)')+
  path('M497 538 L508 502 L593 525 L583 562Z','#294c59')+path('M514 519 L579 536','none','#90ece0',5),
  [wave],(x,y,w)=>[x+(y-671)*(.36*w+.15),y+365*(1-w)-83*w]);
writeFileSync('public/lin/atlas.png',new Resvg(`<svg xmlns="http://www.w3.org/2000/svg" width="2560" height="2880"><defs>${defs}<clipPath id="tile"><rect width="640" height="720"/></clipPath></defs>${art.join('')}</svg>`).render().asPng());
writeFileSync('public/lin/lin.moc3',rig.build());
const json=(file,data)=>writeFileSync(`public/lin/${file}`,JSON.stringify(data));
function motion(name,id,values,step){
  const file=`${name}.motion3.json`;
  const curves=[{Target:'Parameter',Id:id,Segments:[0,values[0],...values.slice(1).flatMap((x,i)=>[0,(i+1)*step,x])]}];
  if(name==='Idle')for(const side of ['L','R']){
    curves.push({Target:'Parameter',Id:`ParamEye${side}Open`,Segments:[0,1,0,2.65,1,0,2.73,0,0,2.78,0,0,2.91,1,0,4,1]});
  }
  const segments=curves.reduce((sum,c)=>sum+(c.Segments.length-2)/3,0);
  json(file,{Version:3, Meta:{Duration:(values.length-1)*step,Fps:30,Loop:name==='Idle',AreBeziersRestricted:true,
    CurveCount:curves.length,TotalSegmentCount:segments,TotalPointCount:segments+curves.length,UserDataCount:0,TotalUserDataSize:0},
    Curves:curves});
  return [{File:file,FadeInTime:.15,FadeOutTime:.2}];
}
json('warm.exp3.json',{Type:'Live2D Expression',FadeInTime:.25,FadeOutTime:.25,Parameters:[{Id:'ParamBlush',Value:1,Blend:'Overwrite'}]});
json('lin.model3.json',{Version:3,FileReferences:{Moc:'lin.moc3',Textures:['atlas.png'],
  Motions:{Idle:motion('Idle','ParamBreath',[0,.18,.5,.82,1,.82,.5,.18,0],.5),
           Wave:motion('Wave','ParamWave',[0,.38,.8,1,.82,1,.82,1,.7,.25,0],.24)},
  Expressions:[{Name:'Warm',File:'warm.exp3.json'}]},
  Groups:[{Target:'Parameter',Name:'EyeBlink',Ids:['ParamEyeLOpen','ParamEyeROpen']},
          {Target:'Parameter',Name:'LipSync',Ids:['ParamMouthOpenY']}]});
