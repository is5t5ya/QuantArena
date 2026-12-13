"""只从当时的日终档案生成实验报告，不读取当前持仓。"""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from agent.planner import POOL, VERSION as BASELINE
from agent.committee import decide
from agent.replay import REPLAY_VERSION, replay
from core.files import dump, load

VERSION = "arena-v1"
BJT = timezone(timedelta(hours=8))


def stamp():
    return datetime.now(BJT).replace(tzinfo=None,microsecond=0).isoformat(" ")


def data_for(home, day):
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError("需要标准归档日期")
    snap = load(Path(home)/"data"/"snapshots"/(day+".json"),None)
    if not snap:
        raise ValueError("没有该日归档")
    series,quotes = {},{}
    for c in POOL:
        rows = [b for b in snap["daily"].get(c,[]) if b["date"]<=day]
        q = snap["state"]["quotes"].get(c)
        if (not rows or rows[-1]["date"]!=day or not q or q["code"]!=c
                or q["asof"][:10]!=day or q["asof"][11:16]<"15:00"):
            raise ValueError("归档的收盘行情不完整")
        series[c],quotes[c] = rows,q
    return series,quotes


def root(home):
    return Path(home)/"runs"/"cn"/"arena"/VERSION


def report_path(home, day):
    """只区分历史回放算法，保留旧 history.json 与已冻结的前瞻账户。"""
    return root(home)/day/f"history-{REPLAY_VERSION}.json"


def fingerprint(series):
    return hashlib.sha256(json.dumps(series,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def research(home,day):
    path = report_path(home, day)
    cached = load(path,None)
    if cached:
        return cached
    series,quotes = data_for(home,day)
    result = replay(series,{},day,decide)
    accounts = result.pop("accounts")
    # 末日按当时实际归档的收盘报价再次校验，尚未执行的计划不计入净值。
    result["items"] = decide(series,quotes,accounts,day)
    result.update(status="ready",date=day,created_at=stamp(),version=VERSION,
                  baseline=BASELINE,input_sha256=fingerprint(series))
    dump(path,result)
    return result


def review_archive(home, day, executable="codex"):
    """明确启用后才调用模型。每天一份，失败不改变已登记的决策。"""
    from agent.llm_review import review
    path = root(home)/day/"review.json"
    if path.exists():
        return load(path,None)
    series,quotes = data_for(home,day)
    accounts = {k:dict(positions=[],total=100000) for k in ("ridge","vote","debate","equal")}
    evidence = [row for row in decide(series,quotes,accounts,day) if row["score_bp"] is not None]
    result = review(evidence,path.parent,executable)
    result.update(date=day,created_at=stamp())
    dump(path,result)
    return result
