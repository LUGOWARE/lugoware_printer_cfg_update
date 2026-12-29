const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require.resolve('../maintenance/mainsail_mesh.js'),'utf8');
let tests=0;
function setup(socket,name='a.gcode',path='',locale='ko'){
  const created=[],timers=new Map(),logs=[];
  const element=()=>({isConnected:true,style:{},dataset:{},append(){},setAttribute(){},before(){},remove(){}});
  const page={$socket:socket,currentPath:path,file:{filename:name},$i18n:{locale},startPrint(){throw Error('unpatched')},
    closeDialog(){logs.push('close')},$store:{dispatch(action){logs.push(action)}}};
  const dialog={__vue__:page,matches:()=>true,querySelectorAll:()=>[],querySelector:s=>s==='.v-card__actions'?element():null};
  let capture;
  const document={addEventListener(type,fn){if(type==='click')capture=fn},head:element(),documentElement:{},createElement(){const e=element();created.push(e);return e},
    querySelectorAll:s=>s==='.v-dialog--active'?[dialog]:[]};
  vm.runInNewContext(source,{document,window:{},console:{error(){}},MutationObserver:class{observe(){}},
    setTimeout(fn){timers.set(fn,fn);return fn},clearTimeout(fn){timers.delete(fn)}});
  return {page,reopen(){page.__lugoMeshUI.row.isConnected=false;capture({target:{closest:()=>true}})},ui:page.__lugoMeshUI,logs,expire(){for(const fn of timers.values())fn()}};
}
(async()=>{
 for(const api of ['request','emitAndWait','emit'])for(const mesh of [true,false])for(const [path,name,out] of [
  ['','a.gcode','a.gcode'],['/','abc.gcode','abc.gcode'],['/folder','a.gcode','folder/a.gcode'],
  ['/dir/','dir/a.gcode','dir/a.gcode'],['/other','/usb/테스트 1.gcode','usb/테스트 1.gcode'],
  ['usb/부품','x "1".gcode','usb/부품/x \\"1\\".gcode']]){
  const calls=[];
  const socket={[api](...args){calls.push(args);return Promise.resolve('ok')}};
  if(api==='request')socket.emit=()=>calls.push('wrong fallback');
  const {page,ui,logs}=setup(socket,name,path);
  ui.input.checked=mesh;
  page.$store.state={printer:{print_stats:{state:'standby'}}};
  const first=page.startPrint(name);page.$store.state.printer={print_stats:{state:'printing',filename:out.replaceAll(String.fromCharCode(92),'')},virtual_sdcard:{is_active:true}};assert.equal(logs.length,0);
  await page.startPrint(name);await first;await page.startPrint(name);
  assert.equal(calls.length,1);
  assert.equal(calls[0][0],'printer.gcode.script');
  assert.equal(calls[0][1].script,'SCREEN_MESH_SELECT ENABLE='+Number(mesh)+(mesh?'':' LANG=ko')+'\nSDCARD_PRINT_FILE FILENAME="'+out+'"');
  assert.equal(logs[0],'close');
  assert.equal(logs[1],'switchToDashboard');
  tests++;
 }
 for(const name of ['../a','/a/../b','a\nG28','a\rG28','a\x00b','a;b','a#b','a*b','x\\a','a//b','./a','/','C:/x','']){
  let count=0;const {page,ui}=setup({request(){count++}},name);
  await page.startPrint(name);assert.equal(count,0);assert.ok(ui.note.textContent);tests++;
 }
 for(const lang of ['ko','en','zh_CN','ja','jp','es']){
  let count=0;const {page,ui,logs}=setup({request(){count++;return Promise.reject(Error())},emit(){count++}},'a.gcode','',lang);
  await page.startPrint();await page.startPrint();assert.equal(count,1);assert.equal(logs.length,0);assert.equal(ui.note.textContent,ui.words[3]);tests++;
 }
 for(const error of [false,{error:'no'},null,undefined]){
  const {page,logs,ui}=setup({request:async()=>error});await page.startPrint();assert.equal(logs.length,0);assert.ok(ui.note.textContent);tests++;
 }
 for(const timeout of [true,false]){
  let calls=0,done;
  const {page,logs,expire}=setup({request:()=>{calls++;return new Promise(r=>done=r)}});
  const first=page.startPrint();
  if(timeout)expire();else page.file.filename='changed.gcode';
  done('ok');await first;assert.equal(calls,1);assert.equal(logs.length,0);tests++;
 }
 for(const fail of [false,true]){
  const ws=new EventTarget();ws.readyState=1;
  const {page,logs}=setup({instance:ws,messageId:42,emit(){}});
  page.$store.state={printer:{print_stats:{state:'standby'}}};
  const run=page.startPrint();page.$store.state.printer={print_stats:{state:'printing',filename:'a.gcode'},virtual_sdcard:{is_active:true}};
  for(const id of [41,42])ws.dispatchEvent(new MessageEvent('message',{data:JSON.stringify({id,...(fail?{error:{}}:{result:'ok'})})}));
  await run;assert.equal(logs.length,fail?0:2);tests++;
 }
 for(const mode of ['idle','old','different','analysis','error','late','complete','disconnected']){
  let count=0;
  const {page,ui,logs,expire}=setup({request:async()=>{count++;return {}}});
  const printer={print_stats:{state:mode==='old'?'complete':'standby',filename:'a.gcode'},lugo_preanalysis:{generation:3,state:'idle'}};
  page.$store.state={printer};
  const run=page.startPrint();
  if(['analysis','error'].includes(mode))printer.lugo_preanalysis={generation:4,state:mode==='error'?'error':'reading',filename:'a.gcode'};
  if(mode==='different')printer.print_stats={state:'printing',filename:'b.gcode'};
  if(mode==='complete')printer.print_stats={state:'complete',filename:'a.gcode',total_duration:1};
  if(mode==='disconnected')page.$socket={};
  await new Promise(r=>setImmediate(r));
  if(mode==='late'){printer.print_stats={state:'printing',filename:'a.gcode'};printer.virtual_sdcard={is_active:true}}
  if(mode==='analysis'){
    for(let i=0;i<50;i++){expire();await new Promise(r=>setImmediate(r))}
    assert.equal(ui.note.textContent,ui.words[5]);printer.lugo_preanalysis.state='error';
  }
  for(let i=0;i<45;i++){expire();await new Promise(r=>setImmediate(r))}
  await run;await page.startPrint();assert.equal(count,1);
  assert.equal(logs.includes('close'),mode==='late',mode);
  if(mode!=='late')assert.ok(ui.note.textContent,mode);
  if(['error','analysis'].includes(mode))assert.equal(ui.note.textContent,ui.words[6]);
  tests++;
 }
 for(const locale of ['ko','en','ja','es','zh']){
  let count=0;
  const {page,reopen,logs}=setup({request:async()=>{count++;throw Error()}},'한 글.gcode','/부품',locale);
  await page.startPrint();reopen();await page.startPrint();await page.startPrint();
  assert.equal(count,2);assert.equal(logs.length,0);assert.equal(page.__lugoMeshUI.words.length,9);tests++;
 }
 for(const state of ['paused','printing','reading','finishing']){
   let count=0;const {page,ui}=setup({request(){count++}});
   page.$store.state={printer:{print_stats:{state},lugo_preanalysis:{state}}};
   await page.startPrint();assert.equal(count,0);assert.equal(ui.note.textContent,ui.words[8]);tests++;
 }
 {
   let count=0;
   const socket={instance:{readyState:3}, request:async()=>{count++;return null}};
   const {page,ui}=setup(socket);
   await page.startPrint();
   assert.equal(count,0);assert.equal(ui.sent,false);
   socket.instance.readyState=1;
   await page.startPrint();await page.startPrint();
   assert.equal(count,1);tests++;
 }
 console.log(tests+' passed');
})().catch(e=>{console.error(e);process.exitCode=1});
