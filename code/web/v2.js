"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const num = (x, n = 2) => x == null ? "—" : Number(x).toLocaleString("zh-CN", {
    minimumFractionDigits:n, maximumFractionDigits:n
  });
  const pct = (x, n = 2) => x == null ? "—" : (x > 0 ? "+" : "") + num(x, n) + "%";
  function element(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function options(id, items, value) {
    const select = $(id);
    select.replaceChildren(...items.map(([key, label]) => new Option(label, key)));
    if (items.some(([key]) => key === value)) select.value = value;
  }
  let r, mode = "returns", cursor = null;
  const priority = ["blend", "buffer", "scaled", "vote", "debate", "mean", "equal", "SPY", "QQQ",
    "solo160", "fixed160", "solo", "pool", "context", "rich", "lgb", "xgb", "v1", "pool12", "expanded12", "equal12"];
  const methods = obj => [...new Set([...priority, ...Object.keys(obj)])].filter(k => k in obj);
  const label = k => r.methods[k] || k;
  const selected = () => $("strategy").value;
  const bench = () => $("reference").value;
  const currentBook = () => r.forward?.plan.day === r.day && r.forward.plan.inputs === r.id ? r.forward : null;
  const colors = ["#225dcc", "#0b897d"];
  const canvas = $("plot");

  function draw() {
    if (!r || $("workspace").hidden) return;
    const w = canvas.clientWidth, h = canvas.clientHeight, d = window.devicePixelRatio || 1;
    if (w < 80) return;
    canvas.width = w*d;
    canvas.height = h*d;
    const ctx = canvas.getContext("2d");
    ctx.scale(d,d);
    ctx.font = '11px "Segoe UI", sans-serif';
    const lines = [selected(), bench()].map(k => r.results[k].path);
    const n = r.days.length, l = 45, edge = w-7, bottom = h-24, top = 12;
    const x = i => l+(edge-l)*i/Math.max(1,n-1);
    const min = Math.min(0, ...lines[0], ...lines[1]), max = Math.max(0, ...lines[0], ...lines[1]);
    const step = [0.1,0.5,1,2,5,10,20,25,50,100,200,500,1000].find(v => v*5 >= max-min) || Math.ceil((max-min)/5);
    const a = Math.floor(min/step)*step, b = Math.max(a+step,Math.ceil(max/step)*step);
    const y = v => bottom-(bottom-top)*(v-a)/(b-a);
    ctx.lineWidth = 1;
    ctx.textAlign = "right";
    for (let v = a; v <= b+1e-8; v += step) {
      ctx.strokeStyle = Math.abs(v)<1e-7 ? "#b6c6da" : "#edf1f6";
      ctx.beginPath(); ctx.moveTo(l,y(v)); ctx.lineTo(edge,y(v)); ctx.stroke();
      ctx.fillStyle = "#687993"; ctx.fillText(Number(v.toFixed(1))+"%",l-7,y(v)+4);
    }
    const count = Math.max(2,Math.min(6,Math.floor((edge-l)/72)));
    for (let p=0;p<count;p++) {
      const i = Math.round(p*(n-1)/(count-1));
      ctx.textAlign = !p ? "left" : p === count-1 ? "right" : "center";
      ctx.fillText(r.days[i].slice(0,7),x(i),h-4);
    }
    lines.forEach((values,j) => {
      ctx.strokeStyle = colors[j]; ctx.lineWidth = j === 0 ? 1.7 : 1.35;
      ctx.beginPath();
      values.forEach((v,i) => i ? ctx.lineTo(x(i),y(v)) : ctx.moveTo(x(i),y(v)));
      ctx.stroke();
    });
    const i = cursor ?? n-1;
    if (cursor !== null) {
      ctx.setLineDash([4,3]); ctx.strokeStyle = "#72829a"; ctx.lineWidth=1;
      ctx.beginPath(); ctx.moveTo(x(i),top); ctx.lineTo(x(i),bottom); ctx.stroke();
      ctx.setLineDash([]);
    }
    lines.forEach((values,j) => {
      ctx.beginPath(); ctx.arc(x(i),y(values[i]),3.5,0,2*Math.PI);
      ctx.fillStyle = colors[j]; ctx.fill();
    });
    $("probe").textContent = r.days[i]+"　"+pct(lines[0][i])+" / "+pct(lines[1][i]);
    canvas.setAttribute("aria-label","累计净收益，方向键逐日查看。"+r.days[i]+"，"+label(selected())+
      " "+pct(lines[0][i])+"，"+label(bench())+" "+pct(lines[1][i]));
  }

  function overview() {
    const a = r.results[selected()], b = r.results[bench()];
    const fields = [["净收益",pct(a.net)],["相差百分点",num(a.net-b.net)],
      ["最大回撤",num(a.draw)+"%"],["成交笔数",num(a.trades,0)]];
    $("metrics").replaceChildren(...fields.map(([key,value]) => {
      const item=element("div");
      item.append(element("span",key),element("b",value)); return item;
    }));
    $("legend").replaceChildren(element("span",label(selected())),element("span",label(bench())));
    draw();
  }
  function council() {
    const data = r.latest, ticker = $("ticker").value;
    const s = data.stocks[ticker], choice = data.decisions[ticker], paper = currentBook();
    $("signal-date").textContent = data.day+" 收盘信号 · 5 位规则 Agent";
    $("ballots").replaceChildren(...Object.entries(r.agents).map(([id, name]) => {
      const yes = choice.supporters.includes(id), no = choice.critics.includes(id);
      let value = num(s.scores[id])+" bp";
      if (id === "trend") value = pct(s.trend*100);
      if (id === "fundamental") value = s.income == null || s.revision == null ? "资料不足" :
        (s.income > 0 ? "利润升" : s.income < 0 ? "利润降" : "利润平")+
        (s.revision > 0 ? " · 预期升" : s.revision < 0 ? " · 预期降" : " · 预期平");
      const row=element("div",undefined,"vote");
      row.append(element("span",name),element("small",value),
        element("b",yes ? "提名" : no ? "反对" : "未提名",yes ? "yes" : no ? "no" : ""));
      return row;
    }));
    $("verdict").textContent = ticker+" · "+choice.supporters.length+" 票支持，"+choice.critics.length+" 票反对";
    const reason = paper ? "，"+paper.plan.reasons[ticker] : "，尚无当日冻结计划";
    $("decision").textContent = "三模型均值 "+num(s.scores.blend)+" bp。"+choice.verdict+reason+"。";
    const targets = paper && Object.entries(paper.plan.targets.debate).map(([k,q])=>k+" "+q+" 股").join("、");
    $("nominations").textContent = paper ? paper.plan.execute_on+" 模拟目标 · "+(targets || "空仓") :
      "先独立提名，再根据反对票与市场状态决定仓位。";
  }

  const presets = {
    returns:[["5","单边 5 基点"],["0","无费用"],["10","单边 10 基点"],["skip_open","跳过异常开盘日"]],
    prediction:[["forecasts","30 股预测"],["original","原 12 股预测"]],
    segments:[["year","按执行年份"],["phase","按信号日市场状态"]],
    paper:[]
  };
  function table() {
    const key = $("slice").value;
    const grid = $("grid");
    const head=element("thead"), body=element("tbody");
    grid.replaceChildren(head,body);
    function headers(names) {
      const tr=element("tr");
      names.forEach(x => tr.append(element("th",x))); head.append(tr);
    }
    function add(k,values) {
      const tr=element("tr"), cell=element("td"), link=element("button",label(k));
      if (k===selected()) tr.className="selected";
      link.title="在上方查看该方法的净收益曲线";
      link.onclick = () => {
        const old = selected();
        $("strategy").value = k;
        if (bench() === k) $("reference").value = old;
        overview();
        grid.querySelectorAll("tbody tr").forEach(row => row.classList.toggle("selected",row===tr));
      };
      cell.append(link); tr.append(cell);
      for (const val of values) tr.append(element("td",val));
      body.append(tr);
    }
    if (mode === "returns") {
      const data = key === "5" ? r.results : r.sensitivity[key];
      $("hint").textContent = "点击方法名称切换上方曲线。费用选项只改变下表，双边换手为每天买卖额除以前一日权益后累加。"+
        (key === "skip_open" ? "此处取消 2023-01-24 开盘交易，仍按收盘估值。" : "每账户起始 10 万美元，1 基点等于 0.01%。");
      headers(["方法","净收益","最大回撤","平均仓位","成交笔数","费用（美元）","双边换手"]);
      for (const k of methods(data)) {
        const v = data[k];
        add(k,[pct(v.net),num(v.draw)+"%",num(v.invested)+"%",num(v.trades,0),num(v.fees),num(v.turnover,1)+" 倍"]);
      }
    } else if (mode === "prediction") {
      const source=r[key], data=source.table;
      $("hint").textContent = "按 "+source.stocks+" 股同日对照，误差相对 160 日历史均值，负值表示降低。区间以 21 日为块配对重采样。秩相关越高，预测排序与实际越一致。";
      headers(["模型","均方误差变化","95% 区间","均方根误差（基点）","日均秩相关","成熟样本数"]);
      for (const k of methods(data)) {
        const v=data[k].all;
        add(k,[pct(v.gap,3),v.interval?.map(x=>pct(x,3)).join(" 至 ") || "—",
          num(v.rmse_bp),num(v.ic,4),num(v.samples,0)]);
      }
    } else if (mode === "segments") {
      const keys=Object.keys(r.results[selected()].groups).filter(g=>key==="year"?/^\d{4}$/.test(g):!/^\d{4}$/.test(g));
      $("hint").textContent = "各段单独复合组内交易日的净收益，使用单边 5 基点成本。括号内是交易日数。市场状态由信号日标普 500 基金的均线和波动决定。";
      headers(["方法",...keys.map(s=>s+"（"+r.results[selected()].groups[s].days+"）")]);
      for (const k of methods(r.results)) add(k,keys.map(s=>pct(r.results[k].groups[s].net)));
    } else {
      const paper = currentBook();
      if (!paper) {
        $("hint").textContent = "尚无本次实验的独立观察计划。历史回放不会补写此前的交易。";
        return;
      }
      $("hint").textContent = "已观察 "+paper.days+" 个交易日。"+paper.plan.day+" 的目标股数已冻结，待 "+paper.plan.execute_on+
        " 开盘，取得当日日线后复算。目标股数与实际持仓分开显示。";
      headers(["观察账户","当前权益（美元）","累计净收益","已成交笔数","已持有","下次开盘目标"]);
      const positions = obj=>Object.entries(obj).map(([k,n])=>k+" × "+n).join("，") || "空仓";
      for (const k of methods(paper.books)) {
        const v = paper.books[k];
        add(k,[num(v.value),pct(v.net),num(v.trades,0),positions(v.held),positions(paper.plan.targets[k])]);
      }
    }
  }

  function section(next) {
    mode=next;
    $("modes").querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.mode===mode)));
    $("slice").hidden = !presets[mode].length;
    options("slice",presets[mode]);
    table();
  }
  function audit() {
    const c=r.coverage, text=[];
    text.push(["美股日线",c.first+" 至 "+c.last+"，"+c.symbols+" 个标的，核对 "+c.splits+" 次拆股或类似调整。"]);
    for (const [kind,name] of [["income","季度利润同比"],["estimate","同季度预期修订"],["calendar","业绩日历"]]) {
      const field="has_"+kind;
      text.push([name,num(c.counts[kind],0)+" 条记录，最新日期 "+(c.through[kind]||"未知")+"。样本覆盖 "+num(c.shares[field])+"%，当日可用 "+c.available[field]+" 股。"]);
    }
    text.push(["前推验证",r.folds+" 次重估，每 "+r.inputs.step+" 个交易日更新，训练窗 "+num(r.inputs.window,0)+" 日。最近一次训练的已知标签截至 "+r.last_fold.label_end+"。"]);
    text.push(["模型与规则","两种树模型使用相同特征，固定 "+r.inputs.rounds+" 轮。最多持有 4 只，每行业最多 2 只，持仓缓冲降低换手。"]);
    $("sources").replaceChildren(...text.map(([title,desc])=>{
      const a=element("article"); a.append(element("strong",title),element("p",desc)); return a;
    }));
    $("hash").textContent="结果摘要 SHA-256　"+r.result_sha256;
  }

  async function load() {
    try {
      const res=await fetch("/api/us/v2",{cache:"no-store"});
      if (!res.ok) throw new Error("无法读取实验报告，请检查本机服务。");
      r=(await res.json()).report;
      if (!r) throw new Error("本机还没有 V2 实验报告。请在项目目录按「美股 V2 任务」文档导入资料并运行研究。V1 可继续使用。");
      $("workspace").hidden=false;
      $("status").hidden=true;
      $("dates").replaceChildren(element("span",r.days[0]+" 至 "+r.day),
        element("span",num(r.days.length,0)+" 个交易日"),element("span",r.coverage.assets+" 股 + 2 基准"));
      $("regime").textContent=r.day+"　"+r.latest.phase;
      const choices=methods(r.results).map(k=>[k,label(k)]);
      options("strategy",choices,$("strategy").value || "buffer");
      options("reference",choices,$("reference").value || "equal");
      const review = r.latest.decisions;
      const tickers=Object.keys(review).sort((a,b)=>review[b].supporters.length-review[a].supporters.length || a.localeCompare(b));
      options("ticker",tickers.map(k=>[k,k+" · "+review[k].supporters.length+" 票"]),$("ticker").value);
      cursor=null;
      overview(); council(); section(mode); audit();
    } catch (err) {
      $("workspace").hidden=true; $("status").hidden=false;
      $("status").textContent=err.message;
    }
  }
  $("strategy").onchange = $("reference").onchange = () => {overview(); table();};
  $("ticker").onchange=council;
  $("reload").onclick=load;
  $("modes").onclick=event=>{if(event.target.dataset.mode) section(event.target.dataset.mode);};
  $("slice").onchange=table;
  canvas.onpointermove = event=>{
    const rect=canvas.getBoundingClientRect();
    cursor=Math.max(0, Math.min(r.days.length-1,Math.round((event.clientX-rect.left-45)/(rect.width-52)*(r.days.length-1))));
    draw();
  };
  canvas.onpointerleave = ()=>{cursor=null; draw();};
  canvas.onkeydown = event=>{
    if (!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
    event.preventDefault();
    const last=r.days.length-1;
    cursor=event.key === "Home" ? 0 : event.key === "End" ? last :
      Math.min(last,Math.max(0,(cursor ?? last)+(event.key==="ArrowLeft"?-1:1)));
    draw();
  };
  new ResizeObserver(draw).observe(canvas);
  load();
})();
