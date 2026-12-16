// 美股图表和账户分别拉取。页面切换和手动刷新不会触发成交。
const UsMarket = (() => {
  const el = key => document.getElementById('us-' + key);
  let ticker = 'AAPL', mode = 'day', chart, timer, serial = 0, displayed = '';
  let report, latestChart, reportTimer, account = 'rivals', section = 'plan', epoch = 0;
  const active = () => !document.getElementById('us').hidden;

  function point(bar) {
    const b = bar || chart.bars.at(-1);
    if (!b || !displayed) return;
    el('hover').innerHTML = parts([
      ['', b.date + (b.time ? ' ' + b.time : '')], [b.fills.length ? '图表开盘' : '开',num(b.open)], ['高',num(b.high)],
      ['低',num(b.low)], [b.provisional ? '暂估' : '收',num(b.close)], ['量',amount(b.volume,'股')],
      ...b.fills.map(f=>[f.side === 'buy' ? '模拟买入' : '模拟卖出',
        num(f.qty,0)+' 股 × $'+num(f.price)+' · '+f.source])
    ]);
  }

  function close() {
    clearTimeout(timer);
    clearTimeout(reportTimer);
    epoch++;
    serial++;
  }

  function plot(d) {
    const fills = (report?.live?.fills[account] || []).filter(x=>x.filled).map(x=>({
      ...x, currency:'USD', date:x.day, time:'09:30', qty:x.filled
    }));
    chart.update({mode,daily:d.daily,hourly:d.hourly,quote:d.quote,fills,period:mode==='hour' ? 60 : 90});
    point(chart.bars[chart.cursor]);
  }

  function render() {
    if (report) USReport.show(report,account,ticker,section);
    if (displayed === ticker+mode && latestChart) plot(latestChart);
  }

  async function research(id) {
    try {
      const data = await api('us/research');
      if (id !== epoch) return;
      report = data;
      render();
    } catch (e) {
      if (id !== epoch) return;
      el('notice').hidden = false;
      el('notice').textContent = errorText(e)+' · 美元账户暂未更新';
    } finally {
      if (id === epoch && active() && !document.hidden) {
        const waiting = report?.awaiting?.length || (report?.history && !report.message);
        reportTimer = setTimeout(()=>research(id),waiting ? 60000 : 4000);
      }
    }
  }

  function load() {
    close();
    if (!active() || document.hidden) return;
    research(epoch);
    loadChart();
  }

  async function loadChart() {
    clearTimeout(timer);
    serial++;
    if (!active() || document.hidden) return;
    if (!chart) chart = new MarketChart(el('chart'),point,num);
    const key = ticker + mode, token = serial;
    choose('us-symbols','ticker',ticker);
    choose('us-modes','period',mode);
    if (displayed !== key) {
      displayed = '';
      for (const s of ['name','price','change','origin','asof','hover']) el(s).textContent = '';
      el('loading').hidden = false;
      el('loading').textContent = '正在读取 ' + ticker + '…';
    }
    try {
      const d = await api('us/chart?code=' + ticker + '&period=' + mode);
      if (token !== serial) return;
      const hour = mode === 'hour', rows = hour ? d.hourly : d.daily;
      if (d.code !== ticker || !rows?.length) throw Error('未收到对应的美股行情');
      const b = rows.at(-1), change = move(d.quote);
      set('us-name',d.name + ' · ' + ticker);
      set('us-price','$' + num(b.close),color(change));
      set('us-change',(hour ? '较上一根 ' : '较前收盘 ') + pct(change),color(change));
      const label = b.provisional ? (hour ? '暂估 · 本根收线时间 ' : '未收线 · 暂估 ') :
        (hour ? '小时线末价 · ' : '日线收盘 · ');
      set('us-asof',label + d.asof + ' 美东');
      const notes = [d.source, ...d.warnings];
      if (hour) notes.push('小时线末价可能与日线收盘价不同，账户日终按日线估值。');
      set('us-origin',notes.join(' · '));
      displayed = key;
      latestChart = d;
      plot(d);
      el('loading').hidden = true;
    } catch (error) {
      if (token !== serial) return;
      const msg = errorText(error);
      if (displayed === key) set('us-origin',msg + ' · 正在展示旧行情');
      else el('loading').textContent = msg;
    } finally {
      if (token === serial && active() && !document.hidden) timer = setTimeout(loadChart,60000);
    }
  }

  el('symbols').onclick = e => {
    const button = e.target.closest('[data-ticker]');
    if (button) { ticker = button.dataset.ticker; render(); loadChart(); }
  };
  el('book').onchange = e => { account=e.target.value; render(); };
  el('missed').onclick = () => {
    section='orders';
    render();
    el('expired')?.scrollIntoView({block:'center'});
  };
  el('tabs').onclick = e => {
    if (e.target.dataset.section) { section=e.target.dataset.section; render(); }
  };
  el('details').onclick = e => {
    const target = e.target.closest('[data-jump]');
    if (!target) return;
    ticker = target.dataset.jump;
    section = 'plan';
    render(); loadChart();
    el('symbols').querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'center'});
  };
  el('modes').onclick = e => {
    if (e.target.dataset.period) { mode = e.target.dataset.period; loadChart(); }
  };
  el('plus').onclick = () => chart?.zoom(1);
  el('minus').onclick = () => chart?.zoom(-1);
  el('reset').onclick = () => chart?.reset();
  document.addEventListener('visibilitychange',() => {
    if (active()) document.hidden ? close() : load();
  });
  return {load,close};
})();

const USReport = (() => {
  const el = key => document.getElementById('us-'+key);
  const usd = n => Number.isFinite(n) ? '$'+num(n) : '—';
  const change = n => `<span class="${color(n)}">${pct(n)}</span>`;
  const stamp = s => s ? new Date(s).toLocaleString('sv-SE',{timeZone:'America/New_York'}).slice(0,16) : '—';
  const link = (url,label) => /^https:\/\/[^\s]+$/i.test(url) ?
    `<a target="_blank" rel="noopener noreferrer" href="${esc(url)}">${esc(label)} ↗</a>` : esc(label);
  const jump = k => `<button class="plain" data-jump="${esc(k)}">${esc(k)}</button>`;
  const muted = text => `<p class="explain">${esc(text)}</p>`;
  function table(head, rows, fallback='暂无记录') {
    if (!rows.length) return `<p class="empty">${esc(fallback)}</p>`;
    return `<div class="table-wrap"><table><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead>`+
      `<tbody>${rows.map(r=>'<tr>'+r.map(x=>`<td>${x}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`;
  }
  function planText(live,account) {
    if (!live?.plan) return '等待下一次收盘';
    if (live.status==='executed') return '开盘核算完成';
    if (live.status==='expired') return '委托已过期';
    const n = live.plan.orders[account].length;
    const bjt = live.plan.open_bjt ? ' / '+live.plan.open_bjt.slice(11)+' 北京' : '';
    return n ? `待执行 ${n} 笔 · ${live.plan.execute_on.slice(5)} 09:30 美东${bjt}` : '计划已冻结 · 无需调仓';
  }
  function summary(d,account,k) {
    const l = d.live, a = l?.accounts[account], plan = l?.plan;
    const note = [d.warning,d.message].filter(Boolean);
    if (l && l.marked!==d.clock.last) note.push('收盘资料尚未齐全，保留上一交易日的记录');
    if (d.clock.phase==='交易中' && l && l.stamp.slice(0,10)!==d.clock.day) note.push('还未收到本次开盘有效快照');
    el('notice').hidden = !note.length;
    set('us-notice', note.join(' · '));
    set('session',`${d.clock.phase} · ${d.now.slice(11,16)} 美东`,'status'+(d.clock.phase==='交易中'?' live':''));
    if (el('book').options.length !== Object.keys(d.methods).length) {
      el('book').innerHTML = Object.entries(d.methods).map(([m,name])=>`<option value="${esc(m)}">${esc(name)}</option>`).join('');
    }
    el('book').value=account;
    set('us-status',planText(l,account));
    const latest = d.missed?.[0];
    const expired = latest?.orders[account];
    el('missed').hidden = !latest || expired?.length===0 || latest.day < l.last_checked;
    if (!el('missed').hidden) {
      const count = expired ? expired.length+' 笔' : '委托';
      set('us-missed',latest.day+' 开盘未完成核验，'+count+'已过期 · 查看记录 →');
    }
    set('us-time', l ? `估值 ${l.stamp.slice(0,16)} 美东 · ${l.origin}` : '等待首份有效估值');
    const figures = [
      ['总资产（美元）',usd(a?.total)],['当日盈亏',a?signed(a.daily):'—',a?.daily],
      ['累计收益率',pct(a?.net_pct),a?.net_pct],['已结算现金',usd(a?.cash)],
      ['待结算款',usd(a?.unsettled)],['持仓市值',usd(a?.value)]
    ];
    el('figures').innerHTML = figures.map(([name,text,v])=>
      `<div><span>${name}</span><strong class="${color(v)}">${text}</strong></div>`).join('');
    set('us-count',`${Object.keys(d.sectors).length} 股 · 2 ETF`);
    const list = el('symbols');
    const old = list.querySelector(':focus')?.dataset.ticker;
    const buttons = Object.entries(d.names).map(([code,name])=>{
      const target = plan?.targets[account][code] || 0;
      return `<button class="stock" data-ticker="${esc(code)}" title="${esc(name)}" aria-pressed="${code===k}">`+
        `<span>${esc(code)}<small>${esc(d.sectors[code] || '基准 ETF')}</small></span>`+
        `<span>${num(l?.prices[code])}</span><span class="${target?'us-size':''}">${target?num(target,0):'—'}</span></button>`;
    }).join('');
    if (list.dataset.revision!==[account,l?.stamp,plan?.day].join('/')) {
      const [x,y]=[list.scrollLeft,list.scrollTop];
      list.innerHTML=buttons;
      list.scrollLeft=x; list.scrollTop=y;
      list.dataset.revision=[account,l?.stamp,plan?.day].join('/');
      if (old) list.querySelector(`[data-ticker="${old}"]`)?.focus({preventScroll:true});
    }
    choose('us-symbols','ticker',k);
  }
  function opinion(d,k,account) {
    const p=d.live?.plan;
    if (!p) return muted('还没有可用的盘前决策。完成行情核对后，新计划只在开盘前生成。');
    const s=p.scores[k], review=p.reviews[k];
    if (!s) return `<h3>${esc(d.names[k])} · ${esc(k)}</h3>`+
      muted('只在对应的美元基准账户中买入并持有，不参加选股或多空票决。');
    const f=p.evidence.assets[k].finance, n=p.evidence.assets[k].news, m=p.evidence.macro;
    const value=x=>num(x/1e8)+' 亿美元';
    const fText=f.missing ? '暂无可比季度，未计票' :
      `${f.period} 单季净利润 ${value(f.value)}，去年同期 ${value(f.prior)}`+
      (f.change_pct===null?'':`，同比 ${pct(f.change_pct)}`);
    const nText=n.missing ? '近 72 小时没有可核对的相关标题，未计票' :
      `近 72 小时 ${n.items.length} 条相关标题 · `+({1:'偏正面','-1':'偏负面',0:'中性'}[n.vote]);
    const mText=m.missing ? '暂无有效利率，未计票' :
      `${m.day} 美债 10 年期 ${num(m.long)}%，2 年期 ${num(m.short)}%，10 年期近 20 期变化 ${signed(m.delta_bp,1)} bp`;
    const header=(label,obj)=>obj.missing ? label : link(obj.url,label);
    return `<div class="row between us-decision"><div class="row"><h3>${esc(k)} · ${esc(s.name)}</h3>`+
      `<span class="badge">${esc(review.reason)}</span></div><b>评议目标 ${review.target} 股 · 纯量价 ${p.targets.ridge[k]||0} 股</b></div>`+
      (account==='rivals'?'':muted('此处展示多空评议账户的决策。上方估值和“委托与持仓”对应所选账户。'))+
      `<div class="us-opinions"><div><b>看多依据</b>${esc(review.bull.join(' · ')||'没有正向依据')}</div>`+
      `<div><b>反方质疑</b>${esc(review.bear.join(' · ')||'未触发反向信号')}</div>`+
      `<div><b>风险裁决</b>${esc(review.verdict)}${review.missing.length?' · 缺少'+esc(review.missing.join('、')):''}</div></div>`+
      `<div class="us-sources"><div><b>量价模型</b><span>${signed(s.score)} bp · 20 日波动 ${num(s.vol)}% · ${s.drivers.map(x=>esc(x.name)+' '+signed(x.bp)+' bp').join('，')}</span></div>`+
      `<div><b>${header('季度财报',f)}</b><span>${esc(fText)}</span></div>`+
      `<div><b>${header('新闻情绪',n)}</b><span>${esc(nText)}</span></div>`+
      `<div><b>${header('宏观利率',m)}</b><span>${esc(mText)}</span></div></div>`+
      `<details><summary>查看来源和观察时间</summary>`+
      (f.missing?'':muted(`${f.source} · ${f.published?'申报 '+stamp(f.published):'无可靠公告时刻，按实际观察时间使用'} · 观察 ${stamp(f.observed)} 美东`))+
      (!f.missing&&f.prior_url!==f.url?link(f.prior_url,'去年同期文件'):'')+
      (n.items||[]).map(x=>`<p>${esc(stamp(x.published))}　${link(x.url,x.title)}</p>`).join('')+
      muted(`新闻采集 ${stamp(n.observed)} · 利率采集 ${stamp(m.observed)} · 计划冻结 ${stamp(p.frozen_at)} 美东`)+
      muted('新闻按公司名称或代码筛选，仅按英文标题关键词计票。多空双方使用固定规则。1 bp 等于 0.01 个百分点。')+'</details>'+
      table(['候选股','量价预测','20 日波动','评议目标','裁决'],Object.values(p.scores).sort((a,b)=>b.score-a.score)
        .map(x=>[jump(x.code),signed(x.score)+' bp',num(x.vol)+'%',p.reviews[x.code].target+' 股',esc(p.reviews[x.code].reason)]));
  }
  function orders(d,account) {
    const l=d.live;
    if (!l) return muted('正在核对账本');
    const a=l.accounts[account], p=l.plan;
    const side=x=>x.side==='buy'?'买入':'卖出';
    const trades=l.fills[account].slice().reverse();
    const missed=(d.missed||[]).filter(x=>x.orders[account]?.length!==0);
    const expired=missed.length?'<h3 id="us-expired">开盘过期记录</h3>'+
      muted('美东 09:30–10:00 内没有核验到完整有效的开盘行情。服务离线或数据延迟都可能导致过期，重新上线后不补成交。')+
      table(['执行日','北京时间开盘','原定委托','结果'],missed.map(x=>[
        esc(x.day),esc(x.open_bjt.slice(11)),x.orders[account]?.map(o=>esc(o.code)+' '+side(o)+' '+o.qty+' 股').join('，')||'原计划不可用',
        '未成交'])):'';
    return `<h3>${esc(d.methods[account])} · ${esc(planText(l,account))}</h3>`+
      (p?table(['标的','方向','计划数量','信号收盘日','执行日','状态'],p.orders[account].map(x=>[
        jump(x.code),side(x),x.qty,p.day,p.execute_on,({pending:'等待开盘',executed:'已核算，见成交',expired:'过期未成交'})[l.status]]),'本次计划无需调整'):'')+
      muted('只在美东 09:30 至 10:00 核验当日有效开盘价，逾期不补单。可按已结算现金缩量，剩余数量取消。')+
      expired+
      '<h3>当前持仓</h3>'+
      table(['标的','股数','含费成本价','估值价','市值','浮动盈亏'],a.positions.map(x=>[
        jump(x.code),x.qty,usd(x.avg),usd(x.price),usd(x.value),signed(x.pnl)]),'暂无持仓')+
      (a.due?muted(`最早结算日 ${a.due} · 未结算的卖出款暂不可用`):'')+
      `<h3>开盘核算 · 累计费用 ${usd(a.costs)}</h3>`+
      table(['日期','标的','方向','成交 / 计划','开盘价','成本','资金到账','依据'],trades.map(x=>[
        x.day,jump(x.code),side(x),`${x.filled} / ${x.qty}`,usd(x.price),usd(x.fee),x.due||'—',
        esc([x.source,x.reason].filter(Boolean).join(' · '))]),'暂无成交')+
      muted('显示最近 100 条核算明细。单边示例成本 0.05%，不计分红、税费及利息。');
  }

  const inks={rivals:'#225dcc',ridge:'#704bce',SPY:'#088578',QQQ:'#d38816',equal:'#61728e'};
  function curve(rows,labels) {
    if (!rows.length) return;
    const canvas=el('returns'), ctx=canvas.getContext('2d');
    const w=canvas.clientWidth,h=canvas.clientHeight, scale=window.devicePixelRatio||1;
    if (!w||!h) return;
    canvas.width=Math.round(w*scale); canvas.height=Math.round(h*scale);
    ctx.scale(scale,scale);
    const keys=Object.keys(inks).filter(k=>Object.hasOwn(rows[0],k));
    const vals=rows.flatMap(row=>keys.map(k=>row[k]));
    const high=Math.max(0,...vals),low=Math.min(0,...vals);
    const span=Math.max(high-low,1),left=51,right=w-10;
    const x=i=>left+(right-left)*i/Math.max(1,rows.length-1);
    const y=v=>12+(h-42)*(high-v+.05*span)/(span*1.1);
    const line=(a,b,c,d,ink)=>{
      ctx.strokeStyle=ink;ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke();
    };
    const draw=i=>{
      ctx.clearRect(0,0,w,h);
      ctx.lineWidth=1;ctx.font='11px Segoe UI, sans-serif';ctx.fillStyle='#62728b';
      for (let j=0;j<=4;j++){
        const level=high-span*j/4;
        line(left,y(level),right,y(level),'#e7edf5');
        ctx.fillText(level.toFixed(1)+'%',1,y(level)+4);
      }
      line(left,y(0),right,y(0),'#acb8ca');
      for (const k of keys) {
        ctx.lineWidth=1.8;ctx.strokeStyle=inks[k];ctx.beginPath();
        rows.forEach((r,t)=>t?ctx.lineTo(x(t),y(r[k])):ctx.moveTo(x(t),y(r[k])));
        ctx.stroke();
      }
      ctx.lineWidth=1;
      line(x(i),8,x(i),h-26,'#afbac8');
      ctx.fillText(rows[0].day,left,h-7);
      if (rows.length>1) ctx.fillText(rows.at(-1).day,right-64,h-7);
      for(const k of keys) {
        ctx.fillStyle=inks[k];ctx.beginPath();ctx.arc(x(i),y(rows[i][k]),3,0,Math.PI*2);ctx.fill();
      }
      el('legend').innerHTML=`<b>${esc(rows[i].day)}</b>`+keys.map(k=>
        `<span><i style="background:${inks[k]}"></i>${esc(k==='SPY'||k==='QQQ'?k:labels[k])} ${pct(rows[i][k])}</span>`).join('');
      canvas.setAttribute('aria-label','收益率曲线。左右键逐日查看。'+el('legend').innerText);
    };
    let index=rows.length-1;
    function focus(i){index=Math.min(rows.length-1,Math.max(0,i));draw(index)}
    canvas.onpointermove=e=>focus(Math.round((e.offsetX-left)/(right-left)*(rows.length-1)));
    canvas.onpointerleave=()=>focus(rows.length-1);
    canvas.onkeydown=e=>{
      if (['ArrowRight','ArrowLeft'].includes(e.key)) {
        e.preventDefault();focus(index+(e.key==='ArrowRight'?1:-1));
      }
    };
    draw(index);
  }
  function study(d){
    const q=d.study, result=q&&d.history?.metrics[q.method];
    if(!q) return '';
    return `<details><summary>${esc(q.day)} · 每日调研 · ${esc(d.experiments[q.method]||'待验证')}</summary>`+
      `<p>${esc(q.hypothesis)}</p>`+
      (result?muted(`美股同口径历史试验 · 扣费后 ${pct(result.net_pct)} · 最大回撤 ${num(result.drawdown_pct)}% · ${result.trades} 笔成交`):
      muted('暂无可比的美股实现，未纳入模拟。'))+
      (q.sources||[]).map(x=>`<p>${link(x.url,x.title)} · ${esc(x.venue)}</p>`).join('')+
      muted('研究线索由本机调研提供。上面的历史表现来自本地固定规则，不能代表论文原始结果。')+'</details>';
  }
  function comparison(d,back) {
    const l=d.live, data=back?d.history:l, labels=back?d.experiments:d.methods;
    if (!data) return muted('正在准备可比较的记录');
    const scores=back?data.metrics:l.accounts;
    const head=back?`历史量价回放 · ${data.start} 至 ${data.end}`:
      (l.started?`独立美元账户 · 自 ${l.started} 起`:'独立美元账户 · 等待首次开盘核算');
    const details=back?'历史回放没有当时已归档的财报和新闻，多空评议仅参加前瞻对照。':
      '曲线仅连接已记录的日终估值，表格使用最近估值。最大回撤按日终高点计算。';
    const values=Object.keys(labels).map(m=>{
      const s=scores[m];
      return [esc(labels[m]), change(s.net_pct), num(s.drawdown_pct)+'%',s.trades,usd(s.costs),usd(s.total),
        signed(s.net_pct-scores.SPY.net_pct)+' 个百分点',signed(s.net_pct-scores.QQQ.net_pct)+' 个百分点'];
    });
    const chart=data.curve.length?'<div id="us-legend"></div><canvas id="us-returns" tabindex="0" role="img"></canvas>':
      '<p class="empty">首个交易日收盘后显示前瞻曲线</p>';
    let more='';
    if(back){
      const v=data.validation;
      const better=n=>!Number.isFinite(n)?'暂无可比结果':(n<0?'增加 ':'减少 ')+num(Math.abs(n))+'%';
      more=`<div class="us-validation">共 ${num(v.count,0)} 次样本外预测。相对每只股票的历史均值，纯量价均方误差${better(v.score)}，收缩模型${better(v.shrink)}。这是预测误差，和收益率分开计算。</div>`+
        '<details><summary>逐段检验 · 连续账户每 60 个交易日的净收益</summary>'+
        table(['策略',...[59,119,179,239].map(i=>'截至 '+data.curve[i].day)],
          Object.keys(labels).map(m=>[esc(labels[m]),...scores[m].windows.map(change)]))+'</details>'+study(d);
    }
    return `<h3>${esc(head)}</h3>`+muted(details)+chart+
      table(['方法','累计净收益','最大回撤','成交笔数','累计成本','资产','相对 SPY','相对 QQQ'],values)+
      muted('标普 500 和纳斯达克 100 使用 SPY、QQQ 作为价格代理。等权组合首日投入 80%，ETF 近满仓，随后持有。固定样本，不复权、未计股息。')+more;
  }
  let plotting=null;
  function show(d,account,k,section){
    summary(d,account,k);
    choose('us-tabs','section',section);
    const l=d.live, plan=l?.plan;
    set('us-context',section==='history'?'本地历史模拟 · 单边 5 bp':
      plan?`计划冻结 ${stamp(plan.frozen_at)} 美东 · ${plan.version}`:'前瞻模拟');
    const holder=el('details');
    const output=section==='plan'?opinion(d,k,account):section==='orders'?orders(d,account):comparison(d,section==='history');
    if (holder.dataset.section!==section||holder._html!==output) {
      holder.innerHTML=output; holder._html=output;holder.dataset.section=section;
    }
    const back=section==='history';
    plotting=el('returns')?()=>curve(back?d.history.curve:l.curve,back?d.experiments:d.methods):null;
    plotting?.();
  }
  window.addEventListener('resize',()=>plotting?.());
  return {show};
})();
