// Deterministic delayed-transport tests of the actual screening.js request code.
const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const test=require('node:test'),assert=require('node:assert/strict');
function fixture(){
 const nodes=new Map();
 const document={getElementById(id){if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',addEventListener(){},replaceChildren(){this.textContent='';}});return nodes.get(id);}};
 let resolve;
 const context=vm.createContext({document,window:{addEventListener(){},confirm(){return true;}},fetch:()=>new Promise(r=>{resolve=r;})});
 vm.runInContext(fs.readFileSync(process.env.SCREENING_TEST_SOURCE||path.join(__dirname,'../../web/screening.js'),'utf8'),context);
 const run=code=>vm.runInContext(code,context);
 run("el('review-token').value='old-test-identity';el('review-list').value='a';");
 return {run,reply:(status,body)=>resolve({ok:status===200,status,json:async()=>body})};
}
test('late 401 cannot clear a newly connected identity',async()=>{
 const f=fixture(),pending=f.run("request('state',{review:'a'}).catch(e=>e.name)");
 f.run("clear();el('review-token').value='new-test-identity';el('review-state').textContent='new state';el('review-notice').textContent='new notice';");
 f.reply(401,{error:'old unauthorized'});
 assert.equal(await pending,'StaleReviewRequest');
 assert.equal(f.run("el('review-token').value"),'new-test-identity');
 assert.equal(f.run("el('review-state').textContent"),'new state');
 assert.equal(f.run("el('review-notice').textContent"),'new notice');
});
test('late success cannot continue an export after logout',async()=>{
 const f=fixture(),pending=f.run("request('export',{review:'a'}).then(()=>{el('review-state').textContent='leaked export';}).catch(e=>e.name)");
 f.run("el('review-logout').onclick();");f.reply(200,{private:'old material'});
 assert.equal(await pending,'StaleReviewRequest');
 assert.equal(f.run("el('review-state').textContent"),'');
});
test('switching batch invalidates prior response even on returning to same ID',async()=>{
 const f=fixture(),pending=f.run("request('state',{review:'a'}).catch(e=>e.name)");
 // Empty selection still invokes the real change handler without issuing a new fetch.
 f.run("el('review-list').value='';el('review-list').onchange();el('review-list').value='a';");
 f.reply(200,{old:'snapshot'});assert.equal(await pending,'StaleReviewRequest');
});
test('current identity 401 still clears private view and credentials',async()=>{
 const f=fixture(),pending=f.run("request('state',{review:'a'}).catch(e=>e.message)");
 f.run("el('review-state').textContent='private';");f.reply(401,{error:'unauthorized'});
 assert.equal(await pending,'unauthorized');assert.equal(f.run("el('review-token').value"),'');
 assert.equal(f.run("el('review-state').textContent"),'');
});
test('valid current response continues normally',async()=>{
 const f=fixture(),pending=f.run("request('state',{review:'a'})");
 f.reply(200,{valid:true});assert.equal((await pending).valid,true);
});
