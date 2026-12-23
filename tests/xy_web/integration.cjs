const {chromium}=require('playwright'),assert=require('node:assert/strict')
;(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'})
 try{
 for(const aux of [false,true])for(const slow of [false,true]){
 const p=await browser.newPage({locale:"ko-KR",viewport:{width:aux?390:1360,height:845}})
 p.setDefaultTimeout(3000)
 const calls=[],errors=[]
 p.on('pageerror',e=>errors.push(String(e)))
 let busy=false,release
 const delayed=new Promise(resolve=>{release=resolve})
 await p.route('**/*',async r=>{
   const url=new URL(r.request().url())
   assert.equal(url.hostname,'m5p.invalid')
   if(url.pathname==='/')return r.fulfill({contentType:'text/html',body:'<div id="app"><main class="v-main"><div class="container"><div><div class="row"><div class="col-7"><div class="v-card"></div></div><div class="col-5"></div></div></div></div></main></div>'})
   const a=url.pathname.split('/').pop()
   calls.push(a)
   if(a==='start'){assert.equal(r.request().postDataJSON().token,'bound');busy=true;if(slow)await delayed}
   if(a==='stop'){busy=false;release()}
   assert.equal(r.request().method(),a==='status'?'GET':'POST')
   await r.fulfill({json:{result:a==='status'?{model:aux?'W':'M',guard:'armed',aux,busy,job:busy?{progress:44,message:'X축 측정'}:{},mounted:null}:a==='prepare'?{token:'bound',mounted:null}:a==='start'?{state:'starting',start_id:'fresh',target_tool:'T1'}:{}}})
 })
 await p.goto('http://m5p.invalid/')
 await p.evaluate(()=>{document.documentElement.lang='ko';document.querySelector('#app').__vue__={$store:{state:{socket:{hostname:'m5p.invalid',port:80,path:'',protocol:'ws',isConnected:true}}}}})
 await p.addScriptTag({content:require('node:child_process').execFileSync(process.env.PYTHON||'python3',['-B','-c','from install_mainsail_xy import bundle;import sys;sys.stdout.buffer.write(bundle())'],{cwd:require('node:path').resolve(__dirname,'../../maintenance')}).toString()})
 const el=id=>p.locator('#'+id)
 await el('clear').check()
 await el('start').click()
 await el('accept').click()
 await el('stop').waitFor()
 if(slow){
   await el('stop').click()
   await p.waitForFunction(()=>document.getElementById('lugoware-xy-panel').shadowRoot.getElementById('stop').hidden)
   assert.deepEqual(calls.slice(0,4),['status','prepare','start','stop'])
   assert(!busy)
   assert.deepEqual(errors,[])
   await p.close()
   console.log('PASS:',aux?'toolhead':'standard','stop before start response')
   continue
 }
 await p.getByText('44%',{exact:true}).waitFor()
 assert((await el('model').innerText()).includes(aux?'보조형':'표준형'))
 assert.deepEqual(calls,['status','prepare','start','status'])
 await el('stop').click()
 await el('start').waitFor()
 await el('clear').check()
 await p.evaluate(()=>{document.querySelector('#app').__vue__.$store.state.socket.hostname='other.invalid'})
 await el('start').click()
 await p.waitForTimeout(200)
 assert.deepEqual(calls,['status','prepare','start','status','stop','status'])
 assert(await el('accept').isHidden())
 await p.evaluate(()=>{location.hash='/console'})
 await p.waitForTimeout(250)
 assert.equal(await el('start').count(),0)
 assert.deepEqual(errors,[])
 await p.close()
 console.log('PASS:',aux?'toolhead':'standard','dashboard, mocked HTTP, target mismatch, route exit')
 }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
