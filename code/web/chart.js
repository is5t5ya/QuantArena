// Local, dependency-free charts. Dates and times are already in exchange time.
(() => {
  'use strict';

  const GRID = '#e9edf3', TEXT = '#67748a', INK = '#23344d';
  const UP = '#d9394a', DOWN = '#008672', PRICE = '#266bd7';
  const AVERAGES = [[5, '#dc8c0a'], [10, '#3977de'], [20, '#8d63c5']];
  const clamp = (x, lo, hi) => Math.max(lo, Math.min(x, hi));
  const valid = Number.isFinite;
  const fmt = n => valid(n) ? n.toFixed(2) : '—';
  const direction = n => n > 0 ? UP : n < 0 ? DOWN : TEXT;
  const pct = n => (n > 0 ? '+' : '') + n.toFixed(2) + '%';

  function groupKey(date, mode) {
    if (mode === 'month') return date.slice(0, 7);
    if (mode !== 'week') return date;
    // Monday of this trading week, independent of the browser's time zone.
    const day = new Date(date + 'T00:00:00Z');
    day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
    return day.toISOString().slice(0, 10);
  }

  // The feed labels a 60-minute candle by its session end, not by a clock hour.
  function hourEnd(time) {
    const t = time.length === 5 ? time + ':00' : time;
    if (t >= '09:30:00' && t <= '11:30:00') return t <= '10:30:00' ? '10:30' : '11:30';
    if (t >= '13:00:00' && t <= '15:00:00') return t <= '14:00:00' ? '14:00' : '15:00';
    return null;
  }

  const hourStamp = bar => bar.date + ' ' + bar.time;

  function candles(series, mode, trades) {
    const grouped = new Map();
    for (const d of series) {
      if (mode === 'hour') {
        // Corrections to a partial candle replace it; do not add its volume twice.
        grouped.set(hourStamp(d), { ...d, startDate: d.date, fills: [] });
        continue;
      }
      const key = groupKey(d.date, mode);
      const bar = grouped.get(key);
      if (!bar) grouped.set(key, { ...d, startDate: d.date, fills: [] });
      else {
        bar.high = Math.max(bar.high, d.high);
        bar.low = Math.min(bar.low, d.low);
        bar.close = d.close;
        bar.volume = valid(bar.volume) && valid(d.volume) ? bar.volume + d.volume : null;
        bar.date = d.date;
      }
    }
    for (const f of trades) {
      const key = mode === 'hour' ? f.date + ' ' + hourEnd(f.time) : groupKey(f.date, mode);
      grouped.get(key)?.fills.push(f);
    }
    const bars = [...grouped.values()];
    bars.forEach((bar, i) => {
      bar.prev = bars[i - 1]?.close ?? bar.prev ?? null;
      for (const [n] of AVERAGES) {
        const sum = i + 1 >= n ? bars.slice(i + 1 - n, i + 1).reduce((a, b) => a + b.close, 0) : null;
        bar['ma' + n] = sum === null ? null : sum / n;
      }
    });
    return bars;
  }

  // Keep both the 11:30 print and the 13:00 print, even when one is missing.
  function slot(time) {
    const minutes = Number(time.slice(0, 2)) * 60 + Number(time.slice(3, 5));
    if (minutes >= 570 && minutes <= 690) return minutes - 570;
    if (minutes >= 780 && minutes <= 900) return minutes - 780 + 121;
    return -1;
  }

  function minuteBars(intraday, quote, trades) {
    const bars = Array(242).fill(null);
    if (!intraday?.points?.length) return bars;
    const { date } = intraday;
    const prev = intraday.prev > 0 ? intraday.prev :
      quote?.asof?.slice(0, 10) === date && quote.prev > 0 ? quote.prev : null;
    for (const p of intraday.points) {
      const i = slot(p.time);
      if (i >= 0 && p.price > 0) {
        bars[i] = { ...p, time: p.time.slice(0, 5), avg: p.avg > 0 ? p.avg : null, prev, date, fills: [] };
      }
    }
    for (const f of trades) {
      if (f.date === date) bars[slot(f.time)]?.fills.push(f);
    }
    return bars;
  }

  class MarketChart {
    constructor(container, onHover = () => {}, formatPrice = fmt) {
      this.onHover = onHover;
      this.formatPrice = formatPrice;
      this.canvas = document.createElement('canvas');
      this.canvas.tabIndex = 0;
      this.canvas.setAttribute('role', 'img');
      this.canvas.setAttribute('aria-label', '行情图，左右键查看，正负键缩放，双击复位');
      Object.assign(this.canvas.style, {
        display: 'block', width: '100%', height: '100%', cursor: 'crosshair', touchAction: 'pan-y'
      });
      container.replaceChildren(this.canvas);
      this.ctx = this.canvas.getContext('2d');
      this.bars = [];
      this.cursor = null;
      this.pointers = new Map();
      this.bind();
      this.resize = new ResizeObserver(() => this.draw());
      this.resize.observe(container);
    }

    update({ mode = 'day', daily, intraday, hourly, quote, fills, period = 60, cost = null }) {
      const minute = mode === 'minute';
      const hour = mode === 'hour';
      const key = [quote?.code, mode, period, minute ? intraday?.date : ''].join('|');
      const changed = key !== this.key;
      const pinned = this.start + this.count >= this.bars.length;
      const anchor = this.bars[this.start];
      const hovered = this.bars[this.cursor];
      const trades = (fills || []).filter(f => f.date && (!(minute || hour) || f.time) && (!f.code || f.code === quote?.code));
      const oldLength = this.bars.length;
      const series = hour ? hourly : daily;
      this.bars = minute ? minuteBars(intraday, quote, trades) : candles(series || [], mode, trades);
      this.minute = minute;
      this.mode = mode;
      this.key = key;
      this.cost = cost > 0 ? Number(cost) : null;
      this.period = minute ? 242 : Number(period) || this.bars.length;
      if (changed || !this.count) {
        this.reset();
        return;
      }
      if (this.count === oldLength && this.count < this.period) {
        this.count = Math.min(this.period, this.bars.length);
      }
      this.count = Math.min(this.count, this.bars.length);
      const maxStart = this.bars.length - this.count;
      if (pinned) this.start = maxStart;
      else if (hour) {
        const firstStamp = hourStamp(anchor);
        const idx = this.bars.findIndex(b => hourStamp(b) >= firstStamp);
        this.start = idx < 0 ? maxStart : Math.min(idx, maxStart);
      } else if (!minute) this.start = clamp(this.bars.findIndex(b => b.date === anchor.date), 0, maxStart);
      if (hour && hovered) {
        // A rolling response can drop a bar at the left while adding one at the right.
        const index = this.bars.findIndex(b => b.date === hovered.date && b.time === hovered.time);
        const visible = index >= this.start && index < this.start + this.count;
        this.select(visible ? index : null, this.cursorY, true);
      } else if (this.cursor !== null) this.select(this.cursor, this.cursorY, true);
      else this.draw();
    }

    reset() {
      this.count = clamp(this.period || this.bars.length, 0, this.bars.length);
      this.start = this.bars.length - this.count;
      this.select(null, null, true);
    }

    setRange(count, start) {
      this.count = Math.min(this.bars.length, Math.max(this.minute ? 30 : 10, Math.round(count)));
      this.start = clamp(Math.round(start), 0, this.bars.length - this.count);
      this.select(null, null, true);
    }

    zoom(direction, ratio) {
      if (!this.count) return;
      const count = clamp(Math.round(this.count * (direction > 0 ? .78 : 1.28)),
        Math.min(this.minute ? 30 : 10, this.bars.length), this.bars.length);
      if (ratio === undefined) {
        const last = this.minute ? this.bars.findLastIndex(Boolean) : this.bars.length - 1;
        ratio = this.minute && last < this.start + count ? 0 : 1;
      }
      this.setRange(count, this.start + (this.count - count) * ratio);
    }

    pan(delta) { this.setRange(this.count, this.start + delta); }
    destroy() { this.resize.disconnect(); this.canvas.remove(); }

    select(index, y, force = false) {
      if (!this.bars[index]) index = null;
      const changed = this.cursor !== index;
      if (!changed && !force && (index === null || this.cursorY === y)) return;
      this.cursor = index;
      this.cursorY = y;
      this.draw();
      if (changed || (force && index !== null)) this.onHover(this.bars[index] ?? null);
    }

    bind() {
      const c = this.canvas;
      const local = e => {
        const rect = c.getBoundingClientRect();
        return { x: e.clientX - rect.left, y: e.clientY - rect.top };
      };
      const ratio = x => clamp((x - this.left) / this.width, 0, 1);
      const inspect = p => {
        if (p.x < this.left || p.x > this.left + this.width || !this.count) return this.select(null);
        const offset = Math.min(this.count - 1, Math.floor(this.count * ratio(p.x)));
        this.select(this.start + offset, p.y);
      };
      c.addEventListener('wheel', e => {
        if (e.ctrlKey || !this.count || !this.width || !e.deltaY) return;
        e.preventDefault();
        this.zoom(-e.deltaY, ratio(local(e).x));
      }, { passive: false });
      c.addEventListener('dblclick', () => this.reset());
      c.addEventListener('pointerdown', e => {
        if (e.button !== 0 || !this.count || !this.width) return;
        c.setPointerCapture(e.pointerId);
        const p = local(e);
        this.pointers.set(e.pointerId, p);
        this.drag = { x: p.x, start: this.start, count: this.count };
        if (this.pointers.size === 2) {
          const [a, b] = [...this.pointers.values()];
          this.drag.gap = Math.max(1, Math.abs(a.x - b.x));
          this.drag.ratio = ratio((a.x + b.x) / 2);
        } else inspect(p);
      });
      c.addEventListener('pointermove', e => {
        const p = local(e);
        if (!this.pointers.has(e.pointerId)) {
          if (e.pointerType !== 'touch') inspect(p);
          return;
        }
        this.pointers.set(e.pointerId, p);
        if (!this.drag) return;
        const d = this.drag;
        if (this.pointers.size >= 2 && d.gap) {
          const [a, b] = [...this.pointers.values()];
          const size = clamp(d.count * d.gap / Math.max(1, Math.abs(a.x - b.x)),
            Math.min(this.minute ? 30 : 10, this.bars.length), this.bars.length);
          this.setRange(size, d.start + d.ratio * d.count - ratio((a.x + b.x) / 2) * size);
        } else if (Math.abs(p.x - d.x) > 4 && this.count < this.bars.length) {
          c.style.cursor = 'grabbing';
          this.setRange(d.count, d.start + (d.x - p.x) * d.count / this.width);
        } else inspect(p);
      });
      const release = e => {
        this.pointers.delete(e.pointerId);
        this.drag = null;
        c.style.cursor = 'crosshair';
        if (e.type === 'pointercancel') this.select(null);
      };
      c.addEventListener('pointerup', release);
      c.addEventListener('pointercancel', release);
      c.addEventListener('pointerleave', e => {
        if (!this.pointers.size && e.pointerType !== 'touch') this.select(null);
      });
      c.addEventListener('blur', () => this.select(null));
      c.addEventListener('keydown', e => {
        if (!this.count || e.ctrlKey || e.altKey || e.metaKey) return;
        const dir = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0;
        if (dir && e.shiftKey) this.pan(dir * Math.floor(this.count / 3));
        else if (dir) {
          let i = this.cursor === null ? this.start + this.count - 1 : this.cursor + dir;
          const step = this.cursor === null ? -1 : dir;
          while (i >= 0 && i < this.bars.length && !this.bars[i]) i += step;
          if (this.bars[i]) {
            this.start = clamp(this.start, i - this.count + 1, i);
            this.select(i, null);
          }
        } else if (e.key === '+' || e.key === '=') this.zoom(1);
        else if (e.key === '-') this.zoom(-1);
        else if (e.key === 'End' || e.key === 'Escape') this.reset();
        else return;
        e.preventDefault();
      });
    }

    draw() {
      const cv = this.canvas, ctx = this.ctx;
      const fmt = this.formatPrice;
      const w = cv.clientWidth, h = cv.clientHeight;
      if (!w || !h) return;
      const px = window.devicePixelRatio || 1;
      if (cv.width !== Math.round(w * px) || cv.height !== Math.round(h * px)) {
        cv.width = Math.round(w * px);
        cv.height = Math.round(h * px);
      }
      ctx.setTransform(px, 0, 0, px, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.textBaseline = 'middle';
      ctx.lineJoin = 'round';
      const tiny = w < 420;
      const font = (size = tiny ? 11 : 12, weight = 400) => {
        ctx.font = weight + ' ' + size + 'px Arial, "PingFang SC", "Microsoft YaHei", sans-serif';
      };
      font();
      const text = (value, x, y, color = TEXT, align = 'left') => {
        ctx.textAlign = align;
        ctx.fillStyle = color;
        ctx.fillText(value, x, y);
      };
      const box = (x, y, width, height, color) => {
        ctx.fillStyle = color;
        ctx.fillRect(x, y, width, height);
      };
      const line = (x1, y1, x2, y2, color, size = 1, dash = []) => {
        ctx.beginPath();
        ctx.setLineDash(dash);
        ctx.strokeStyle = color;
        ctx.lineWidth = size;
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        ctx.setLineDash([]);
      };
      const slice = this.bars.slice(this.start, this.start + this.count);
      const shown = slice.filter(Boolean);
      const scaleBars = shown.length ? shown : this.bars.filter(Boolean);
      if (!scaleBars.length) {
        this.width = 0;
        text(this.minute ? '暂无当日分时数据' : this.mode === 'hour' ? '暂无 60 分钟 K 线数据' : '暂无 K 线数据', w / 2, h / 2, TEXT, 'center');
        return;
      }
      const minute = this.minute;
      const hour = this.mode === 'hour';
      const last = shown.at(-1);
      const active = this.bars[this.cursor];
      const selected = active || last;
      const prev = minute ? scaleBars[0].prev : null;
      const domain = minute ? scaleBars.flatMap(b => [b.price, b.avg]) :
        scaleBars.flatMap(b => [b.low, b.high, b.ma5, b.ma10, b.ma20]);
      const values = domain.filter(valid);
      if (this.cost) values.push(this.cost);
      let min = Math.min(...values), max = Math.max(...values);
      const divisions = h < 300 ? 4 : 6;
      if (prev) {
        const half = Math.max(.03, .001 * prev, prev - min, max - prev) * 1.12;
        min = prev - half;
        max = prev + half;
      } else {
        const pad = Math.max(.035, max * .0008, (max - min) * .10);
        max += pad;
        min -= pad;
      }
      if (min < 0) min = 0;
      const measure = value => Math.ceil(ctx.measureText(value).width);
      const left = this.left = Math.max(42, measure(fmt(max)) + 9);
      const right = w - (prev ? measure(pct((max / prev - 1) * 100)) + 10 : 9);
      this.width = right - left;
      if (this.width < 18 || h < 160) return;
      const top = 34, base = h - 27, bottom = Math.round(top + (base - top) * .735);
      const volTop = bottom + 26;
      const step = this.width / slice.length;
      const x = i => left + (i + .5) * step;
      const y = v => top + (max - v) / (max - min) * (bottom - top);
      const mouseY = active && this.cursorY >= top && this.cursorY <= bottom ? this.cursorY : null;
      const focusY = active ? mouseY ?? y(active.price ?? active.close) : null;
      const current = last?.price ?? last?.close;
      const priceY = active ? focusY : valid(current) ? y(current) : null;
      const priceValue = active ? max - (focusY - top) * (max - min) / (bottom - top) : current;
      const priceColor = active ? INK : direction(current - (last?.prev ?? last?.open ?? current));
      const volumeMax = Math.max(0, ...scaleBars.map(b => b.volume || 0));
      const volumeHeight = v => volumeMax ? v / volumeMax * (base - volTop) : 0;
      const factor = volumeMax >= 1e8 ? 1e8 : volumeMax >= 1e4 ? 10000 : 1;
      const unit = factor === 1e8 ? '亿股' : factor === 1e4 ? '万股' : '股';
      const displayVolume = v => valid(v) ? (v / factor).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) : '—';

      // Axis ticks share one x geometry across the two panes.
      const ticks = [];
      if (minute && this.count === 242) {
        ticks.push([0, '09:30'], [120.5, '11:30/13:00'], [241, '15:00']);
        if (this.width > 360) ticks.push([60, '10:30'], [181, '14:00']);
      } else if (hour) {
        const oneDay = slice[0].date === last.date && step >= 53;
        const spacing = measure('12/31 15:00') + 22;
        const n = oneDay ? slice.length : Math.min(slice.length, Math.max(1, Math.floor(this.width / spacing)));
        for (let j = 0; j < n; j++) {
          const i = n === 1 ? slice.length - 1 : Math.round(j * (slice.length - 1) / (n - 1));
          const prefix = oneDay && j ? '' : slice[i].date.slice(5).replace('-', '/') + ' ';
          ticks.push([i, prefix + slice[i].time]);
        }
      } else {
        const n = Math.min(slice.length, Math.max(2, Math.floor(this.width / (minute ? 80 : 98)) + 1));
        for (let j = 0; j < n; j++) {
          const i = n === 1 ? 0 : Math.round(j * (slice.length - 1) / (n - 1));
          const k = this.start + i;
          if (minute) {
            const stamp = k <= 120 ? 570 + k : 780 + k - 121;
            ticks.push([i, String(Math.floor(stamp / 60)).padStart(2, '0') + ':' + String(stamp % 60).padStart(2, '0')]);
          } else {
            const d = slice[i].date;
            const long = this.mode !== 'day' && slice.length > 26;
            ticks.push([i, long ? d.slice(0, 7) : d.slice(5).replace('-', '/')]);
          }
        }
      }
      const stamp = active ? (minute ? active.time : hour ? hourStamp(active) : active.date) : '';
      const stampWidth = measure(stamp) + 14;
      const stampX = active ? clamp(x(this.cursor - this.start) - stampWidth / 2, 0, w - stampWidth) : 0;
      for (const [i, label] of ticks) {
        const xx = clamp(x(i), left, right);
        const half = measure(label) / 2;
        const pos = clamp(xx, half + 2, w - 2 - half);
        if (i > 0 && i < slice.length - 1) {
          line(xx, top, xx, bottom, GRID);
          line(xx, volTop, xx, base, GRID);
        }
        if (!active || pos + half + 4 < stampX || pos - half - 4 > stampX + stampWidth) {
          text(label, pos, base + 15, TEXT, 'center');
        }
      }
      for (let i = 0; i <= divisions; i++) {
        const value = max - (max - min) * i / divisions;
        const yy = y(value);
        const ref = prev && Math.abs(value - prev) < .00001;
        line(left, yy, right, yy, ref ? '#97a6bb' : GRID, 1, ref ? [4, 4] : []);
        const color = prev && !ref ? direction(value - prev) : TEXT;
        if (priceY === null || Math.abs(priceY - yy) > 15) text(fmt(value), left - 8, yy, color, 'right');
        if (prev) text(pct(ref ? 0 : (value / prev - 1) * 100), right + 7, yy, color);
      }
      line(left, volTop, right, volTop, GRID);
      line(left, base, right, base, GRID);
      text(usageLabel(volumeMax), left - 8, volTop + 7, TEXT, 'right');
      text('0', left - 8, base - 4, TEXT, 'right');
      function usageLabel(v) {
        if (!v) return '';
        const num = v / factor;
        return num < 10 ? num.toFixed(2) : num < 100 ? num.toFixed(1) : String(Math.round(num));
      }

      // Clip chart geometry to the plot, never the labels.
      ctx.save();
      ctx.beginPath();
      ctx.rect(left, top - 4, this.width, base - top + 4);
      ctx.clip();
      const bodyWidth = Math.min(25, Math.max(.8, step * (minute ? .84 : .66)));
      if (hour && last?.provisional) {
        const shade = Math.min(step, bodyWidth + 10);
        box(x(slice.length - 1) - shade / 2, top, shade, bottom - top, '#266bd710');
      }
      const curve = (key, color, width, fill = false) => {
        let begin = -1;
        const finish = end => {
          if (begin < 0) return;
          if (begin === end) {
            ctx.beginPath();
            ctx.arc(x(end), y(slice[end][key]), 1.7, 0, Math.PI * 2);
            ctx.fillStyle = color;
            ctx.fill();
          } else {
            ctx.lineWidth = width;
            ctx.strokeStyle = color;
            ctx.stroke();
            if (fill) {
              ctx.lineTo(x(end), bottom);
              ctx.lineTo(x(begin), bottom);
              ctx.closePath();
              const gradient = ctx.createLinearGradient(0, top, 0, bottom);
              gradient.addColorStop(0, '#387af529');
              gradient.addColorStop(1, '#387af503');
              ctx.fillStyle = gradient;
              ctx.fill();
            }
          }
          begin = -1;
        };
        slice.forEach((b, i) => {
          if (!valid(b?.[key])) return finish(i - 1);
          if (begin < 0) {
            begin = i;
            ctx.beginPath();
            ctx.moveTo(x(i), y(b[key]));
          } else ctx.lineTo(x(i), y(b[key]));
        });
        finish(slice.length - 1);
      };
      if (minute) {
        curve('price', PRICE, 1.65, true);
        curve('avg', AVERAGES[0][1], 1.25);
      }
      let preceding = prev;
      slice.forEach((b, i) => {
        if (!b) return;
        const xx = x(i);
        const color = minute ? direction(b.price - (preceding ?? b.price)) : direction(b.close - b.open);
        if (minute) preceding = b.price;
        else {
          const high = y(Math.max(b.open, b.close));
          const delta = Math.max(1.15, Math.abs(y(b.open) - y(b.close)));
          line(xx, y(b.high), xx, y(b.low), color, Math.min(1.15, bodyWidth));
          box(xx - bodyWidth / 2, high, bodyWidth, delta, color);
        }
        if (b.volume > 0) {
          const vh = Math.max(.8, volumeHeight(b.volume));
          ctx.globalAlpha = minute ? .77 : .71;
          box(xx - bodyWidth / 2, base - vh, bodyWidth, vh, color);
          ctx.globalAlpha = 1;
        }
      });
      if (!minute) {
        for (const [n, color] of AVERAGES) curve('ma' + n, color, 1.45);
      }
      if (this.cost) line(left, y(this.cost), right, y(this.cost), '#925dad', 1.2, [5, 3]);
      if (last && !active) {
        line(left, priceY, right, priceY, priceColor + '75', 1, [2, 3]);
        if (minute) {
          const i = slice.lastIndexOf(last);
          ctx.beginPath();
          ctx.arc(x(i), priceY, 3, 0, Math.PI * 2);
          ctx.fillStyle = PRICE;
          ctx.fill();
        }
      }
      slice.forEach((b, i) => {
        if (!b?.fills.length) return;
        const xx = clamp(x(i), left + 6, right - 6);
        for (const side of new Set(b.fills.map(f => f.side))) {
          const buy = side === 'buy', sign = buy ? 1 : -1;
          const yy = y(minute ? b.price : buy ? b.low : b.high) + 4 * sign;
          ctx.beginPath();
          ctx.moveTo(xx, yy);
          ctx.lineTo(xx + 5, yy + 8 * sign);
          ctx.lineTo(xx - 5, yy + 8 * sign);
          ctx.closePath();
          ctx.lineWidth = 1.6;
          ctx.strokeStyle = '#fff';
          ctx.stroke();
          ctx.fillStyle = buy ? UP : DOWN;
          ctx.fill();
        }
      });
      ctx.restore();

      // Legend follows the inspected bar; the rest of the series is unchanged.
      const items = minute ? [['价格', selected?.price, PRICE], ['均价', selected?.avg, AVERAGES[0][1]]] :
        AVERAGES.map(([n, color]) => ['MA' + n, selected?.['ma' + n], color]);
      if (this.cost) items.push(['成本', this.cost, '#925dad']);
      const space = items.reduce((n, [name, v]) => n + measure(name + ' ' + fmt(v)), 0);
      const swatch = w >= space + items.length * 24 + 12 ? 14 : 0;
      const gap = clamp((w - space - items.length * swatch - 12) / items.length, 5, 18);
      let lx = 4;
      for (const [name, value, color] of items) {
        const str = name + ' ' + fmt(value);
        if (lx + measure(str) > w) {
          if (name === '成本') text(str, right, bottom + 13, color, 'right');
          continue;
        }
        if (swatch) {
          line(lx, 11, lx + 10, 11, color, 2, name === '成本' ? [4, 2] : []);
          lx += swatch;
        }
        text(str, lx, 11, swatch ? INK : color);
        lx += measure(str) + gap;
      }
      const volumeLabel = '成交量  ' + displayVolume(selected?.volume) + ' ' + unit;
      text(volumeLabel, left, bottom + 13, TEXT);
      if (hour && selected?.provisional) {
        text('暂估', left + measure(volumeLabel) + 10, bottom + 13, PRICE);
      }
      if (!shown.length) text('此时段无分时数据', (left + right) / 2, (top + bottom) / 2 - 12, TEXT, 'center');

      if (active) {
        const xx = x(this.cursor - this.start);
        line(xx, top, xx, base, '#73849f', 1, [4, 3]);
        line(left, focusY, right, focusY, '#73849f', 1, [4, 3]);
        box(stampX, base + 4, stampWidth, 21, INK);
        text(stamp, stampX + stampWidth / 2, base + 15, '#fff', 'center');
        const trades = active.fills;
        if (trades.length) {
          const f = trades[0];
          const desc = (f.side === 'buy' ? '买入 ' : '卖出 ') + f.qty + ' 股 · ' + fmt(f.price) +
            (f.currency === 'USD' ? ' 美元' : ' 元') +
            (trades.length > 1 ? ' 等 ' + trades.length + ' 笔' : '');
          const tw = measure(desc) + 16;
          const tx = clamp(xx + 10 + tw > right ? xx - tw - 10 : xx + 10, 0, w - tw);
          const ty = focusY < (top + bottom) / 2 ? bottom - 28 : top + 6;
          box(tx, ty, tw, 24, INK);
          text(desc, tx + 8, ty + 12, '#fff');
        }
      }
      if (priceY !== null) {
        box(0, priceY - 9, left - 2, 18, priceColor);
        text(fmt(priceValue), (left - 2) / 2, priceY, '#fff', 'center');
      }
    }
  }

  window.MarketChart = MarketChart;
})();
