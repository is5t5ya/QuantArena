"""将本地公开档案按公司和申报日期投影成少量研究事件，原始数据留在本机。"""
from datetime import date
from hashlib import file_digest
import csv
import json

from .evidence import freeze
from .history import digest
from .universe import COMPANIES, STOCKS

SEC = "SEC Company Facts / syncster-data"
EPS = "当季分析师预期 / siddharthmb"
CAL = "业绩日历 / siddharthmb"
UPDATES = "DoltHub post-no-preference/earnings"


def _checksum(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def _income(db, paths, end):
    by_cik = {v[2]: k for k, v in COMPANIES.items()}
    # 仅保留本期季度事实。10-K 的全年净利不可直接当成第四季度。
    query = """
        SELECT CAST(cik AS BIGINT), filed, "end", CAST(val AS DOUBLE), accn, tag
        FROM read_parquet(?)
        WHERE CAST(cik AS BIGINT) IN (SELECT unnest(?))
          AND taxonomy='us-gaap' AND unit='USD'
          AND tag=CASE WHEN CAST(cik AS BIGINT) IN (18230,1141391)
                       THEN 'ProfitLoss' ELSE 'NetIncomeLoss' END
          AND form IN ('10-Q','10-K','10-Q/A','10-K/A')
          AND datediff('day', CAST(start AS DATE), CAST("end" AS DATE)) BETWEEN 77 AND 104
          AND datediff('day', CAST("end" AS DATE), CAST(filed AS DATE)) BETWEEN 0 AND 120
          AND CAST(filed AS DATE) BETWEEN DATE '2014-01-01' AND CAST(? AS DATE)
        ORDER BY 1,2,3,5
    """
    facts = db.execute(query, [[str(p) for p in paths], list(by_cik), end]).fetchall()
    reports = {}
    for cik, filed, period, value, accession, tag in facts:
        k = (cik, filed, period)
        if k in reports and reports[k]["value"] != value:
            raise ValueError(f"同日财报冲突 {by_cik[cik]} {filed} {period}")
        reports[k] = dict(kind="income", code=by_cik[cik], day=str(filed), period=str(period),
                          value=value, source=SEC, accession=accession, tag=tag)
    return list(reports.values())


def _estimates(db, path, end):
    query = """
        SELECT act_symbol, date, period_end_date, consensus
        FROM read_csv_auto(?)
        WHERE act_symbol IN (SELECT unnest(?)) AND period='Current Quarter'
          AND consensus IS NOT NULL AND date <= CAST(? AS DATE)
    """
    rows = db.execute(query, [str(path), list(STOCKS), end]).fetchall()
    return [dict(kind="estimate", code=k, day=str(d), period=str(p), value=float(v), source=EPS)
            for k, d, p, v in rows]


def _calendar(path, end):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [dict(kind="calendar", code=r["act_symbol"], day=r["date"], source=CAL)
                for r in csv.DictReader(f) if r["act_symbol"] in STOCKS and r["date"] <= end]


def _supplement(path, end):
    """接受公开只读查询返回的原始 JSON。不得倒推未来财报日。"""
    obj = json.loads(path.read_bytes())
    if (obj["query_execution_status"] != "Success" or obj["repository_owner"] != "post-no-preference"
            or obj["repository_name"] != "earnings"):
        raise ValueError("事件补充来源不符")
    events = []
    for r in obj["rows"]:
        if r["act_symbol"] not in STOCKS or r["date"] > end:
            continue
        event = dict(code=r["act_symbol"], day=r["date"], source=UPDATES)
        if "when" in r:
            event["kind"] = "calendar"
        elif r["period"] == "Current Quarter" and r["consensus"] is not None:
            event.update(kind="estimate", period=r["period_end_date"], value=float(r["consensus"]))
        else:
            continue
        events.append(event)
    return events


def prepare(home, folder, end):
    import duckdb

    date.fromisoformat(end)
    sec = sorted((folder/"sec").glob("*.parquet"))
    eps, cal = folder/"eps_estimate.csv", folder/"earnings_calendar.csv"
    updates = sorted((folder/"updates").glob("*.json"))
    if not sec or not eps.is_file() or not cal.is_file():
        raise ValueError("请准备 SEC 季度事实分片、当季预期和业绩日历")
    with duckdb.connect(config={"threads": 2, "autoload_known_extensions": False,
                                "autoinstall_known_extensions": False}) as db:
        reports = _income(db, sec, end)
        estimates = _estimates(db, eps, end)
    releases = _calendar(cal, end)
    supplemental = [e for path in updates for e in _supplement(path, end)]
    # 日历快照可以包含尚未到来的日程。同一年有更新时，只取更新版已过去的日期。
    years = {r["day"][:4] for r in supplemental if r["kind"] == "calendar"}
    releases = [r for r in releases if r["day"][:4] not in years]
    items = {}
    for row in reports + estimates + releases + supplemental:
        key = row["code"], row["kind"], row["day"], row.get("period")
        if key in items and items[key].get("value") != row.get("value"):
            raise ValueError(f"预期或财报来源冲突 {key}")
        items.setdefault(key, row)
    sources = dict(sec_parts=len(sec), sec_sha256=digest([_checksum(p) for p in sec]),
                   estimates_sha256=_checksum(eps), calendar_sha256=_checksum(cal),
                   updates_sha256=sorted(_checksum(p) for p in updates))
    return freeze(home, end, list(items.values()), sources)
