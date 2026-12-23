const {chromium}=require('playwright'),fs=require('fs'),assert=require('assert')
process.chdir(require('path').resolve(__dirname,'../..'))
const script=['panel','mainsail'].map(f=>fs.readFileSync('maintenance/xy_web/'+f+'.js','utf8')).join('\n')
;(async()=>{
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true})
try{
const page=await browser.newPage({viewport:{width:900,height:1100}})
const errors=[],posts=[]
page.on('pageerror',e=>errors.push(e.message))
let state={model:'W',aux:true,guard:'armed',busy:false,blocked:'',mounted:null,idle:true,cold:true,currents:Array(2).fill({run_current:2.5,hold_current:1.49}),job:{message:'T1 보정 완료'}}
await page.route('**/*',async r=>{
 const req=r.request(),action=req.url().split('/').pop()
 if(req.resourceType()==='document')return r.fulfill({contentType:'text/html',body:'<style>body{font:16px/1.5 Arial;background:#131313}.mb-3{margin-bottom:24px}</style><div id="app" class="v-main"><div class="container"><div class="row"><div class="col"><div class="v-card temperature-panel"></div><div class="v-card console"></div></div></div></div></div>'})
 if(!req.url().startsWith('http://mock.invalid/server/lugoware_xy/'))return r.abort()
 if(req.method()==='POST')posts.push([action,req.postDataJSON()])
 const result=action==='status'?state:action==='report'?{time:'12:00',outcome:'done',tool:'T2',message:'T2 보정 완료',notes:['X축 +4 · 12속도 교차 검증 통과 최저 SGT']}:action==='prepare'?{token:'test',mounted:null}:{message:'상태 갱신 중'}
 await r.fulfill({json:{result}})
})
await page.goto('http://mock.invalid/')
await page.evaluate(()=>{document.querySelector('#app').__vue__={$i18n:{locale:'ko'},$store:{state:{socket:{isConnected:true,hostname:location.hostname,port:80,protocol:'ws',path:'/'}}}}})
await page.addScriptTag({content:'(()=>{\n'+script+'\nwindow.check=refresh;window.mountCard=mount;window.translate=xyTranslate})()'})
const host=page.locator('#lugoware-xy-panel')
const el=id=>host.locator('#'+id)
await el('clear').waitFor()
await page.waitForFunction(()=>!document.querySelector('#lugoware-xy-panel').shadowRoot.getElementById('clear').disabled)
await el('T2').click();await el('clear').check();await el('start').click();await el('review').waitFor()
await el('history').click();await el('report').getByText('12:00',{exact:false}).waitFor({timeout:2000})
const locales={'ko-KR':'ko','en-US':'en','ja-JP':'ja','zh_CN':'zh','es-ES':'es'}
for(const [key,lang] of Object.entries(locales)){
 await page.evaluate(key=>{document.querySelector('#app').__vue__.$i18n.locale={value:key};mountCard()},key)
 assert.equal(await host.getAttribute('lang'),lang)
 assert(await el('clear').isChecked())
 assert.equal(await el('T2').getAttribute('aria-pressed'),'true')
 assert((await el('summary').innerText()).includes('T2'))
 const txt=await host.evaluate(e=>e.shadowRoot.getElementById('body').innerText)
 if(lang!=='ko')assert(!/[가-힣]/.test(txt),txt)
 for(const width of [280,375,550,785]){
   const fail=await host.evaluate((e,w)=>{e.parentElement.style.width=w+'px'
    if(!e.previousElementSibling.matches('.temperature-panel')||!e.nextElementSibling.matches('.console'))throw Error('position')
    return [e,...e.shadowRoot.querySelectorAll('*')].filter(x=>x.clientWidth>0&&x.scrollWidth>x.clientWidth+1).map(x=>x.id||x.tagName)},width)
   assert(!fail.length,lang+' '+width+' '+fail)
   if(width===550&&process.env.XY_PREVIEW)await host.screenshot({path:process.env.XY_PREVIEW+'/'+lang+'.png'})
 }
 console.log(lang,'OK')
}
assert.equal(posts.length,1)
await el('accept').click()
await page.waitForFunction(()=>document.querySelector('#lugoware-xy-panel').shadowRoot.getElementById('review').hidden)
assert.deepEqual(posts[1],['start',{tool:'T2',confirmed:true,token:'test'}])
for(const patch of [{aux:false,blocked:'툴 번호와 센서를 본체에서 확인하세요.'},{busy:true,blocked:'보정 작업 중',job:{state:'measuring',target_tool:'T2',message:'T2 짧은 대각선 700 mm/s 1/4',progress:42,eta_seconds:121}},{job:{state:'stopping',progress:42,message:'중지 요청됨 · 복원 대기'}}]){
 Object.assign(state,patch)
 await page.evaluate(()=>check())
 for(const [k,l] of Object.entries(locales)){
   const text=await page.evaluate(k=>{document.querySelector('#app').__vue__.$i18n.locale=k;mountCard();return document.querySelector('#lugoware-xy-panel').shadowRoot.getElementById('body').innerText},k)
   if(l!=='ko')assert(!/[가-힣]/.test(text),text)
   if(state.busy)assert(text.includes('42%'))
   assert(await el('start').isDisabled())
 }
}
assert(await el('stop').isDisabled())
assert.equal(posts.length,2)
assert.deepEqual(errors,[])
console.log('PASS: 20 layout cases, 15 state cases, mock transport only')
} finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
