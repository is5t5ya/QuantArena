"""按需获取公开历史档案。大文件逐块写入，断点重跑只补缺失的文件。"""
from calendar import monthrange
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
import re
from shutil import disk_usage
from time import sleep
from urllib.parse import urlencode
from urllib.request import Request

from core.files import dump
from .archive import _checksum
from .history import AGENT, client, digest, fetch
from .universe import STOCKS

HF = "https://huggingface.co"
DATASET = "syncster-data/economic-data"
REV = "10990903244941e14a354db9882057f32968a2a7"
FOLDER = "sec/companyfacts/facts"
SEC_DIGEST = "cbd225ed445c66e4499c70fe007a84cd58632bec30db89ee08820457fcce64f7"
CSV = {
    "eps_estimate": ("ca2ee315ce1cf7f9743cb36b7e849e031a084b0a",
                     "95f3f496be079f750de6a03c7b6bf68646f8a40e053cd9564f3883f681016ed5"),
    "earnings_calendar": ("3397316ac384783269537c1c8177c348d56f8743",
                          "8fd1a9e43461560ab70f07178d6370e67eeef4daa595408d6a320f06ca64f261"),
}
DOLT = "https://www.dolthub.com/api/v1alpha1/post-no-preference/earnings?"


def _file(opener, link, path, expected, limit):
    if path.exists():
        if _checksum(path) != expected:
            raise ValueError(f"{path.name} 校验失败，请另选空目录核对")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    request = Request(link, headers={"User-Agent": AGENT})
    sleep(.35)
    check = sha256()
    with opener.open(request, timeout=90) as reply, part.open("wb") as out:
        while chunk := reply.read(2**20):
            if out.tell()+len(chunk) > limit:
                raise ValueError("上游文件大小超过预期")
            check.update(chunk)
            out.write(chunk)
    if check.hexdigest() != expected:
        raise ValueError(f"{path.name} 上游内容与固定版本不符")
    part.replace(path)


def base_files(opener, folder):
    folder.mkdir(exist_ok=True, parents=True)
    if disk_usage(folder).free < 2*1024**3:
        raise ValueError("原始档案目录可用空间需至少 2 GiB")
    tree = fetch(opener, f"{HF}/api/datasets/{DATASET}/tree/{REV}/{FOLDER}")
    paths = [f"{FOLDER}/part-{i:05d}.parquet" for i in range(420)]
    if ([r["path"] for r in tree] != paths or digest([r["lfs"]["oid"] for r in tree]) != SEC_DIGEST):
        raise ValueError("SEC 分片目录与冻结版本不符")
    for row in tree:
        name = row["path"]
        _file(opener, f"{HF}/datasets/{DATASET}/resolve/{REV}/{name}",
              folder/"sec"/Path(name).name, row["lfs"]["oid"], row["size"])
    for key, (rev, expected) in CSV.items():
        link = f"{HF}/datasets/siddharthmb/stocks-earnings-{key}/resolve/{rev}/{key}.csv"
        _file(opener, link, folder/(key+".csv"), expected, 450_000_000)


def _query(opener, folder, table, first, last):
    import json
    path = folder/f"{table}_{first}_{last}.json"
    if path.exists():
        return
    names = ",".join(f"'{k}'" for k in STOCKS)
    where = f"date BETWEEN '{first}' AND '{last}' AND act_symbol IN ({names})"
    if table == "eps_estimate":
        where += " AND period='Current Quarter'"
    query = f"SELECT * FROM {table} WHERE {where} LIMIT 500"
    request = Request(DOLT+urlencode({"q":query}), headers={"User-Agent": AGENT})
    sleep(1)
    with opener.open(request, timeout=85) as res:
        result = json.loads(res.read(2_000_000))
    if result["query_execution_status"] != "Success" or len(result["rows"]) >= 500:
        raise ValueError(f"未获得 {table} 在 {first} 至 {last} 的完整补充，已保留其他分段")
    dump(path, result)


def supplements(opener, folder, end):
    """补齐固定档案之后的日历和预期。仅查询过去日期，按时间段缓存。"""
    last = date.fromisoformat(end)
    estimates = date(2026, 1, 26)
    if last < date(2026, 1, 1):
        return
    for year in range(2026, last.year+1):
        _query(opener, folder, "earnings_calendar", date(year, 1, 1), min(date(year, 12, 31), last))
    # 允许复用较早批次已经取齐的整月或半月区间。
    spans = []
    for f in folder.glob("*.json"):
        match = re.fullmatch(r"(?:consensus|eps_estimate)_([0-9-]{10})_([0-9-]{10})", f.stem)
        if match:
            spans.append(tuple(map(date.fromisoformat, match.groups())))
    while estimates <= last:
        n = 15 if estimates.day <= 15 else monthrange(estimates.year, estimates.month)[1]
        finish = min(last, estimates.replace(day=n))
        if not any(a <= estimates and b >= finish for a, b in spans):
            _query(opener, folder, "eps_estimate", estimates, finish)
        estimates = finish+timedelta(days=1)


def download(home, folder, end):
    opener = client(home)
    base_files(opener, folder)
    print("历史档案校验完成，正在补充日历和预期", flush=True)
    supplements(opener, folder/"updates", end)
