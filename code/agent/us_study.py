"""把每日调研与当时最新的美元历史实验配对。绝不读取 A 股绩效或修改前瞻计划。"""
from datetime import date
from pathlib import Path

from agent import us_research as research
from core.files import load, dump
from markets import us_calendar as calendar
from markets.us_symbols import POOL


def record(home, study, wall):
    """wall 为纽约当地时间。严格要求紧邻的完整收盘，休市时可复用同一份输入。"""
    study_day, method = study["day"], study["method"]
    if date.fromisoformat(study_day).isoformat() != study_day:
        raise ValueError("研究日格式不符")
    root = Path(home)/"runs"/"us"/research.VERSION
    day = calendar.clock(wall)["last"]
    history = load(root/"history"/(day+".json"), None)
    result = dict(day=study_day, method=method, market="US", signal_day=day, status="waiting",
                  version=research.VERSION, name=research.TESTS.get(method), stocks=len(POOL),
                  hypothesis=study.get("hypothesis",""), sources=study.get("sources",[]))
    if method not in research.TESTS:
        result["status"] = "defer"
    elif history:
        if history["version"] != research.VERSION or history["end"] != day:
            raise ValueError("美股回放版本或截止日不一致")
        selected = {k:history["metrics"][k] for k in (method,"ridge","equal","SPY","QQQ")}
        result.update(status="recorded", sha256=history["sha256"], start=history["start"],
                      days=history["days"], metrics=selected)
    path = root/"studies"/study_day/(day+".json")
    previous = load(path, None)
    if previous and previous["status"] == "recorded":
        if (previous["method"] != method or previous["sha256"] != result.get("sha256", previous["sha256"])):
            raise ValueError("该日美股研究已有不同方法或不同输入")
        return previous
    dump(path, result)
    return result


def lines(r):
    out = ["## 美股主研究", "", f"美国市场最近应有的完整收盘日为 {r['signal_day']}。"]
    if r["status"] != "recorded":
        msg = ("尚无对应的美股回放方法，保留研究问题。" if r["status"] == "defer" else
               "该日美元回放尚未完成，暂不报告成绩。")
        return out + [msg, ""]
    out += [f"{r['name']}与对照共用 {r['days']} 个交易日，从 {r['start']} 起连续记账。",
            "每个账户初始 10 万美元，单边示例成本为 0.05%。", "",
            "| 美股方法 | 净收益 | 最大回撤 | 成交笔数 | 成本（美元） | 相对量价（百分点） |",
            "|---|---:|---:|---:|---:|---:|"]
    for key,m in r["metrics"].items():
        excess = m["net_pct"] - r["metrics"]["ridge"]["net_pct"]
        out.append(f"| {research.HISTORY[key]} | {m['net_pct']:+.2f}% | {m['drawdown_pct']:.2f}% | "
                   f"{m['trades']} | {m['costs']:.2f} | {excess:+.2f} |")
    return out + ["", "这是固定股票池的历史量价比较。资料发布时间未在历史中完整留存，"
                  "财报、新闻和利率评议只在前瞻账户核对。ETF 使用价格回报，未计股息。",
                  "美股日线摘要 "+r["sha256"], ""]
