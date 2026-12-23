// Same-origin installations only. Never follow an instance switch.
const host=document.createElement('div')
host.id='lugoware-xy-panel'
host.classList.add('mb-3','mb-md-6')
let refresh
function samePrinter(){
  const socket=document.getElementById('app')?.__vue__?.$store?.state?.socket
  const tls=location.protocol==='https:'
  return socket?.isConnected===true && socket.hostname===location.hostname &&
    socket.protocol===(tls?'wss':'ws') && Number(socket.port)===Number(location.port||(tls?443:80)) &&
    ['','/'].includes(socket.path)
}
function dashboard(){
  return location.pathname==='/' && ['','#','#/'].includes(location.hash)
}
async function request(action,body){
  if(!samePrinter()||!dashboard()||!host.isConnected)throw Error('현재 프린터의 직접 연결을 확인하세요.')
  const abort=new AbortController()
  const timeout=setTimeout(()=>abort.abort(),body?20000:5000)
  try{
    const response=await fetch('/server/lugoware_xy/'+action,{
      method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:{},
      credentials:'same-origin',mode:'same-origin',redirect:'error',cache:'no-store',
      body:body?JSON.stringify(body):undefined,signal:abort.signal})
    if(!samePrinter())throw Error('선택된 기기가 바뀌었습니다.')
    if([401,403].includes(response.status))throw Error('Moonraker 인증이 필요합니다.')
    const data=await response.json()
    if(!response.ok||!data.result)throw Error(data.error?.message||'본체 보정 상태를 확인하세요.')
    return data.result
  }catch(e){
    if(e.name==='AbortError'||e instanceof TypeError||e instanceof SyntaxError)
      throw Error('응답 미확인 · 재시도 전에 본체를 확인하세요.')
    throw e
  }finally{clearTimeout(timeout)}
}
function mount(){
  if(!dashboard()||!samePrinter()){
    if(host.isConnected){host.remove();refresh?.()}
    return
  }
  refresh?.language?.()
  const rows=document.querySelectorAll('.v-main .container > .row, .v-main .container > div > .row')
  let fallback
  for(const row of rows){
    const columns=[...row.children].filter(c=>c.matches('.col,[class^="col-"],[class*=" col-"]'))
    if(!columns.length||!row.querySelector('.v-card'))continue
    fallback ||= columns[columns.length-1]
    for(const col of columns){
      const temp=col.querySelector('.temperature-panel, .temperature-panel-table')
      if(!temp)continue
      const card=temp.closest('.v-card') || temp
      if(!col.contains(card)||card===col)continue
      if(card.nextElementSibling===host)return
      card.after(host)
      return mounted()
    }
  }
  if(!fallback||host.parentNode===fallback)return
  fallback.append(host)
  mounted()
}
function mounted(){
  if(!refresh)refresh=renderXY(host,request,location.host)
  else refresh()
}
let scheduled=false
function queue(){
  if(scheduled)return
  scheduled=true
  requestAnimationFrame(()=>{scheduled=false;mount()})
}
new MutationObserver(queue).observe(document.body,{childList:true,subtree:true})
window.addEventListener('hashchange',queue)
window.addEventListener('popstate',queue)
setInterval(()=>{if(!document.hidden)mount()},2500)
mount()
