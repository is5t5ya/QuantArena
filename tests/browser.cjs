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
  await page.goto(url+'?view=workbench');
  await page.locator('#loading').waitFor({state:'hidden'});
  assert.equal(await page.locator('.brand h1').innerText(),'QuantRivals');
  assert.equal(await page.title(),'量化工作台 · QuantRivals');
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
  if(isolated){
   const fixture=async()=> (await page.request.get(url+'api/fixture')).json();
   assert.equal((await fixture()).fixture,true);
   const live=[],archived=[];
   const hourRoute=u=>u.pathname==='/api/chart'&&u.searchParams.get('period')==='hour';
   await page.route(hourRoute,async route=>{
    const requestURL=new URL(route.request().url());
    const called=Date.now();
    const response=await route.fetch();
    const data=await response.json();
    if(requestURL.searchParams.has('date')){
     archived.push({day:requestURL.searchParams.get('date'),data});
    }else{
     // 行情源返回同一时段的更新，保留原时标，并同步这一根的最高价和报价。
     const tail=data.hourly?.at(-1);
     if(live.length&&tail){
      tail.close=Number((tail.close+.11).toFixed(2));
      tail.high=Math.max(tail.high,tail.close);
      if(data.quote)Object.assign(data.quote,{price:tail.close,high:tail.high});
     }
     live.push({called,data});
    }
    await route.fulfill({response,json:data});
   });
   await click('[data-mode="hour"]');
   const stamp='2026-12-14 10:30';
   await page.locator('#hover').filter({hasText:stamp}).waitFor();
   assert.match(await txt('origin'),/60\s*分钟/);
   assert.match(await txt('basis'),/5\s*秒/);
   const first=live[0].data;
   assert.ok(first.active&&first.live);
   const tail=first.hourly.at(-1);
   assert.equal(tail.date+' '+tail.time,stamp);
   assert.ok((await txt('hover')).includes(tail.close.toFixed(2)));
   const nextPrice=(tail.close+.11).toFixed(2);
   // 不点击刷新，等待约 5 秒轮询主动带来新价格。
   await page.waitForFunction(price=>document.getElementById('hover').textContent.includes(price),
                              nextPrice,{timeout:9500});
   const elapsed=live[1].called-live[0].called;
   assert.ok(elapsed>=3500&&elapsed<=9000,'60 分钟 K 轮询间隔 '+elapsed+' ms');
   assert.ok((await txt('hover')).includes(stamp));
   const chartBars=await page.evaluate(()=>graph.bars.map(b=>[b.date+' '+b.time,b.close]));
   assert.equal(chartBars.length,first.hourly.length);
   assert.deepEqual(chartBars.filter(([key])=>key===stamp),[[stamp,Number(nextPrice)]]);
   console.log('hourly',stamp,tail.close,'->',nextPrice,elapsed+' ms');
   await screen('hourly');
   for(const width of [390,320]){
    await page.setViewportSize({width,height:850});
    await page.waitForFunction(w=>document.documentElement.scrollWidth===w,width);
    assert.ok((await graph.boundingBox()).width>200);
    assert.ok((await txt('hover')).includes(stamp));
    if(width===390)await screen('hourly-mobile');
   }
   await page.setViewportSize({width:1440,height:1000});
   const beforeArchive=live.length, feedReads=(await fixture()).hour_reads;
   await page.locator('#history').selectOption({index:1});
   await page.waitForFunction(()=>document.getElementById('order').disabled);
   await page.locator('#loading').filter({hasText:/缺|未|无|没有/}).waitFor();
   assert.match((await txt('loading'))+' '+(await txt('origin')),/60\s*分钟|小时/);
   assert.equal(archived[0].day,'2026-12-11');
   assert.equal(archived[0].data.hourly?.length||0,0);
   assert.doesNotMatch(await txt('hover'),/2026-12-14/);
   await page.waitForTimeout(5500);
   assert.equal(live.length,beforeArchive,'回放期间禁止读取当日小时 K');
   assert.equal((await fixture()).hour_reads,feedReads,'缺失归档不能回源取数');
   await click('[data-mode="day"]');
   assert.equal((await page.request.post(url+'api/fixture/lunch')).status(),200);
   await click('#refresh');
   await page.waitForFunction(()=>!document.getElementById('order').disabled);
   await page.unroute(hourRoute);
  }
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
  if(isolated){
    await page.setViewportSize({width:1440,height:1000});
    await page.locator('#toast').waitFor({state:'hidden'});
    await click('[data-view="arena"]');
    await page.locator('#arena-content').waitFor();
    assert.equal(await page.title(),'Agent 竞技场 · QuantRivals');
    assert.equal(await page.locator('#arena-scores tr').count(),4);
    assert.equal(await page.locator('#arena-forward tbody tr').count(),4);
    assert.equal(await page.locator('#arena-match tbody tr').count(),2);
    assert.match(await txt('arena-execution'),/日线/);
    assert.match(await txt('arena-metrics'),/日线不足/);
    assert.equal(await page.locator('#arena-symbol option').count(),8);
    await page.locator('#arena-symbol').selectOption('000001');
    await click('[data-round="cross"]');
    assert.match(await txt('arena-duel'),/质疑/);
    await page.locator('#arena-curve').press('Home');
    await screen('arena');
    await page.locator('#history').selectOption({index:1});
    await page.locator('#arena-scope').filter({hasText:'只读档案'}).waitFor();
    assert.equal(await page.locator('#arena-forward tbody tr').count(),4);
    for(const width of [900,390,320]){
      await page.setViewportSize({width,height:840});
      await page.waitForFunction(w=>document.documentElement.scrollWidth===w,width);
      if(width===390)await screen('arena-mobile');
    }
    await click('#refresh');
    await page.locator('#arena-scope').filter({hasText:'只读档案'}).waitFor({state:'hidden'});
    await click('[data-view="us"]');
    await page.locator('#us-name').filter({hasText:'AAPL'}).waitFor();
    assert.equal(await page.title(),'美股研究 · QuantRivals');
    assert.equal(new URL(page.url()).search,'');
    await page.locator('#us-details h3').filter({hasText:'AAPL'}).waitFor();
    assert.equal(await page.locator('#us-symbols button').count(),14);
    assert.equal(await page.locator('#us-book option').count(),5);
    assert.match(await txt('us-figures'),/100,000/);
    await click('#us-missed');
    assert.match(await txt('us-details'),/AAPL 买入 7 股/);
    assert.match(await txt('us-details'),/未成交/);
    await page.locator('#us-book').selectOption('SPY');
    assert.equal(await page.locator('#us-missed').isVisible(),false);
    await click('#us-tabs button[data-section="orders"]');
    assert.match(await txt('us-details'),/等待开盘/);
    await click('#us-tabs button[data-section="live"]');
    assert.match(await txt('us-details'),/首个交易日/);
    await click('#us-tabs button[data-section="history"]');
    const equity=page.locator('#us-returns');
    await equity.focus();const lastLegend=await txt('us-legend');
    await equity.press('ArrowLeft');
    assert.notEqual(lastLegend,await txt('us-legend'));
    assert.match(await txt('us-details'),/样本外预测/);
    for(const width of [320,390,820,1024,1440]){
      await page.setViewportSize({width,height:980});
      await page.waitForFunction(w=>document.documentElement.scrollWidth===w,width);
    }
    await screen('us-research');
    await click('#us-tabs button[data-section="plan"]');
    await page.locator('#us-book').selectOption('rivals');
    await page.evaluate(()=>{window.scrollTo(0,0);document.activeElement.blur()});
    await page.mouse.move(1,1);
    await page.waitForFunction(()=>document.querySelector('#us-chart canvas').clientWidth>700);
    if(out)await page.screenshot({path:path.join(out,'us-overview.png')});
    await click('[data-ticker="SPY"]');
    await page.locator('#us-details').filter({hasText:'基准账户'}).waitFor();
    await page.setViewportSize({width:320,height:840});
    await click('[data-ticker="NVDA"]');
    await click('[data-period="hour"]');
    await page.locator('#us-asof').filter({hasText:'16:00'}).waitFor();
    assert.match(await txt('us-origin'),/日线估值/);
    assert.match(await txt('us-name'),/NVDA/);
    assert.match(await txt('us-details'),/NVDA/);
    await screen('us-mobile');
    assert.equal(await page.locator('#history').isVisible(),false);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),320);
    // 在只读浏览器副本中模拟部分成交，图表和开盘核算使用不同的价格。
    await page.route('**/api/us/research',async route=>{
      const response=await route.fetch();
      const data=await response.json();
      data.live.fills.rivals=[
        {code:'NVDA',day:data.clock.last,side:'buy',price:60.12,qty:9,filled:7,fee:.21,
         source:'合成开盘源',reason:'余量取消'},
        {code:'AAPL',day:data.clock.last,side:'buy',price:42,qty:4,filled:0,fee:0,
         source:'合成开盘源',reason:'现金不足'}
      ];
      await route.fulfill({response,json:data});
    });
    await click('[data-period="day"]');
    await click('#refresh');
    await page.locator('#us-hover').filter({hasText:'模拟买入'}).waitFor();
    assert.match(await txt('us-hover'),/7 股 × \$60\.12 · 合成开盘源/);
    assert.match(await txt('us-hover'),/图表开盘/);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),320);
    await click('#us-tabs button[data-section="orders"]');
    assert.match(await txt('us-details'),/合成开盘源 · 余量取消/);
    await page.locator('#us-book').selectOption('SPY');
    assert.doesNotMatch(await txt('us-hover'),/模拟买入/);
    await page.locator('#us-book').selectOption('rivals');
    await click('[data-ticker="AAPL"]');
    await page.locator('#us-name').filter({hasText:'AAPL'}).waitFor();
    assert.doesNotMatch(await txt('us-hover'),/模拟买入/);
    await page.goBack();
    await page.locator('#arena-content').waitFor();
    await click('[data-view="workbench"]');
    await page.locator('#chart canvas').waitFor();
    assert.equal(await page.title(),'量化工作台 · QuantRivals');
    await click('[data-view="us"]');
    await click('#us .lab-entry');
    await page.locator('#status').filter({hasText:'本机还没有 V2 实验报告'}).waitFor();
    assert.equal(await page.locator('#workspace').isVisible(),false);
    const labResponse=await page.request.get(url+'api/us/v2');
    assert.deepEqual(await labResponse.json(),{report:null});
    await click('header .lab-entry');
    await page.locator('#us').waitFor({state:'visible'});
  }
  assert.deepEqual(errors,[]); console.log('browser tests passed');
 } finally {await br.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
