"""量化对照实验。收盘做决策，下一交易日开盘模拟成交，逐日收盘盯市。"""

from contextlib import ExitStack
from datetime import datetime, time

from core.book import Book, INITIAL


NAMES = {"ridge": "岭回归", "vote": "独立投票", "debate": "多空博弈", "equal": "等权基准"}
WARMUP = 102
REPLAY_VERSION = "v2"
EXECUTION_NOTE = ("缺少逐日开盘记录时，按正开盘价近似撮合，以代码代替历史名称。"
                  "日线无法确认开盘流动性、盘中复牌或当时的特殊证券状态。")


def rebalance(book, targets, quotes, at, tag):
    """按目标股数先卖后买。省略无变化的标的，未受理的申请也返回具体原因。"""
    state = book.snapshot(quotes, at)
    held = {p["code"]: p["qty"] for p in state["positions"]}
    existing, pending = {}, set()
    for order in state["orders"]:
        if order["status"] == "pending":
            if order["created_at"][:10] < at.date().isoformat():
                order = book.cancel(order["id"], at)
            else:
                pending.add(order["code"])
        existing[order["request_id"]] = order

    changes = []
    for code, target in targets.items():
        qty = held.get(code, 0)
        valid = type(target) is int and target >= 0 and target % 100 == 0
        oid = f"{tag}-{code}"
        old = existing.get(oid)
        if old:
            # 重跑已成交批次时，用委托前的持股数核对原目标，不能再次加仓。
            qty = sum(f["qty"] if f["side"] == "buy" else -f["qty"]
                      for f in state["fills"] if f["code"] == code
                      and f["id"] < old["id"] and f["updated_at"] <= old["created_at"])
        if valid and target == qty and not old:
            continue
        changes.append(dict(code=code, target=target, qty=qty, delta=target-qty if valid else 0,
                            request_id=oid, order_id=None, status="rejected", reason="",
                            price=None, fee=0))

    # 同方向内保留决策器的原有顺序。未成交卖单不提供可用现金。
    changes.sort(key=lambda row: row["delta"] > 0)
    for row in changes:
        code, delta, oid = row["code"], row["delta"], row["request_id"]
        order = existing.get(oid)
        side = "buy" if delta > 0 else "sell"
        if order:
            if order["side"] != side or order["qty"] != abs(delta):
                row["reason"] = "同一批次的原始目标不一致，未重复提交"
                continue
        elif not delta:
            row["reason"] = "目标持仓须为非负整数且按 100 股取整"
            continue
        elif code in pending:
            row["reason"] = "同标的当日已有未成交委托，先核对原委托"
            continue
        elif not quotes.get(code):
            row["reason"] = "该时点无可用报价，跳过委托"
            continue
        elif not (quotes[code].get("volume") or 0) > 0:
            row["reason"] = "停牌或无成交量，跳过委托"
            continue
        else:
            try:
                order = book.submit(code, side, abs(delta), quotes, at, oid)
            except ValueError as exc:
                row["reason"] = str(exc)
                continue
        row.update(order_id=order["id"], status=order["status"], reason=order["reason"],
                   price=order["price"], fee=order["fee"])
    return changes


def _quotes(today, hist, statuses, at, opening):
    """开盘仅使用当时的价格和状态。量取 1 表示允许模拟，不代表真实成交量。"""
    quotes = {}
    for code, row in today.items():
        if not hist[code]:
            continue
        status = statuses.get(code, {})
        if opening:
            if not status.get("tradable", True):
                continue
        elif not (row.get("volume") or 0) > 0:
            continue
        price = row["open"] if opening else row["close"]
        if price <= 0:
            continue
        quotes[code] = dict(
            code=code, name=status.get("name") or code, price=price, open=row["open"],
            high=price if opening else row["high"], low=price if opening else row["low"],
            prev=hist[code][-1]["close"], volume=1 if opening else row["volume"],
            asof=at.isoformat(" "), source="日线开盘模拟" if opening else "日线收盘估值")
    return quotes


def replay(series, names, day, decide, window=60, *, labels=None):
    """window 为已完成交易日数，另含期初零点。旧参数 names 仅保留调用兼容性。

    可选日线字段 opening 存放北京时间 asof（YYYY-MM-DD HH:MM:SS）、名称 name、是否可交易 tradable。
    仅采用截至 09:30 已知的状态，不能将归档末日的名称倒填到过去。
    """
    if type(window) is not int or window < 1:
        raise ValueError("回放窗口须为正整数")
    labels = NAMES if labels is None else labels
    # 取交易日并集。单一股票缺一天不能让其他策略跳到次次日才执行。
    calendar, statuses = {}, {}
    for code, rows in series.items():
        for row in rows:
            d = row["date"]
            if d <= day:
                slot = calendar.setdefault(d, {})
                if code in slot:
                    raise ValueError(f"{code} 在 {d} 的日线重复")
                if "opening" in row:
                    # 状态独立于量价序列，迟到的证据也不能通过历史行流入决策器。
                    row = row.copy()
                    status = row.pop("opening")
                    known = datetime.fromisoformat(status["asof"])
                    if (known.tzinfo is None and known.isoformat(" ") == status["asof"]
                            and known.date().isoformat() == d
                            and known.time() <= time(9, 30)):
                        statuses.setdefault(d, {})[code] = status
                slot[code] = row

    dates = sorted(calendar)
    if len(dates) < WARMUP:
        raise ValueError(f"截至 {day} 至少需要 {WARMUP} 个交易日的历史日线")
    start = max(WARMUP - 1, len(dates) - window - 1)
    hist = {code: [] for code in series}
    for d in dates[:start]:
        for code, row in calendar[d].items():
            hist[code].append(row)

    initial = INITIAL / 100
    curves = {key: [] for key in labels}
    peaks = dict.fromkeys(labels, initial)
    drawdowns = dict.fromkeys(labels, 0.0)
    skipped = dict.fromkeys(labels, 0)
    targets = {}
    with ExitStack() as stack:
        books = {}
        for key in labels:
            books[key] = Book(":memory:")
            stack.callback(books[key].close)

        for d in dates[start:]:
            today = calendar[d]
            status = statuses.get(d, {})
            opening = datetime.fromisoformat(d + " 09:30:00")
            closing = datetime.fromisoformat(d + " 15:00:00")
            if targets:
                quotes = _quotes(today, hist, status, opening, True)
                for key, book in books.items():
                    orders = rebalance(book, targets[key], quotes, opening, f"{key}-{d}")
                    for order in orders:
                        if order["status"] == "pending":
                            # 日线没有第二次可验证的成交机会，封板等未成交意向当日作废。
                            book.cancel(order["order_id"], closing)
                        if order["status"] != "filled":
                            skipped[key] += 1

            close_quotes = _quotes(today, hist, status, closing, False)
            for code, row in today.items():
                hist[code].append(row)
            accounts = {key: book.snapshot(close_quotes, closing) for key, book in books.items()}
            for key, a in accounts.items():
                peaks[key] = max(peaks[key], a["total"])
                drawdowns[key] = max(drawdowns[key], 1 - a["total"] / peaks[key])
                curves[key].append(dict(date=d, value=a["return_pct"]))

            # 本日收盘决策留到下一次循环。末日仅输出计划。
            visible = {code: [dict(bar) for bar in bars] for code, bars in hist.items()}
            items = decide(visible, close_quotes, accounts, d)
            targets = {
                key: {i["code"]: i["targets"][key] for i in items
                      if i["code"] in close_quotes and len(hist[i["code"]]) >= WARMUP}
                for key in labels
            }

    strategies = []
    for key, a in accounts.items():
        strategies.append(dict(
            id=key, name=labels[key], total=a["total"], return_pct=a["return_pct"],
            max_drawdown_pct=round(100 * drawdowns[key], 4), curve=curves[key],
            trades=len(a["fills"]), fees=round(sum(f["fee"] for f in a["fills"]), 2),
            skipped=skipped[key]))
    return dict(start=dates[start], days=len(dates)-start-1, initial=initial,
                replay_version=REPLAY_VERSION, execution_note=EXECUTION_NOTE,
                strategies=strategies, items=items, accounts=accounts)
