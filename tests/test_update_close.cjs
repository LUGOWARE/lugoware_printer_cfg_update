const assert = require('node:assert/strict')
const fs = require('node:fs'), vm = require('node:vm')
const source = fs.readFileSync(__dirname + '/../maintenance/mainsail_reconnect.js', 'utf8')
const key = 'server/updateManager/'
function page(storage) {
    let sub, click, reset = 0
    const store = {subscribe(fn) { sub = fn }, commit(type) {
        assert.equal(type, key + 'resetUpdateResponse')
        reset++
        sub({type})
    }}
    const window = {sessionStorage: storage, setInterval() {}, setTimeout() {}}
    const document = {querySelector() {return {__vue__: {$store: store}}},
        addEventListener(type, fn) {if (type === 'click') click = fn}}
    vm.runInNewContext(source, {window, document})
    return {get reset() {return reset}, receive(id, replay=true, complete=true) {
        sub({type:key + 'addUpdateResponse', payload:{application: replay?'lugoware_system':'full',
            complete, lugoware_run:id, lugoware_replay:replay}})
    }, close() {
        const dialog = {application:'full',complete:true,close(){},$store:store}
        click({target:{closest:()=>({__vue__:{$parent:dialog}})}})
    }, dismiss() {sub({type:key+'resetUpdateResponse'})}}
}
const session = () => ({getItem(k){return this[k]},setItem(k,v){this[k]=v}})
const s = session(), a = page(s)
a.receive('one',false)
a.close()
const b = page(s)
b.receive('one')
assert.equal(b.reset,1)
b.receive('two')
b.receive('one',true,false)
b.receive('one',false)
assert.equal(b.reset,1)
const other = page(session())
other.receive('one')
assert.equal(other.reset,0)
other.dismiss()
other.receive('one')
assert.equal(other.reset,1)
const blocked = page({getItem(){throw Error()},setItem(){throw Error()}})
blocked.receive('one')
blocked.dismiss()
assert.equal(blocked.reset,0)
console.log('PASS full reload, tab-local dismiss, missed completion, new install, blocked storage')
