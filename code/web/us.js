// 美股行情只读。切换页面、标的或周期时丢弃晚到的响应。
const UsMarket = (() => {
  const el = key => document.getElementById('us-' + key);
  let ticker = 'AAPL', mode = 'day', chart, timer, serial = 0, displayed = '';
  const active = () => !document.getElementById('us').hidden;

  function point(bar) {
    const b = bar || chart.bars.at(-1);
    if (!b || !displayed) return;
    el('hover').innerHTML = parts([
      ['', b.date + (b.time ? ' ' + b.time : '')], ['开',num(b.open)], ['高',num(b.high)],
      ['低',num(b.low)], [b.provisional ? '暂估' : '收',num(b.close)], ['量',amount(b.volume,'股')]
    ]);
  }

  function close() {
    clearTimeout(timer);
    serial++;
  }

  async function load() {
    close();
    if (!active() || document.hidden) return;
    if (!chart) chart = new MarketChart(el('chart'),point);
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
      set('us-asof',(b.provisional ? '未收线 · 暂估 ' : '末根收盘 · ') + d.asof + ' 美东');
      set('us-origin',[d.source, ...d.warnings].join(' · '));
      displayed = key;
      chart.update({mode,daily:d.daily,hourly:d.hourly,quote:d.quote,fills:[],period:hour ? 60 : 90});
      point(chart.bars[chart.cursor]);
      el('loading').hidden = true;
    } catch (error) {
      if (token !== serial) return;
      const msg = errorText(error);
      if (displayed === key) set('us-origin',msg + ' · 正在展示旧行情');
      else el('loading').textContent = msg;
    } finally {
      if (token === serial && active() && !document.hidden) timer = setTimeout(load,60000);
    }
  }

  el('symbols').onclick = e => {
    if (e.target.dataset.ticker) { ticker = e.target.dataset.ticker; load(); }
  };
  el('modes').onclick = e => {
    if (e.target.dataset.period) { mode = e.target.dataset.period; load(); }
  };
  el('plus').onclick = () => chart?.zoom(1);
  el('minus').onclick = () => chart?.zoom(-1);
  el('reset').onclick = () => chart?.reset();
  document.addEventListener('visibilitychange',() => {
    if (active()) document.hidden ? close() : load();
  });
  return {load,close};
})();
