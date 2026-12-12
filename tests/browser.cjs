// Optional browser smoke test. Trading operations are restricted to the isolated fixture.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const isolated=process.argv[2]==='fixture';
const out=process.env.AQ_TEST_OUTPUT;
const url=isolated?'http://127.0.0.1:18787/':'http://127.0.0.1:8787/';
(async()=>{
 const br=await chromium.launch({headless:true,channel:'chrome',args:['--disable-background-networking']});
 try{
  const page=await br.newPage({viewport:{width:1440,height:1000}});
  page.setDefaultTimeout(10000);
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(url);
  await page.locator('#loading').waitFor({state:'hidden'});
  async function screen(name){
   if(out){fs.mkdirSync(out,{recursive:true});await page.screenshot({path:path.join(out,name+'.png'),fullPage:true})}
  }
  const txt=id=>page.locator('#'+id).innerText();
  const click=async s=>page.locator(s).click();
  console.log('initial',await txt('name'),await txt('origin'),await txt('hover'));
  assert.equal(await page.locator('#stocks button').count(),8);
  await screen('desktop');
  const graph=page.locator('#chart canvas');
  await graph.hover({position:{x:155,y:140}});
  await page.mouse.wheel(0,-100);
  await click('#reset');
  await click('[data-tab="equity"]');
  if(isolated) {
   assert.match(await txt('curve-label'),/09:36/);
   await page.locator('#curve').hover({position:{x:70,y:90}});
   assert.match(await txt('curve-label'),/09:30/);
  }
  await click('[data-tab="plan"]');
  await click('[data-mode="minute"]');
  await page.waitForTimeout(150);
  console.log('intraday',await txt('hover'));
  assert.match(await txt('hover'),/分钟量/);
  await screen('intraday');
  await click('[data-mode="week"]');await click('[data-mode="month"]');await click('[data-mode="day"]');
  await click('[data-symbol="000001"]');
  await page.locator('#loading').waitFor({state:'hidden'});
  assert.equal(await txt('code'),'000001');
  await click('[data-account="manual"]');
  await click('#order');
  await page.locator('#qty').fill('100');
  if(isolated) {
   assert.equal((await page.request.get(url+'api/fixture')).status(),200);
   await click('#submit-order');
   await page.locator('[data-cancel]').first().waitFor();
   await click('[data-cancel]');
   await page.getByText('已撤销',{exact:true}).first().waitFor();
   await page.locator('#symbol').fill('600001');await click('#add button');
   await page.locator('[data-symbol="600001"]').waitFor();
   await click('#edit');await click('[data-symbol="600001"]');
   await page.locator('[data-symbol="600001"]').waitFor({state:'detached'});
  }else await click('#ticket .close');
  await click('[data-account="agent"]');
  await page.locator('#history').selectOption({index:1});
  await page.waitForFunction(()=>document.getElementById('order').disabled);
  assert.match(await txt('notice'),/只读档案/);
  await click('#refresh');
  await page.waitForFunction(()=>!document.getElementById('order').disabled);
  for(const width of [1100,900,760,390,320]){
   await page.setViewportSize({width,height:850});await page.waitForTimeout(80);
   const actual=await page.evaluate(()=>document.documentElement.scrollWidth);
   console.log('layout',width,actual);
   if(width===390)await screen('mobile');
   assert.equal(actual,width);
  }
  assert.deepEqual(errors,[]); console.log('browser tests passed');
 } finally {await br.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
