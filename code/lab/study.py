"""将快照、模型和前瞻记录分开保存。历史研究不会生成补单。"""
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import platform

from core.files import dump, load
from . import committee, evaluate, evidence, features, forward, history, models
from .universe import STOCKS, POOL


def provenance(manifest, events):
    libs = {k: version(k) for k in ("numpy", "scipy", "lightgbm", "xgboost")}
    code = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parent.glob("*.py"))}
    return dict(prices=history.digest(manifest), events=events["sha256"], protocol=forward.VERSION,
                versions=libs, python=platform.python_version(), code=history.digest(code),
                seed=models.SEED, rounds=models.ROUNDS, window=models.WINDOW, step=models.STEP,
                first_signal=models.FIRST_SIGNAL, original=list(POOL), universe=list(STOCKS))


def coverage(manifest, events, values, last, start):
    rows = events["data"]["rows"]
    counts = Counter(r["kind"] for r in rows)
    periods = {k: max(x["day"] for x in rows if x["kind"] == k) for k in counts}
    return dict(first=manifest["start"], last=manifest["end"], sessions=manifest["sessions"],
                splits=sum(row["splits"] for row in manifest["assets"].values()),
                symbols=len(manifest["assets"]), assets=len(STOCKS), counts=dict(counts),
                through=periods, archive=events["data"]["end"], latest=last,
                shares={k: round(float(values[start:-2, :, i].mean())*100, 2)
                        for i, k in enumerate(evidence.COLUMNS) if k.startswith("has_")},
                available={k: int(values[-1, :, i].sum())
                           for i, k in enumerate(evidence.COLUMNS) if k.startswith("has_")})


def run(home, end, *, observe=False):
    dates, panel, manifest = history.read_panel(home, end)
    market = features.build(dates, panel)
    archive = evidence.read_events(home, end)
    info = provenance(manifest, archive)
    key = history.digest(info)
    values, last = evidence.align(dates, archive["data"]["rows"], market.splits)
    if len(dates)-dates.index(models.FIRST_SIGNAL) < 3:
        raise ValueError("没有成熟的样本外标签")
    print(f"已核对 {len(dates)} 个交易日和 {len(STOCKS)} 只股票，开始滚动训练", flush=True)
    pred = models.forecast(market, values)
    print(f"完成 {len(pred.folds)} 次重估，开始对照回放", flush=True)
    report, notes = evaluate.compare(market, values, pred)
    fingerprint = history.digest(report)
    folder = home / "runs/us/us-v2"
    path = folder / "experiments" / f"{end}-{key[:16]}"
    saved = load(path/"results.json", None)
    if saved is not None and history.digest(saved) != fingerprint:
        raise ValueError("同一实验重跑结果不一致，保留原档案供核查")
    if saved is None:
        dump(path/"inputs.json", info)
        dump(path/"folds.json", pred.folds)
        dump(path/"signals.json", notes)
        dump(path/"results.json", report)
    seen = [archive["observed"], *(obj["observed"] for obj in manifest["assets"].values())]
    if observe:
        account = forward.observe(home, market, notes[-1], key, history.utc(), seen)
    elif (folder/"forward.json").exists():
        account = forward.view(forward._state(home))
    else:
        account = None
    data = dict(day=end, version=forward.VERSION, created=history.utc().isoformat(), id=key,
                result_sha256=fingerprint, inputs=info, folds=len(pred.folds), last_fold=pred.folds[-1],
                methods=committee.METHODS, agents=committee.LABELS, latest=notes[-1],
                coverage=coverage(manifest, archive, values, last, pred.start),
                forward=account, **report)
    if end >= load(folder/"report.json", {}).get("day", ""):
        dump(folder/"report.json", data)
    return data
