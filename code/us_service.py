"""美股日终研究与前瞻账户。独立的美元数据目录，浏览器查询不触发撮合。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from http.client import HTTPException
import logging
from pathlib import Path
from threading import Event

from agent import us_forward as forward, us_research as research
from agent.research import fingerprint
from core import us_book as cash
from core.files import dump, load
from markets import us, us_calendar as cal, us_evidence as sources
from markets.us_symbols import ISSUERS, SYMBOLS


class USDesk:
    def __init__(self, home):
        self.home = Path(home)
        self.data = self.home/"data"/"us"
        self.root = self.home/"runs"/"us"/research.VERSION
        self.ledger = self.root/"ledger.json"
        self.state = None
        self.history = None
        self.warning = ""
        self.message = "正在核对美股日线和美元账户"
        self.wake = Event()
        self.collecting = None
        self.arrived = {}
        self.awaiting = []

    def _save(self, state):
        dump(self.ledger, state)
        self.state = state

    def _read(self):
        settings = load(self.data/"settings.local", {})
        if settings.get("proxy_port"):
            sources.use_local_proxy(settings["proxy_port"])
        state = load(self.ledger, None)
        if state is None:
            if (self.root/"decisions").exists():
                raise ValueError("已记录美股计划但账本缺失，暂停初始化")
            state = forward.empty()
        if state["version"] != research.VERSION or state["books"].keys() != research.LIVE.keys():
            raise ValueError("美股账本版本不匹配")
        self.state = state

    def _saved_panel(self, day):
        data = load(self.data/"closes"/(day+".json"), None)
        if data is not None and (data["day"] != day or fingerprint(data["series"]) != data["sha256"]):
            raise ValueError("美股归档摘要不匹配")
        return data

    def _panel(self, day, wall):
        data = self._saved_panel(day)
        if data is None:
            if self.collecting != day:
                self.collecting, self.arrived, self.awaiting = day, {}, []
            dates = research.session_dates(day)
            missing = [k for k in SYMBOLS if k not in self.arrived]
            self.message = f"正在核对 {day} 的 {len(missing)} 组美股日线"
            faults = []
            with ThreadPoolExecutor(4) as pool:
                requests = {k:pool.submit(us.history, k, wall) for k in missing}
                for k, request in requests.items():
                    try:
                        raw = request.result()
                        rows = research.closed_rows(k, raw, dates)
                    except (OSError, HTTPException, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
                        if type(exc) is ValueError and str(exc).startswith(k+" "):
                            faults.append(str(exc))
                        else:
                            faults.append(k+" 行情暂不可用")
                    else:
                        self.arrived[k] = (rows, sources.utc().isoformat())
            if faults:
                pending = [k for k in missing if k not in self.arrived]
                if pending != self.awaiting:
                    logging.info("等待 %s 美股日线 %s", day, ", ".join(faults))
                self.awaiting = pending
                self.warning = ""
                self.message = (f"{day} 美股日线已到齐 {len(self.arrived)}/{len(SYMBOLS)} 组，等待 "
                                + "、".join(pending) + "。"+faults[0]+"，暂不冻结新计划。")
                return None
            series = {k:self.arrived[k][0] for k in SYMBOLS}
            data = dict(day=day, series=series, sha256=fingerprint(series), received=sources.utc().isoformat(),
                        collected_at={k:self.arrived[k][1] for k in SYMBOLS})
            dump(self.data/"closes"/(day+".json"), data)
        self.collecting, self.arrived, self.awaiting = None, {}, []
        return data

    def _mark(self, snapshot):
        if self.state["marked"] == snapshot["day"]:
            return
        state = deepcopy(self.state)
        forward.close(state, snapshot["series"])
        self._save(state)

    def _freeze(self, snapshot):
        day = snapshot["day"]
        plan = self.state["plan"]
        if plan and plan["day"] == day:
            return
        self.message = "正在核对季度净利润、相关新闻和美债利率"
        path = self.root/"decisions"/(day+".json")
        state = deepcopy(self.state)
        saved = load(path, None)
        if saved:
            if saved["day"] != day or saved["sha256"] != snapshot["sha256"]:
                raise ValueError("已冻结的美股决策与日线不一致")
            state.update(plan=saved, status="pending")
        else:
            evidence = sources.collect(day)
            stamp = sources.utc()
            if forward.local(stamp) >= cal.opening(cal.shift(day)):
                return
            decision = forward.freeze(state, snapshot["series"], evidence, stamp)
            if forward.local(sources.utc()) >= cal.opening(decision["execute_on"]):
                return
            decision["sha256"] = snapshot["sha256"]
            dump(path, decision)
        self._save(state)

    def _saved_replay(self, snapshot):
        day = snapshot["day"]
        data = load(self.root/"history"/(day+".json"), None)
        if data is not None and (data.get("version") != research.VERSION or data.get("end") != day
                                 or data.get("sha256") != snapshot["sha256"]):
            raise ValueError("历史实验与美股日线不一致")
        return data

    def _research(self, snapshot):
        data = self._saved_replay(snapshot)
        if data is None:
            self.message = "正在滚动回放 240 个交易日"
            data = research.replay(snapshot["series"])
            if data["end"] != snapshot["day"]:
                raise ValueError("历史实验与美股日线不一致")
            data.update(sha256=snapshot["sha256"], version=research.VERSION)
            dump(self.root/"history"/(snapshot["day"]+".json"), data)
        self.history = data

    def _market(self):
        try:
            bars = us.batch()
        except (OSError, HTTPException, ValueError):
            # 盘中重启后，报价未就绪也能查看上次回放。此处只读，不重跑、不撮合。
            if self.history is None and self.state["marked"]:
                snapshot = self._saved_panel(self.state["marked"])
                if snapshot is not None:
                    self.history = self._saved_replay(snapshot)
            raise
        state = deepcopy(self.state)
        execution = forward.quotes(state, bars, sources.utc())
        if execution:
            state["last_execution"] = execution
        self._save(state)
        if execution:
            dump(self.root/"executions"/(execution["day"]+".json"), execution)

    def tick(self):
        if self.state is None:
            self._read()
        wall = forward.local(sources.utc())
        clock = cal.clock(wall)
        day = clock["last"]
        if day < self.state["marked"]:
            raise ValueError("美股日期倒退，保留原有账户")
        if self.state["status"] == "pending":
            state = deepcopy(self.state)
            if forward.expire(state, wall):
                self._save(state)
        market = clock["phase"] == "交易中"
        can_freeze = wall < cal.opening(clock["next"])
        needs_plan = can_freeze and (self.state["plan"] or {}).get("day") != day
        # 先核算已预先冻结的开盘委托，避免历史回放阻塞开盘。
        if market and self.state["marked"] == day:
            self._market()
        if needs_plan or not self.history or self.history["end"] != day or self.state["marked"] != day:
            snapshot = self._panel(day, wall)
            if snapshot is None:
                remaining = (cal.opening(clock["next"])-forward.local(sources.utc())).total_seconds()
                return 60 if 0 < remaining <= 1800 else 300
            self._mark(snapshot)
            if needs_plan:
                self._freeze(snapshot)
            self._research(snapshot)
            if market and not self.state["stamp"].startswith(clock["day"]):
                self._market()
        self.warning = self.message = ""
        if market:
            return 30 if self.state["status"] == "pending" else 60
        # 不因盘前长等待错过开盘，不在提前收市日等到正常收盘时间。
        wall = forward.local(sources.utc())
        edge = (cal.closing(clock["day"])+timedelta(minutes=20)
                if clock["phase"] == "收盘核对" else cal.opening(clock["next"]))
        return max(1, min(180, (edge-wall).total_seconds()))

    def run(self):
        while True:
            try:
                wait = self.tick()
            except Exception as exc:
                if type(exc) is not ValueError or str(exc) != self.warning:
                    logging.exception("美股研究更新未完成")
                self.warning = str(exc) if type(exc) is ValueError else "美股数据更新失败，保留最近记录"
                self.message = ""
                wait = 30 if self.state and self.state["status"] == "pending" else 90
            self.wake.wait(wait)
            self.wake.clear()

    def study(self):
        # 只读已有调研中登记的方法与文献，成绩单独取自美股回放。
        try:
            row = load(self.home/"runs"/"cn"/"frontier"/"latest.json", {})
            if not row:
                return None
            return {key:row.get(key) for key in ("day","method","sources","hypothesis","limits")}
        except (OSError, ValueError, AttributeError):
            return None

    def missed(self, state):
        """只读已冻结的历史计划。即使当日没启动过服务，也不推定开盘成交。"""
        out = []
        for day in reversed(state["skipped"][-5:]):
            item = dict(day=day, orders={}, frozen_at=None, open_bjt=forward.beijing_open(day))
            try:
                previous = cal.shift(day, -1)
                saved = load(self.root/"decisions"/(previous+".json"), {})
                if saved.get("execute_on") == day and saved.get("day") == previous:
                    item.update(orders=saved["orders"], frozen_at=saved["frozen_at"])
            except (OSError, KeyError, AttributeError, ValueError):
                logging.warning("无法核对 %s 的美股过期计划", day)
            out.append(item)
        return out

    def view(self):
        wall = forward.local(sources.utc())
        try:
            clock = cal.clock(wall)
        except ValueError:
            clock = dict(day=wall.date().isoformat(), phase="待补日历", last="", next="", close=None)
        state, history = self.state, self.history
        return dict(clock=clock, now=wall.isoformat(" "), version=research.VERSION,
                    names=SYMBOLS, sectors={k:v[1] for k,v in ISSUERS.items()},
                    methods=research.LIVE, experiments=research.HISTORY, currency="USD",
                    initial=cash.START/100, cost_bp=cash.COST_BP, message=self.message,
                    warning=self.warning, study=self.study(), history=history, awaiting=self.awaiting,
                    missed=self.missed(state) if state else [],
                    live=forward.display(state) if state and state["marked"] else None)
