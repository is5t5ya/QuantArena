'use strict';
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const num=(v,n=2)=>Number.isFinite(v)?v.toLocaleString('zh-CN',{minimumFractionDigits:n,maximumFractionDigits:n}):'—';
const signed=(v,n=2)=>(v>0?'+':'')+num(v,n);
const pct=v=>Number.isFinite(v)?signed(v)+'%':'—';
const color=v=>v>0?'rise':v<0?'fall':'';
const move=q=>q?.prev?(q.price/q.prev-1)*100:null;
const amount=(v,unit)=>!Number.isFinite(v)?'—':(v>=1e8?num(v/1e8)+' 亿':v>=1e4?num(v/1e4)+' 万':num(v,0)+' ')+unit;
const set=(id,v,c)=>{const node=$(id);node.textContent=v;if(c!==undefined)node.className=c};
const choose=(id,attr,value)=>$(id).querySelectorAll('[data-'+attr+']').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset[attr]===value)));
const parts=list=>list.map(([k,v])=>'<span>'+esc(k)+'<b>'+esc(v)+'</b></span>').join('');
const signedHTML=(v,unit='')=>'<span class="'+color(v)+'">'+signed(v)+unit+'</span>';
const dateTime=t=>(t||'').replace('T',' ').slice(5,16);
let state=null,code=localStorage.getItem('aq.symbol')||'600036',mode=localStorage.getItem('aq.mode')||'day',
    book='agent',tab='plan',historyDay='',editing=false,chartData=null,chartKey='',chartSerial=0,
    stateSerial=0,pollTimer,lastChart=0,toastTimer,side='buy',orderCode='',orderKey='',stopPolling=false;
const graph=new MarketChart($('chart'),showPoint);
const arenaVisible=()=>!$('arena').hidden;
const usVisible=()=>!$('us').hidden;
const requestedView=()=>{
 const view=new URLSearchParams(location.search).get('view');
 return view==='workbench'?'workbench':view==='arena'||location.hash==='#arena'?'arena':'us';
};
const account=()=>state?.accounts[book];
const chartPeriod=()=>mode==='hour'?'hour':'standard';
const currentKey=()=>[code,historyDay,chartPeriod()].join('|');
const stock=()=>{
 const q=state?.quotes[code],view=!historyDay&&chartKey===currentKey()&&chartData?.quote;
 return view&&view.code===code&&(!q||view.asof>=q.asof)?view:q;
};
let chartTimer,requestKey='',chartError='';
const trading=()=>!historyDay&&['竞价时段','收盘集合竞价'].includes(state?.session);
const hist=()=>historyDay?'&date='+encodeURIComponent(historyDay):'';

async function api(url,data) {
 const res=await fetch('/api/'+url,{method:data?'POST':'GET',cache:'no-store',
    headers:data?{'Content-Type':'application/json','X-Local-App':'aq'}:{},body:data?JSON.stringify(data):null,
    signal:AbortSignal.timeout(24000)});
 const result=await res.json();
 if(!res.ok)throw Error(result.error||'请求失败');
 return result;
}
function notify(msg) {
 set('toast',msg);$('toast').hidden=false;
 clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,4000);
}
function warn(msg){$('notice').hidden=!msg;set('notice',msg||'')}
function errorText(e){return e.name==='TimeoutError'?'行情请求超时，请稍后刷新':e instanceof TypeError?'服务连接中断，显示内容暂未更新':e.message}
function showPoint(bar){
 if(!chartData)return;
 if(mode==='minute'){
   const line=chartData.intraday;
   const x=bar||line?.points?.at(-1);
   $('hover').innerHTML=x?parts([['时间',(x.date||line.date)+' '+x.time],['价格',num(x.price)],['均价',num(x.avg)],['分钟量',amount(x.volume,'股')]]):'';
 }else{
   const x=bar||graph.bars?.at(-1);
   $('hover').innerHTML=x?parts([['',mode==='hour'?x.date+' '+x.time:x.date],['开',num(x.open)],['高',num(x.high)],['低',num(x.low)],[x.provisional?'现':'收',num(x.close)],['量',amount(x.volume,'股')]]):'';
 }
}
function renderChart(){
 choose('modes','mode',mode);
 const minute=mode==='minute',hour=mode==='hour';
 for(const id of ['plus','minus','reset'])$(id).hidden=minute;
 set('basis',minute?'常规时段':'不复权','subtle');
 set('hint',minute?'悬停查看分钟数据':'滚轮缩放 · 拖动查看 · 双击复位');
 if(!state||!chartData||chartKey!==currentKey())return;
 const d=chartData,q=stock(),a=account();
 const holding=a.positions.find(p=>p.code===code);
 const fills=a.fills.filter(f=>f.code===code).map(f=>({...f,date:f.updated_at.slice(0,10),time:f.updated_at.slice(11,19)}));
 const bars=(hour?d.hourly:d.daily)||[], intr=d.intraday, last=bars.at(-1), date=minute?intr?.date:last?.date;
 graph.update({mode,daily:d.daily,hourly:d.hourly,intraday:intr,quote:q||{code},fills,period:mode==='month'?24:mode==='week'?48:hour?60:75,cost:holding?.cost||null});
 const ready=minute?intr?.points?.length:bars.length;
 $('loading').hidden=!!ready;
 set('loading',ready?'':(hour?(historyDay?'该日档案未保存 60 分钟 K 线':'暂无 60 分钟 K 线'):minute?'该日暂无分时数据':'暂无日线数据'));
 const source=(minute?intr?.source:last?.source)||q?.source||'';
 const notes=[source,hour?'60 分钟 · 不复权':minute?'常规时段分时':'不复权'];
 if(date)notes.push(hour?date+' '+last.time+(last.provisional?' 预计收线':' 收线'):date);
 if(!historyDay&&!d.active&&ready)set('basis','盘中约 5 秒更新','subtle');
 if(!historyDay&&d.active){
   const updating=d.live&&!chartError&&ready;
   set('basis',updating?'约 5 秒更新':chartError?'连接中断':'等待新行情','subtle '+(updating?'streaming':'delayed'));
   if(d.quote)notes.push('报价 '+d.quote.asof.slice(11));
   if(hour&&last?.sampled)notes.push('按已见报价暂估，等待小时源校正开盘价');
 }
 if(chartError)set('basis','连接中断','subtle delayed');
 notes.push(...d.warnings,chartError);
 if(date&&q&&date!==q.asof.slice(0,10))notes.push('图表和报价日期不同');
 set('origin',notes.filter(Boolean).join(' · '));
 showPoint(graph.bars[graph.cursor]??null);
}
async function loadChart(force=false){
 const key=currentKey();
 if($('workbench').hidden||!state||!code||requestKey===key||(!force&&document.hidden&&chartData&&chartKey===key))return;
 if(chartKey===key&&chartData&&!force&&(historyDay||
    (chartData.active===trading()&&Date.now()-lastChart<(trading()?9500:state.interval<=45?28000:240000)))){
   renderChart();return;
 }
 clearTimeout(chartTimer);
 requestKey=key;
 const id=++chartSerial;
 if(chartKey!==key||!chartData){
   chartData=null;chartKey=key;chartError='';set('loading','正在读取行情…');$('loading').hidden=false;set('hover','');set('origin','');
 }
 renderChart();
 try{
   const d=await api('chart?code='+encodeURIComponent(code)+'&period='+chartPeriod()+hist());
   if(id!==chartSerial||key!==currentKey())return;
   chartData=d;chartKey=key;chartError='';lastChart=Date.now();renderChart();
   if(d.active)renderStocks();
 }catch(e){
   if(id!==chartSerial||key!==currentKey())return;
   chartError=errorText(e);
   if(!chartData){set('loading',errorText(e));$('loading').hidden=false}
   if(chartData)renderChart();else set('origin',chartError);
 }finally{
   if(id===chartSerial){
     requestKey='';
     if(key===currentKey()&&!document.hidden&&!historyDay&&(chartData?.active??trading())){
       chartTimer=setTimeout(()=>{if(key===currentKey()&&!document.hidden)loadChart(true)},5000);
     }
   }
 }
}
function renderStocks(){
 const arr=state.watch;
 set('count',arr.length);set('edit',editing?'完成':'管理');set('change-label',editing?'移除':'涨跌幅');
 let up=0,down=0;
 $('stocks').innerHTML=arr.map(c=>{
   const q=c===code?stock():state.quotes[c],change=move(q);
   if(change>0)up++;if(change<0)down++;
   return '<button type="button" class="stock" data-symbol="'+esc(c)+'" aria-pressed="'+(code===c)+'"><span>'+esc(q?.name||'暂无报价')+'<small>'+esc(c)+'</small></span><span class="'+color(change)+'">'+num(q?.price)+'</span><span class="'+(editing?'rise':color(change))+'">'+(editing?'移除':pct(change))+'</span></button>';
 }).join('');
 const flat=arr.filter(c=>move(c===code?stock():state.quotes[c])===0).length;
 $('breadth').innerHTML='<span class="rise">上涨 '+up+'</span><span>平盘 '+flat+'</span><span class="fall">下跌 '+down+'</span>';
 const q=stock();
 set('name',q?.name||'暂无报价');set('code',code);
 set('price',num(q?.price),color(move(q)));set('change',q?signed(q.price-q.prev)+'  '+pct(move(q)):'',color(move(q)));
 const delayed=q&&trading()&&(Date.parse(state.now.replace(' ','T')+'+08:00')-Date.parse(q.asof.replace(' ','T')+'+08:00'))>60000;
 set('asof',q?(delayed?'报价延迟 · ':'')+'源更新 '+q.asof:'');
 $('quote-data').innerHTML=q?parts([['开盘',num(q.open)],['最高',num(q.high)],['最低',num(q.low)],['昨收',num(q.prev)],['成交量',amount(q.volume,'股')],['成交额',amount(q.amount,'元')]]):'';
}
function renderLedger(){
 const a=account();
 choose('books','account',book);
 set('total',num(a.total));set('today',signed(a.daily_pnl),color(a.daily_pnl));set('yield',pct(a.return_pct),color(a.return_pct));
 set('cash',num(a.available_cash));set('value',num(a.market_value));set('exposure',num(a.weight_pct,1)+'%');
 const waiting=a.orders.filter(o=>o.status==='pending').length;
 set('pending',waiting||'');
 const reserved=a.cash-a.available_cash;
 set('valuation',(a.stale?'持仓按最近报价估值 · ':'')+(reserved>.009?'委托预留 '+num(reserved)+' 元':'初始资金 100,000 元'));
 $('order').disabled=!!historyDay||!stock()||!state.updated;
 set('order',book==='agent'?'手动模拟委托':'模拟委托');
}
const stockLink=(c,n)=>'<button class="plain" data-show="'+esc(c)+'">'+esc(n)+'</button><small>'+esc(c)+'</small>';
function table(headers,rows,empty,foot=''){
 $('details').innerHTML=(rows.length?'<div class="table-wrap"><table><thead><tr>'+headers.map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr class="'+(code===r[0]?'current':'')+'">'+r.slice(1).map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':'<div class="empty">'+esc(empty)+'</div>')+(foot?'<p class="explain">'+esc(foot)+'</p>':'');
}
function renderDetails(){
 const a=account(),p=state.plan;
 choose('tabs','tab',tab);
 set('version',tab==='plan'?(p?'行情 '+p.date+' · 生成 '+p.created_at+' · '+p.version:'本地量价模型'):(book==='agent'?'Agent 模拟账户':'手动模拟账户'));
 if(tab==='plan'){
  const items=[...(p?.items||[])].sort((a,b)=>(b.score_bp??-999)-(a.score_bp??-999));
  const orders=state.accounts.agent.orders;
  table(['样本股','模型分值 / bp','计划前持股','目标股数','模拟动作','主要影响项','计划依据'],items.map(item=>{
   const dir=item.delta,drivers=item.drivers?.map(x=>x.name+' '+signed(x.bp,1)).join('  /  ')||'—';
   const order=orders.find(o=>o.id===item.order_id);
   const remark=item.blocked?'未受理 · '+item.blocked:item.reason;
   const action=dir?(dir>0?'买入 ':'卖出 ')+num(Math.abs(dir),0):(item.qty?'持有':'观望');
   return [item.code,stockLink(item.code,item.name),item.score_bp==null?'—':signedHTML(item.score_bp),num(item.qty,0),num(item.target,0),'<span class="'+color(dir)+'">'+action+'</span>'+(order?'<small>'+status(order.status)+'</small>':''),esc(drivers),esc(remark)]
  }),state.planning?'正核对历史价格并生成日终计划…':'尚无完整日终快照。服务运行期间收盘后检查行情。','本地岭回归 · 固定 8 只样本股，与自选独立。分值与影响项单位为基点，100 bp = 1 个百分点。计划与模拟成交分别记录。');
 }else if(tab==='equity'){
  renderEquity();
 }else if(tab==='positions'){
  table(['股票','持仓 / 可卖','持仓成本','最新价','市值','浮动盈亏','今日盈亏','源更新时间'],a.positions.map(p=>[p.code,stockLink(p.code,p.name),p.qty+' / '+p.available,num(p.cost,3),num(p.price),num(p.market_value),signedHTML(p.pnl),signedHTML(p.daily_pnl),esc(p.asof)]),'当前账户无持仓，待成交的委托尚未计入。');
 }else{
  const isOrders=tab==='orders';
  table([isOrders?'委托时间':'模拟成交时间','名称','方向','股数','成交价','费用','状态',isOrders?'说明':'行情时间'],(isOrders?a.orders:a.fills).map(o=>{
   const cancel=!historyDay&&book==='manual'&&o.status==='pending'?'<button class="plain" data-cancel="'+Number(o.id)+'">撤单</button> ':'';
   return [o.code,esc(isOrders?o.created_at:o.updated_at),stockLink(o.code,o.name),o.side==='buy'?'<span class="rise">买入</span>':'<span class="fall">卖出</span>',num(o.qty,0),num(o.price),o.price?num(o.fee):'—',status(o.status),cancel+esc(isOrders?o.reason:o.quote_asof)];
  }),isOrders?'当前账户尚无模拟委托。':'当前账户尚无模拟成交。');
 }
}
function status(s){return ({pending:'待成交',filled:'已成交',rejected:'已拒绝',cancelled:'已撤销'})[s]||'—'}
function renderEquity(){
 const points=state.curve?.[book]||[], area=$('details');
 if(!points.length){
    area.innerHTML='<div class="empty">该日尚无盘中记录。交易时段收到有效报价后开始绘制，离线时段留空。</div>';
    return;
 }
 area.innerHTML='<div id="curve-label"></div><canvas id="curve" aria-label="盘中盈亏曲线，单位元"></canvas><div class="explain">按北京时间每分钟保留最后一次估值，午间休市间隔折叠。行情中断时不填补缺失点。</div>';
 const canvas=$('curve'),w=canvas.clientWidth,h=canvas.clientHeight,dpr=window.devicePixelRatio||1;
 canvas.width=w*dpr;canvas.height=h*dpr;
 const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
 const minute=t=>{const hr=Number(t.slice(0,2));return hr*60+Number(t.slice(3,5))-570-(hr>=13?90:0)};
 const x=t=>70+minute(t)/240*(w-94);
 const top=Math.max(1,...points.map(p=>p.pnl)),bottom=Math.min(-1,...points.map(p=>p.pnl));
 const y=v=>12+(top-v)/(top-bottom)*(h-42);
 function paint(selected){
   const p=points[selected];
   set('curve-label',state.curve_day+'  '+p.time+'   ·   当日盈亏 '+signed(p.pnl)+' 元   ·   总资产 '+num(p.total)+' 元');
   ctx.clearRect(0,0,w,h);ctx.lineWidth=1;ctx.font='12px Arial';ctx.fillStyle='#65758c';ctx.textAlign='right';
   for(let j=0;j<=4;j++){
     const v=top-(top-bottom)*j/4,py=y(v);
     ctx.fillText(num(v,2),65,py+4);
     ctx.strokeStyle='#e4eaf1';ctx.beginPath();ctx.moveTo(70,py);ctx.lineTo(w-24,py);ctx.stroke()
   }
   ctx.textAlign='center';
   for(const time of (w<490?['09:30','11:30','15:00']:['09:30','10:30','11:30','14:00','15:00'])){
     ctx.fillText(time==='11:30'?'11:30 / 13:00':time,x(time),h-7)
   }
   ctx.strokeStyle='#a4b3c9';ctx.setLineDash([3,4]);ctx.beginPath();ctx.moveTo(70,y(0));ctx.lineTo(w-24,y(0));ctx.stroke();ctx.setLineDash([]);
   ctx.strokeStyle=ctx.fillStyle='#225dcc';ctx.lineWidth=2;
   points.forEach((v,i)=>{
     const prev=points[i-1],xx=x(v.time),yy=y(v.pnl);
     if(prev&&minute(v.time)-minute(prev.time)===1){ctx.beginPath();ctx.moveTo(x(prev.time),y(prev.pnl));ctx.lineTo(xx,yy);ctx.stroke()}
     ctx.beginPath();ctx.arc(xx,yy,i===selected?4:1.25,0,2*Math.PI);ctx.fill()
   });
 }
 canvas.onpointermove=e=>{
   let i=0;
   for(let j=1;j<points.length;j++)if(Math.abs(x(points[j].time)-e.offsetX)<Math.abs(x(points[i].time)-e.offsetX))i=j;
   paint(i)
 };
 canvas.onpointerleave=()=>paint(points.length-1);paint(points.length-1)
}
window.addEventListener('resize',()=>{if(!arenaVisible()&&tab==='equity'&&state)renderEquity()});
function select(c){
 if(!state)return;
 code=c;editing=false;
 if(!historyDay)localStorage.setItem('aq.symbol',code);
 renderStocks();renderLedger();renderDetails();loadChart();
}
function paint(){
 if(usVisible())return;
 const archived=!!historyDay;
 const dates=state.dates;
 $('history').innerHTML='<option value="">最新行情</option>'+dates.map(d=>'<option value="'+esc(d)+'">'+esc(d)+' 归档</option>').join('');
 $('history').value=historyDay;
 if(!state.quotes[code]&&!state.watch.includes(code))code=state.watch[0];
 set('session',archived?'日终回放':arenaVisible()?'研究视图':state.session,'status'+(!archived&&!arenaVisible()&&state.session==='竞价时段'?' live':''));
 $('add').hidden=$('edit').hidden=archived;
 set('refresh',archived?'退出回放':'刷新');
 if(arenaVisible()){
   Arena.sync(historyDay,dates[0]);
   return;
 }
 warn(archived?'只读档案 · 行情所属日 '+historyDay+'，快照生成时间 '+state.now+'。':state.warning);
 set('update',archived?'日终档案 · 仅供回放':'账户行情 '+(state.updated||'等待连接')+' · '+(state.interval<60?state.interval+' 秒':num(state.interval/60,0)+' 分钟')+'轮询');
 renderStocks();renderLedger();renderDetails();loadChart();
}
async function poll(force=false){
 if(usVisible())return;
 const id=++stateSerial;
 clearTimeout(pollTimer);
 if(force)$('refresh').disabled=true;
 try{
  const next=force?await api('refresh',{}):await api('state?view=cn'+hist());
  if(id!==stateSerial)return;
  state=next;paint();
 }catch(e){if(id===stateSerial){warn(errorText(e));set('session','连接异常','status');$('order').disabled=true}}
 finally{
   if(id===stateSerial){
    $('refresh').disabled=false;
    if(!historyDay&&!stopPolling)pollTimer=setTimeout(()=>poll(),!state||state.planning||!state.updated?2500:Math.min(15000,state.interval*1000));
   }
 }
}
function viewDay(date){
 historyDay=date;editing=false;
 if(arenaVisible())Arena.open(date,code);
 poll();
}
function showView(view){
 const arena=view==='arena',us=view==='us',leavingUS=usVisible();
 if((arena||us)&&$('ticket').open)$('ticket').close();
 $('workbench').hidden=arena||us;$('arena').hidden=!arena;$('us').hidden=!us;
 $('history').hidden=us;
 document.querySelector('.brand .badge').textContent=us?'美元模拟':'A 股模拟';
 choose('view-switch','view',view);
 const title=us?'美股研究':arena?'Agent 竞技场':'量化工作台';
 document.title=title+' · '+document.querySelector('.brand h1').textContent;
 clearTimeout(chartTimer);chartSerial++;requestKey='';
 UsMarket.close();
 if(us){
   clearTimeout(pollTimer);stateSerial++;
   $('refresh').disabled=false;set('refresh','刷新');set('session','美东时间','status');
   Arena.close();UsMarket.load();return;
 }
 if(arena)Arena.open(historyDay,code);
 else Arena.close();
 if(state)paint();
 if(leavingUS)poll();
}
$('view-switch').onclick=e=>{
 const view=e.target.closest('button')?.dataset.view;
 if(!view||!$(view).hidden)return;
 const url=new URL(location.href);
 if(view!=='us')url.searchParams.set('view',view);
 else url.searchParams.delete('view');
 url.hash='';
 history.pushState(null,'',url);
 showView(view);
};
window.addEventListener('popstate',()=>showView(requestedView()));
$('refresh').onclick=()=>{
 if(usVisible())return UsMarket.load();
 if(historyDay||arenaVisible())viewDay('');
 else{lastChart=0;poll(true)}
};
$('history').onchange=e=>viewDay(e.target.value);
$('modes').onclick=e=>{const m=e.target.dataset.mode;if(!m)return;mode=m;localStorage.setItem('aq.mode',mode);renderChart();loadChart()};
$('books').onclick=e=>{const b=e.target.dataset.account;if(!b||!state)return;book=b;tab=book==='agent'?'plan':'orders';renderLedger();renderDetails();renderChart()};
$('tabs').onclick=e=>{const t=e.target.closest('button')?.dataset.tab;if(!t||!state)return;tab=t;renderDetails()};
$('plus').onclick=()=>graph.zoom(1);$('minus').onclick=()=>graph.zoom(-1);$('reset').onclick=()=>graph.reset();
$('edit').onclick=()=>{if(state&&!historyDay){editing=!editing;renderStocks()}};
$('stocks').onclick=async e=>{
 const c=e.target.closest('button')?.dataset.symbol;if(!c)return;
 if(!editing)return select(c);
 try{const res=await api('watch/remove',{code:c});if(code===c)code=res.watch[0];await poll();notify('已移出自选。持仓与 Agent 样本池不变。')}catch(err){notify(errorText(err))}
};
$('add').onsubmit=async e=>{
 e.preventDefault();
 if(historyDay)return;
 const c=$('symbol').value.trim(),btn=$('add').querySelector('button');btn.disabled=true;
 try{await api('watch/add',{code:c});$('symbol').value='';await poll();select(c);notify('已加入自选')}
 catch(err){notify(errorText(err))}finally{btn.disabled=false}
};
$('details').onclick=async e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.show){
  if(!state.quotes[b.dataset.show]){notify('请先将代码加入自选');return}
  select(b.dataset.show);return;
 }
 if(b.dataset.cancel&&!historyDay){
   b.disabled=true;
   try{await api('manual/cancel',{id:Number(b.dataset.cancel)});notify('已撤销模拟委托');await poll()}
   catch(err){notify(errorText(err));b.disabled=false}
 }
};
$('help').onclick=()=>$('about').showModal();
document.querySelectorAll('dialog .close').forEach(el=>el.onclick=()=>el.closest('dialog').close());
function estimate(){
 const q=state.quotes[orderCode],qty=Number($('qty').value),a=state.accounts.manual;
 const held=a.positions.find(p=>p.code===orderCode);
 const estimated=q.price*qty;
 set('estimate','参考金额 '+num(estimated)+' 元 · 示例费用 '+num(estimated*.0005)+' 元');
 $('ticket-stock').innerHTML='<strong>'+esc(q.name)+' '+esc(orderCode)+' · '+num(q.price)+'</strong><span>可用 '+num(a.available_cash)+' 元 / 持股 '+(held?.qty||0)+'</span>';
 choose('sides','side',side);set('ticket-err','');
}
$('order').onclick=()=>{
 if($('workbench').hidden||historyDay||!stock())return;
 orderCode=code;orderKey=crypto.randomUUID();side='buy';$('qty').value=100;estimate();$('ticket').showModal()
};
$('qty').oninput=estimate;
$('sides').onclick=e=>{if(e.target.dataset.side){side=e.target.dataset.side;estimate()}};
$('ticketform').onsubmit=async e=>{
 e.preventDefault();if($('workbench').hidden||historyDay)return;
 $('submit-order').disabled=true;
 try{
  const o=await api('manual/order',{side,code:orderCode,qty:Number($('qty').value),request_id:orderKey});
  $('ticket').close();book='manual';tab='orders';await poll();notify('手动模拟 · '+status(o.status)+' · '+o.reason);
 }catch(err){set('ticket-err',errorText(err))}finally{$('submit-order').disabled=false}
};
document.addEventListener('visibilitychange',()=>{
 clearTimeout(chartTimer);
 if(!document.hidden&&!historyDay){lastChart=0;poll()}
});
if(requestedView()!=='workbench')showView(requestedView());
poll();
