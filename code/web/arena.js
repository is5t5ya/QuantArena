// Historical replay and independent forward accounts. No order endpoints are used here.
const Arena = (() => {
  const id = name => document.getElementById('arena-' + name);
  const colors = {ridge:'#7551cc', vote:'#c8790d', debate:'#225dcc', equal:'#078574'};
  const labels = {ridge:'岭回归', vote:'独立投票', debate:'多空博弈', equal:'等权基准'};
  const ink = key => colors[key] || '#65758c';
  const name = s => esc(s.name || labels[s.id] || s.id);
  const keyMark = key => '<i class="ar-mark ar-' + (Object.hasOwn(colors,key) ? key : 'other') + '"></i>';
  const value = v => '<span class="' + color(v) + '">' + pct(v) + '</span>';
  const compact = v => num(v,0);
  let day = '', selected = '', round = 'views', data = null;
  let request = 0, loading = false, nextRead = 0, timer, lastArchive;
  let series = [], dates = [], hover = null, focus = null;

  // Only one day can own the screen. Invalidate old requests on archive changes.
  function status(message, retry = false) {
    id('message').textContent = message;
    id('retry').hidden = !retry;
    id('loading').hidden = false;
    id('content').hidden = true;
  }

  function close() {
    clearTimeout(timer);
    request++;
    loading = false;
    data = null;
  }

  function open(date, code) {
    close();
    day = date;
    selected = selected || code;
    lastArchive = undefined;
    hover = focus = null;
    status('正在读取策略对照…');
    load();
  }

  function sync(date, latest) {
    if (day !== date || day || document.hidden) return;
    const advanced = latest && lastArchive && lastArchive !== latest;
    lastArchive = latest;
    if (!loading && (advanced || Date.now() >= nextRead)) load();
  }

  async function load() {
    if (loading) return;
    clearTimeout(timer);
    const serial = ++request;
    loading = true;
    nextRead = Date.now() + 30000;
    try {
      const result = await api('arena' + (day ? '?date=' + encodeURIComponent(day) : ''));
      if (serial !== request) return;
      if (result.status === 'building') {
        status(result.message || '正在计算各策略历史表现…');
        timer = setTimeout(load,2000);
        return;
      }
      if (result.status !== 'ready') {
        status(result.message || '尚无可用的策略对照数据。', true);
        return;
      }
      if (day && result.date !== day) {
        status('返回的策略日期与所选档案不同，已停止展示。',true);
        return;
      }
      const keep = data && result.date === data.date && result.created_at === data.created_at;
      data = result;
      id('loading').hidden = true;
      id('content').hidden = false;
      render(keep);
      if (result.trial?.metrics?.status === 'building') timer = setTimeout(load,2500);
    } catch (error) {
      if (serial === request) status(errorText(error),true);
    } finally {
      if (serial === request) loading = false;
    }
  }

  function render(keep) {
    const {strategies, items, start, days, date, initial, created_at, version} = data;
    if (!keep) hover = focus = null;
    id('range').textContent = start + ' 至 ' + date + ' · ' + days + ' 个交易日';
    id('scope').textContent = (day ? '只读档案 · ' : '') + '每组初始 ' + compact(initial) + ' 元 · 独立于工作台账户';
    id('version').textContent = version + ' · 回放 ' + (data.replay_version || 'v1') + ' · 生成于 ' + created_at + '（北京时间）';
    id('execution').textContent = data.execution_note || '';
    id('auction').textContent = '行情截至 ' + date + ' · 下一交易时段的模拟计划';
    series = strategies.map(s => ({...s, points:new Map(s.curve.map(p=>[p.date,p.value]))}));
    dates = [...new Set(strategies.flatMap(s=>s.curve.map(p=>p.date)))].sort();
    if (hover >= dates.length) hover = null;
    id('scores').innerHTML = [...strategies].sort((a,b)=>b.return_pct-a.return_pct).map(s=>
      '<tr data-strategy="'+esc(s.id)+'"><td>'+keyMark(s.id)+name(s)+'</td><td>'+value(s.return_pct)+'</td>'+
      '<td>'+num(s.max_drawdown_pct)+'%</td><td>'+compact(s.trades)+'</td><td>'+num(s.fees)+'</td><td>'+num(s.total)+'</td></tr>'
    ).join('');
    id('legend').innerHTML = series.map(s=>
      '<button type="button" data-series="'+esc(s.id)+'" aria-pressed="'+(focus===s.id)+'" aria-label="突出显示'+name(s)+'">'+
      keyMark(s.id)+name(s)+' <b></b></button>'
    ).join('');
    draw();
    const picker = id('symbol');
    if (!items.some(item=>item.code===selected)) selected = items[0]?.code || '';
    picker.innerHTML = items.map(item=>'<option value="'+esc(item.code)+'">'+esc(item.name)+'  '+esc(item.code)+'</option>').join('');
    picker.value = selected;
    picker.disabled = !items.length;
    renderItem();
    renderForward();
    renderTrial();
    renderFrontier();
    // On narrow screens the last three cells wrap below the primary figures.
    for (const table of document.querySelectorAll('#arena table')) {
      const headings = table.tHead.rows[0].cells;
      for (const cell of table.querySelectorAll('tbody td:nth-child(n+4)')) {
        cell.dataset.label = headings[cell.cellIndex].textContent;
      }
    }
  }

  function renderForward() {
    const rows = data.forward || [];
    const stamp = data.forward_at?.slice(0,19).replace('T',' ');
    id('forward-date').textContent = day ? (stamp || day) + ' 存档' :
      (stamp ? '计划生成于 ' + stamp + ' · ' : '') + '按运行期间收到的报价模拟撮合';
    if (!rows.length) {
      id('forward').innerHTML = '<p class="ar-empty">'+(day?'此档案未留存样本外账户记录。':'暂未积累样本外账户记录。')+'</p>';
      return;
    }
    id('forward').innerHTML = '<div class="table-wrap"><table aria-label="样本外独立模拟账户">'+
      '<thead><tr><th>策略</th><th>总资产 / 元</th><th>累计收益率</th><th>待执行</th><th>已成交</th><th>估值状态</th></tr></thead><tbody>'+
      rows.map(r=>'<tr><td>'+keyMark(r.id)+name(r)+'</td><td>'+num(r.total)+'</td><td>'+(r.fills>0?value(r.return_pct):'—')+
        '</td><td>'+compact(r.pending)+'</td><td>'+compact(r.fills)+'</td><td>'+(r.stale?'估值报价滞后':r.fills?'已有模拟成交':r.pending?'等待模拟成交':'尚无成交')+'</td></tr>'
      ).join('')+'</tbody></table></div><p class="explain">只记录实际运行期间的模拟成交，不回填历史。尚无成交时不展示收益率。</p>';
  }

  function renderTrial() {
    const t = data.trial;
    id('trial').hidden = !t;
    if (!t) return;
    const m = t.metrics, d = t.decision, ready = m.status === 'ready';
    id('breakdown').hidden = !ready;
    id('window').textContent = ready ? m.start + ' 至 ' + m.end + ' · ' + compact(m.days) +
      ' 个信号日 · ' + compact(m.count) + ' 次预测' : '';
    if (!ready) {
      const fallback = {building:'正在逐日重算预测误差…',error:'验证失败，请查看本机行情日志。',
        insufficient:'日线不足，尚无具备完整训练窗口和后续标签的预测。'};
      id('metrics').textContent = fallback[m.status] || '该档案未记录滚动验证。';
    } else {
      const cards = [['原模型',t.baseline,m.ridge],['收缩模型',t.challenger,m.challenger_metrics]];
      id('metrics').innerHTML = '<div class="trial-score">' + cards.map(([label,version,x])=>
        '<div><h3>'+label+' <span class="subtle">'+esc(version)+'</span></h3><b>'+pct(x.oos_pct)+'</b>'+
        '<div>样本外均方误差改善</div><div class="subtle">训练内 '+pct(x.train_pct)+
        ' · 样本外均方根误差 '+num(x.rmse_bp)+' bp</div>'+
        (x.warning?'<p class="trial-warning">'+esc(x.warning)+'</p>':'')+'</div>').join('') +
        '</div><p class="explain">每次用此前已知的 '+compact(m.window)+' 个收益标签训练。与同股历史均值预测相比，正值表示误差更小，负值表示更大。改善率不代表交易收益。均值基准的样本外均方根误差为 '+num(m.mean_rmse_bp)+' bp。</p>';
      function breakdown(label, rows, describe) {
        return '<table><thead><tr><th>'+label+'</th><th>原模型</th><th>收缩模型</th></tr></thead><tbody>'+
          rows.map(x=>'<tr><td>'+esc(describe(x))+'</td><td>'+pct(x.ridge.oos_pct)+'</td><td>'+
            pct(x.challenger_metrics.oos_pct)+'</td></tr>').join('')+'</tbody></table>';
      }
      id('segments').innerHTML='<div>'+breakdown('各段截止日',m.segments,x=>x.end)+
        '<p class="explain">按信号日依次分成三段，显示各段与各股的样本外误差改善率。训练窗口有重叠。</p></div><div>'+
        breakdown('股票',m.stocks,x=>data.items.find(i=>i.code===x.code)?.name || x.code)+'</div>';
    }
    id('trial-date').textContent = d ? (day ? '登记时快照 · '+d.created_at : '计划执行日 '+d.execute_on) : '';
    if (!d) {
      id('match').innerHTML = '<p class="explain">本日没有开盘前登记的对照计划，不补记成交。</p>';
      return;
    }
    id('match').innerHTML = '<div class="table-wrap"><table aria-label="双模型对照账户"><thead><tr>'+
      '<th>独立账户</th><th>资产 / 元</th><th>收益率</th><th>待执行</th><th>已成交</th><th>目标持仓 / 股</th></tr></thead><tbody>'+
      d.forward.map(r=>{
        const holdings = d.items.filter(x=>x.targets[r.id]>0).map(x=>esc(x.name)+' '+compact(x.targets[r.id]));
        return '<tr><td>'+esc(r.name)+'</td><td>'+num(r.total)+'</td><td>'+(r.fills?value(r.return_pct):'—')+
          '</td><td>'+compact(r.pending)+'</td><td>'+compact(r.fills)+'</td><td class="trial-target">'+
          (holdings.join('<br>')||'空仓')+(r.stale?'<br>估值滞后':'')+'</td></tr>';
      }).join('') + '</tbody></table></div><p class="explain">从同一时点各用 10 万元独立模拟。收缩模型只保留 25% 的因子贡献。两组都不会修改工作台委托，也不会自动替换原模型。</p>';
  }

  function studySource(source) {
    let link = esc(source.title || source.url || '研究资料');
      if (typeof source.url === 'string' && URL.canParse?.(source.url)) {
      const url = new URL(source.url);
      if (url.protocol === 'https:' && !url.username && !url.password) {
        link = '<a href="'+esc(url.href)+'" target="_blank" rel="noopener noreferrer">'+link+' ↗</a>';
      }
    }
    return '<li>'+link+' <span class="subtle">'+esc(source.venue)+'</span><p>'+esc(source.finding)+'</p></li>';
  }

  function studyWindows(evaluation) {
    const windows = evaluation?.windows || [];
    if (!windows.length) return '';
    const strategies = [['candidate','候选方法'],['ridge','岭回归'],['shrink','收缩模型'],['equal','等权基准']];
    const count = compact(windows.length);
    const percent = x => Number.isFinite(x) ? num(x)+'%' : '—';
    const excess = evaluation.mean_excess_pct;
    const summary = '<div class="study-stats">'+
      '<div>平均超额 · 较岭回归<strong>'+signed(excess)+' <small>个百分点</small></strong></div>'+
      '<div>跑赢岭回归<strong>'+compact(evaluation.wins)+' / '+count+' <small>段</small></strong></div>'+
      '<div>跑赢等权<strong>'+compact(evaluation.equal_wins)+' / '+count+' <small>段</small></strong></div></div>';
    return summary + '<details><summary>分段回放与交易成本</summary>'+
      '<p>各段独立计算扣费后收益。换手率为买卖成交总额除以期初本金。历史表现仅供筛选。</p>'+
      windows.map(w=>'<div class="table-wrap"><table><caption>'+esc(w.start)+' 至 '+esc(w.end)+' · '+
        compact(w.days)+' 个交易日</caption><thead><tr><th>策略</th><th>收益率</th><th>最大回撤</th>'+
        '<th>成交笔数</th><th>费用 / 元</th><th>换手率</th></tr></thead><tbody>'+
        strategies.map(([key,label])=>{
          const s = w.strategies[key];
          return '<tr><td>'+label+'</td><td>'+value(s.return_pct)+'</td><td>'+percent(s.max_drawdown_pct)+
            '</td><td>'+compact(s.trades)+'</td><td>'+num(s.fees)+'</td><td>'+percent(s.turnover_pct)+'</td></tr>';
        }).join('')+'</tbody></table></div>').join('')+'</details>';
  }

  function shadowAccount(group) {
    const rows = group.forward || [];
    const title = group.name || group.method;
    const version = group.version ? ' · 版本 '+esc(String(group.version).slice(0,7)) : '';
    const schedule = group.execute_on ? ' · 计划执行日 '+esc(group.execute_on) : '';
    const heading = '<p class="subtle"><b>'+esc(title)+'</b>'+version+schedule+'</p>';
    if (!rows.length) return heading+'<p>等待登记下一轮模拟目标。</p>';
    return heading+'<div class="table-wrap"><table aria-label="研究方法前瞻模拟"><thead><tr>'+
      '<th>账户</th><th>资产 / 元</th><th>收益率</th><th>待执行</th><th>已成交</th><th>状态</th></tr></thead><tbody>'+
      rows.map(r=>'<tr><td>'+esc(r.name)+'</td><td>'+num(r.total)+'</td><td>'+(r.fills?value(r.return_pct):'—')+
        '</td><td>'+compact(r.pending)+'</td><td>'+compact(r.fills)+'</td><td>'+
        (r.stale?'估值滞后':r.fills?'已成交':r.pending?'待成交':'暂无成交')+'</td></tr>').join('')+
      '</tbody></table></div>';
  }

  let lastStudy;
  function renderFrontier() {
    const journal = data.frontier;
    id('frontier').hidden = !!day || !journal;
    if (id('frontier').hidden) return;
    const {latest, shadow = [], error} = journal;
    id('frontier-error').hidden = !error;
    id('frontier-error').textContent = error || '';
    id('shadow').innerHTML = shadow.length ? '<h3 class="trial-head">前瞻观察 · 独立模拟账户</h3>'+
      shadow.map(shadowAccount).join('') : '';
    // 行情轮询仅更新模拟余额，保留正在阅读的折叠内容和链接焦点。
    const key = JSON.stringify(latest || null);
    if (key === lastStudy) return;
    lastStudy = key;
    id('frontier-date').textContent = latest ? '研究日 '+latest.day+
      (latest.signal_day?' · 行情截至 '+latest.signal_day:'') : '';
    if (!latest) {
      id('study').innerHTML = '<p class="ar-empty">等待首份研究记录。完成后将在这里显示方法来源和验证结果。</p>';
      return;
    }
    const labels = {eligible:'通过历史筛选',recorded:'未通过初筛，保留记录',defer:'暂缓试验',waiting:'等待数据',repeat:'已研究过',
      postponed:'通过历史初筛，等下一份可用收盘档案确认'};
    const label = Object.hasOwn(labels,latest.status) ? labels[latest.status] : '研究记录';
    const notes = [['本地做法',latest.adaptation],['适用限制',latest.limits],['下一步',latest.next_step]];
    id('study').innerHTML = '<div class="row study-title"><h3>'+esc(latest.name || latest.method || '研究进展')+
      '</h3><span class="badge">'+label+'</span></div><p>'+esc(latest.hypothesis)+'</p>'+
      studyWindows(latest.evaluation)+'<details><summary>研究来源与本地做法</summary>'+
      '<p>资料由系统自动检索和整理，来源及结论有待核验。</p>'+
      '<ul>'+(latest.sources || []).map(studySource).join('')+'</ul>'+
      notes.filter(([,v])=>v).map(([k,v])=>'<p><b>'+k+'</b> '+esc(v)+'</p>').join('')+'</details>';
  }

  function renderItem() {
    const item = data.items.find(x=>x.code===selected);
    document.querySelector('#arena .ar-columns').hidden = !item;
    if (!item) {
      id('score').textContent = '暂无标的评议';
      id('llm').hidden = true;
      return;
    }
    const signals = item.signals || [];
    const votes = n => signals.filter(s=>s.vote===n).length;
    id('score').textContent = Number.isFinite(item.score_bp) ? '岭回归分值 ' + signed(item.score_bp) + ' bp' : '暂未评分';
    const review = round==='cross' && Number.isFinite(item.confirmed) && signals.length;
    id('votes').textContent = review ? '支持票 · 质疑前 ' + votes(1) + ' → 质疑后 ' + item.confirmed :
      '支持 ' + votes(1) + ' · 中立 ' + votes(0) + ' · 反对 ' + votes(-1);
    id('signals').innerHTML = signals.map(s=>{
      const withdrawn = review && item.withdrawn?.includes(s.role);
      const label = withdrawn ? '撤回' : s.vote>0?'支持':s.vote<0?'反对':'中立';
      return '<div class="ar-signal"><strong>'+esc(s.role)+'</strong><span class="ar-vote '+
        (withdrawn?'ar-withdrawn':color(s.vote))+'">'+label+'</span><span>'+esc(s.reason)+'</span></div>';
    }).join('') || '<p class="ar-empty">暂无独立判断</p>';
    renderDuel(item);
    id('verdict').textContent = item.verdict || '未生成裁决';
    id('risk').textContent = item.risk || '未提供风险说明';
    id('targets').innerHTML = '<div class="ar-target-title">'+
      (data.forward?.length?'各策略目标持股':'回测期末参考持股')+' <span>计划值 · 单位为股</span></div>'+
      '<div class="ar-holdings">'+series.map(s=>'<div><span>'+keyMark(s.id)+name(s)+'</span><strong>'+
      compact(item.targets?.[s.id])+'</strong></div>').join('')+'</div>';
    const note = data.llm?.items?.find(x=>x.code===selected);
    const aside = id('llm');
    const expanded = aside.querySelector('details')?.open;
    aside.hidden = false;
    if (note) {
      aside.innerHTML = '<details'+(expanded?' open':'')+'><summary>大模型独立复核 · '+esc(data.llm.engine)+
        ' <span class="subtle">仅作旁注，不参与选股或下单</span></summary><div class="ar-note">'+
        argument('多方',note.bull,'bull')+argument('空方',note.bear,'bear')+argument('复核意见',note.verdict,'cross')+
        '</div></details>';
    } else {
      aside.textContent = data.llm ? '该标的暂无大模型复核记录。' : '本轮为本地规则评议，未附大模型复核意见。';
    }
  }

  function argument(label, content, kind) {
    return '<div class="ar-argument ar-'+kind+'"><b>'+label+'</b><p>'+esc(content || '暂无记录')+'</p></div>';
  }

  function renderDuel(item) {
    choose('arena-rounds','round',round);
    id('duel').innerHTML = round==='views' ?
      argument('多方',item.bull,'bull')+argument('空方',item.bear,'bear') :
      argument('交叉质疑',item.rebuttal,'cross');
  }

  // All curves use the same ordered set of trading dates. A missing observation
  // breaks a line rather than inventing a return between observed sessions.
  const canvas = id('curve');
  let left, width;
  function draw() {
    if (!data || !canvas.clientWidth || !canvas.clientHeight) return;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const scale = devicePixelRatio || 1;
    if (canvas.width !== Math.round(w * scale) || canvas.height !== Math.round(h * scale)) {
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(h * scale);
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(scale,0,0,scale,0,0);
    ctx.clearRect(0,0,w,h);
    ctx.font = '12px "Segoe UI", Arial, sans-serif';
    ctx.textBaseline = 'middle';
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    const point = hover ?? dates.length-1;
    const stamp = dates[point];
    id('day').textContent = stamp || '';
    id('legend').querySelectorAll('button').forEach((b,i)=>{
      b.querySelector('b').textContent = pct(series[i].points.get(stamp));
      b.setAttribute('aria-pressed',String(focus===series[i].id));
      b.classList.toggle('muted-line',!!focus && focus!==series[i].id);
    });
    canvas.setAttribute('aria-label', (stamp || '') + ' 累计收益率，' +
      series.map(s=>s.name+' '+pct(s.points.get(stamp))).join('，') + '。左右键逐日查看');
    const values = series.flatMap(s=>[...s.points.values()]).filter(Number.isFinite);
    if (!values.length) {
      ctx.fillStyle='#65758c'; ctx.textAlign='center';
      ctx.fillText('还没有可比较的完整收益记录',w/2,h/2);
      return;
    }
    const hi = Math.max(0,...values), lo = Math.min(0,...values);
    const raw = (hi-lo || 1)/4;
    const power = 10 ** Math.floor(Math.log10(raw));
    const interval = ([1,2,2.5,5,10].find(v=>v*power>=raw) || 10)*power;
    const bottom = Math.floor(lo/interval), top = Math.ceil(hi/interval) || (lo ? 0 : 1);
    let places = 0;
    while(places<5 && Math.abs(Number(interval.toFixed(places))-interval)>1e-9) places++;
    const tick = i=>(interval*i).toFixed(places)+'%';
    left = Math.ceil(Math.max(ctx.measureText(tick(top)).width,ctx.measureText(tick(bottom)).width))+10;
    width = w-left-9;
    const x = i=>dates.length<2 ? left + width/2 : left + i/(dates.length-1)*width;
    const y = v=>12+(top-v/interval)/(top-bottom)*(h-40);
    function line(x1,y1,x2,y2,stroke) {
      ctx.strokeStyle=stroke; ctx.lineWidth=1;
      ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();
    }
    ctx.fillStyle='#647690';ctx.textAlign='right';
    for(let k=bottom;k<=top;k++){
      const yy=y(k*interval);
      ctx.fillText(tick(k),left-9,yy);
      line(left,yy,w-9,yy,k?'#e9eff6':'#b9c8db');
    }
    const ticks = Math.min(dates.length,Math.max(2,Math.floor(width/78)+1));
    ctx.textAlign='center';
    for(let i=0;i<ticks;i++){
      const j=ticks===1 ? 0 : Math.round(i/(ticks-1)*(dates.length-1));
      const xx=x(j);
      if(i && i<ticks-1)line(xx,12,xx,h-28,'#f1f4f9');
      ctx.fillText(dates[j].slice(5).replace('-','/'),Math.min(xx,w-19),h-10);
    }
    if(hover!==null){
      ctx.setLineDash([3,4]);line(x(point),8,x(point),h-26,'#899db7');ctx.setLineDash([]);
    }
    const layers = [...series].sort((a,b)=>Number(a.id===(focus||'debate'))-Number(b.id===(focus||'debate')));
    for(const s of layers){
      const strong = s.id===(focus||'debate');
      ctx.globalAlpha=focus && !strong ? .24 : 1;
      ctx.strokeStyle=ctx.fillStyle=ink(s.id);
      ctx.lineWidth=strong ? 2.6 : 1.7;
      if(s.id==='equal')ctx.setLineDash([4,4]);
      ctx.beginPath();
      let joined=false;
      dates.forEach((date,i)=>{
        const v=s.points.get(date);
        if(!Number.isFinite(v)){joined=false;return}
        if(joined)ctx.lineTo(x(i),y(v));else ctx.moveTo(x(i),y(v));
        joined=true;
      });
      ctx.stroke();ctx.setLineDash([]);
      const v=s.points.get(stamp);
      if(Number.isFinite(v)){
        ctx.beginPath();ctx.arc(x(point),y(v),strong ? 4 : 3,0,Math.PI*2);
        ctx.strokeStyle='white';ctx.lineWidth=1.5;ctx.fill();ctx.stroke();
      }
    }
    ctx.globalAlpha=1;
  }

  function inspect(event){
    if(!width || !dates.length)return;
    const index = Math.max(0,Math.min(dates.length-1,Math.round((event.offsetX-left)/width*(dates.length-1))));
    if(index!==hover){hover=index;draw()}
  }
  canvas.onpointerdown=canvas.onpointermove=inspect;
  canvas.onpointerleave=e=>{if(e.pointerType!=='touch'){hover=null;draw()}};
  canvas.onblur=()=>{hover=null;draw()};
  canvas.onkeydown=e=>{
    if(!dates.length)return;
    const last=dates.length-1;
    if(e.key==='ArrowLeft')hover=Math.max(0,(hover??last)-1);
    else if(e.key==='ArrowRight')hover=Math.min(last,(hover??last)+1);
    else if(e.key==='Home')hover=0;
    else if(e.key==='End'||e.key==='Escape')hover=null;
    else return;
    e.preventDefault();draw();
  };
  new ResizeObserver(draw).observe(canvas);
  id('legend').onclick=e=>{
    const key=e.target.closest('[data-series]')?.dataset.series;
    if(!key)return;
    focus=focus===key?null:key;
    draw();
  };
  id('symbol').onchange=e=>{selected=e.target.value;renderItem()};
  id('rounds').onclick=e=>{
    const value=e.target.closest('[data-round]')?.dataset.round;
    if(!value)return;
    round=value;renderItem();
  };
  id('retry').onclick=()=>open(day,selected);
  return {open,sync,close};
})();
