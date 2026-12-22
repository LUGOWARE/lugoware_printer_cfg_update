const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require.resolve('../maintenance/mainsail_mesh.js'),'utf8');
let tests=0;
function setup(socket,name='a.gcode',path='',locale='ko'){
  const created=[],timers=new Map(),logs=[];
  const element=()=>({isConnected:true,style:{},dataset:{},append(){},setAttribute(){},before(){},remove(){}});
  const page={$socket:socket,currentPath:path,file:{filename:name},$i18n:{locale},startPrint(){throw Error('unpatched')},
    closeDialog(){logs.push('close')},$store:{dispatch(action){logs.push(action)}}};
  const dialog={__vue__:page,matches:()=>true,querySelectorAll:()=>[],querySelector:s=>s==='.v-card__actions'?element():null};
  const document={head:element(),documentElement:{},createElement(){const e=element();created.push(e);return e},
    querySelectorAll:s=>s==='.v-dialog--active'?[dialog]:[]};
  vm.runInNewContext(source,{document,window:{},console:{error(){}},MutationObserver:class{observe(){}},
    setTimeout(fn){timers.set(fn,fn);return fn},clearTimeout(fn){timers.delete(fn)}});
  return {page,ui:page.__lugoMeshUI,logs,expire(){for(const fn of timers.values())fn()}};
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
  const first=page.startPrint(name);assert.equal(logs.length,0);
  await page.startPrint(name);await first;await page.startPrint(name);
  assert.equal(calls.length,1);
  assert.equal(calls[0][0],'printer.gcode.script');
  assert.equal(calls[0][1].script,'SCREEN_MESH_SELECT ENABLE='+Number(mesh)+'\nSDCARD_PRINT_FILE FILENAME="'+out+'"');
  assert.equal(logs[0],'close');
  if(api!=='emit')assert.equal(logs[1],'switchToDashboard');else assert.equal(calls[0][2].action,'switchToDashboard');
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
  const run=page.startPrint();
  for(const id of [41,42])ws.dispatchEvent(new MessageEvent('message',{data:JSON.stringify({id,...(fail?{error:{}}:{result:'ok'})})}));
  await run;assert.equal(logs.length,fail?0:1);tests++;
 }
 console.log(tests+' passed');
})().catch(e=>{console.error(e);process.exitCode=1});
