const fs=require('fs'), vm=require('vm'),assert=require('assert')
process.chdir(require('path').resolve(__dirname,'../..'))
const {xyText,xyTranslate,xyLanguage}=vm.runInNewContext(fs.readFileSync('maintenance/xy_web/panel.js','utf8')+'\n;({xyText,xyTranslate,xyLanguage})')
const py=fs.readFileSync('maintenance/xy_web/lugoware_xy.py','utf8')
const phrases=[...py.matchAll(/'([^'\n]*[가-힣][^'\n]*)'/g)].map(m=>m[1]).filter(s=>s!=='장착 툴').map(s=>s.replace(/^ · /,''))
const msgs=[...phrases,'T1 보정 완료 · 종료 후 30초 동안 재시작 대기','T4 도킹 완료 · 결합 확인 중','T1 큰 원 700 mm/s 2/4','T2 X 350 mm/s 1/4','후보 선별 · 8자 200 mm/s 1/4','T3 원래 거치대로 복귀 중','X축 +4 · 12속도 교차 검증 통과 최저 SGT']
for(const lang of ['en','ja','zh','es']){
 for(const s of [...Object.keys(xyText),...msgs]){
  const result=xyTranslate(lang,s)
  assert(result&&!/[가-힣]/.test(result),s+' '+result)
  assert.deepEqual(result.match(/\d+/g),s.match(/\d+/g),s)
 }
 assert(xyTranslate(lang,'미등록 34').endsWith('미등록 34'))
}
console.log(Object.keys(xyText).length,'keys;',phrases.length,'server strings;',msgs.length-phrases.length,'dynamic cases; all OK')
