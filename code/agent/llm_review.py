"""独立的收盘复核。仅报告证据，不使用账户接口，不改变模型仓位。"""
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile


_TIMEOUT = 75
_METRICS = ("mom5", "mom20", "vol", "drawdown", "volume_ratio", "gap")
_LABELS = ("模型分", "5日动量", "20日动量", "波动率", "距20日最高收盘", "量比", "偏离10日均线")
_UNITS = (" bp", "%", "%", "%", "%", " 倍", "%")
_QUESTIONS = (
    "短期与中期动量是否一致？",
    "模型分与价格方向是否一致？",
    "回撤和波动是否削弱判断？",
    "成交量能否佐证趋势？",
    "不同信号是否存在分歧？",
)
_INSTRUCTION = (
    "仅做匿名历史量价复核。只根据末尾 JSON 数据作答，禁止工具、外部资料和任何文件操作。"
    "每个 id 恰好输出一项。x 按下标排列，0 模型分（基点），1 短期动量（百分数），"
    "2 中期动量（百分数），3 波动率（百分数），4 收盘较近二十日最高收盘的回撤（正百分数），"
    "5 量比（倍），6 收盘相对十日均线的偏离（有符号百分数）。"
    "votes 按量化、趋势、量价顺序排列，1 支持，-1 反对，0 中立，空列表无票。"
    "null 为缺失，不得推断。evidence 选一项支撑评论的 x 下标，优先选非空指标。"
    "text 限一条简短中文判断，十至二十八字，只写汉字及中文标点，具体数值由程序附加。"
    "短期中期用文字表达。不得提行业、事件、消息、资金流、交易操作或未来收益。"
    "没有充分证据时承认不足。"
)
_ROLES = {
    "bull": "作为多方提出一条相对有利的量价依据，不强行乐观。",
    "bear": "作为空方独立指出一条不利依据或反例，不强行悲观。",
    "verdict": "作为裁判，bull 和 bear 数组分别给出双方的[主证据下标,对对方的质询编号]。"
               "结合原数据逐项核对双方依据，回应最关键的质询，指出共识或分歧，不简单投票。",
}


def _number(value):
    if value is None:
        return None
    if type(value) not in (int, float) or not -10000 <= value <= 10000 or not math.isfinite(value):
        raise ValueError("复核指标必须为范围内的有限数值")
    return round(value, 3)


def _anonymize(items):
    if not 1 <= len(items) <= 8:
        raise ValueError("复核批次应有一至八个样本")
    codes, rows = [], []
    for i, item in enumerate(items, 1):
        code = item["code"]
        if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code) or code in codes:
            raise ValueError("标的代码无效或重复")
        codes.append(code)
        metrics = item.get("metrics") or {}
        x = [_number(item.get("score_bp"))] + [_number(metrics.get(k)) for k in _METRICS]
        votes = [signal["vote"] for signal in item.get("signals", [])]
        if len(votes) not in (0, 3) or any(type(v) is not int or v not in (-1, 0, 1) for v in votes):
            raise ValueError("复核票值无效")
        rows.append({"id": i, "x": x, "votes": votes})
    return codes, rows


def _schema(role, n):
    fields = {"id": {"type": "integer", "enum": list(range(1, n + 1))},
              "evidence": {"type": "integer", "enum": list(range(len(_LABELS)))},
              "text": {"type": "string"}}
    if role != "verdict":
        fields["challenge"] = {"type": "integer", "enum": list(range(len(_QUESTIONS)))}
    item = {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}
    return {"type": "object", "properties": {"items": {"type": "array", "items": item}},
            "required": ["items"], "additionalProperties": False}


def _validate(result, schema, n):
    if not isinstance(result, dict) or set(result) != {"items"}:
        raise ValueError("复核输出格式错误")
    fields = schema["properties"]["items"]["items"]["properties"]
    items = result["items"]
    if not isinstance(items, list) or len(items) != n:
        raise ValueError("复核样本数不符")
    checked = {}
    for row in items:
        if not isinstance(row, dict) or row.keys() != fields.keys():
            raise ValueError("复核字段不符")
        for field, spec in fields.items():
            if "enum" in spec and (type(row[field]) is not int or row[field] not in spec["enum"]):
                raise ValueError("复核编号越界")
        msg = row["text"]
        if (not isinstance(msg, str) or not re.fullmatch("[一-鿿，。；、！？：]{4,48}", msg)
                or re.search("买入|卖出|建仓|加仓|减仓|清仓|荐股|做多|做空|目标价|建议|保证|必涨|必跌|"
                             "财报|公告|新闻|消息|政策|公司|行业|资金流|主力|盈利|明日|涨停|跌停", msg)):
            raise ValueError("复核文字超出量价范围")
        if row["id"] in checked:
            raise ValueError("复核样本重复")
        checked[row["id"]] = row
    return checked


def _batch(role, rows, root, executable):
    schema = _schema(role, len(rows))
    questions = "".join(f"{i} {s}" for i, s in enumerate(_QUESTIONS))
    task = _ROLES[role]
    if role != "verdict":
        task += "另从以下问题中选择一项质询对方，challenge 填问题编号。"
    prompt = _INSTRUCTION + task + "质询编号：" + questions + "\n" + json.dumps(
        rows, allow_nan=False, separators=(",", ":"))
    folder = root / role
    cwd = folder / "empty"
    cwd.mkdir(parents=True)
    (folder / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
    out = folder / "answer.json"
    cmd = [str(executable), "exec", "--ephemeral", "--sandbox", "read-only",
           "--skip-git-repo-check", "--ignore-rules", "--ignore-user-config",
           "-c", 'web_search="disabled"', "-c", 'model_reasoning_effort="low"',
           "-c", "project_doc_max_bytes=0"]
    for tool in ("shell_tool", "apps", "plugins", "hooks", "memories", "multi_agent", "multi_agent_v2"):
        cmd.extend(["--disable", tool])
    cmd.extend(["--output-schema", "../schema.json", "-o", "../answer.json", "-"])
    try:
        proc = subprocess.run(cmd, input=prompt.encode("utf-8"), cwd=cwd, shell=False,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"Codex {role} 复核超时") from None
    if proc.returncode:
        raise RuntimeError(f"Codex {role} 执行失败，退出码 {proc.returncode}")
    if not out.is_file() or out.stat().st_size > 32768:
        raise ValueError("缺少有效复核结果")
    return _validate(json.loads(out.read_text(encoding="utf-8-sig")), schema, len(rows))


def _summary(x, row):
    i = row["evidence"]
    fact = _LABELS[i] + (f" {x[i]}{_UNITS[i]}" if x[i] is not None else "缺失")
    comment = row["text"].rstrip("。")
    question = _QUESTIONS[row["challenge"]] if "challenge" in row else ""
    return f"{fact}，{comment}。{question}"


def review(items, work_dir, executable="codex"):
    """供后台任务调用。多空并行后再裁决，任一批出错则整组失败。"""
    codes, data = _anonymize(items)
    parent = Path(work_dir).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="review-", dir=parent) as work:
        root = Path(work)
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = {r: pool.submit(_batch, r, data, root, executable) for r in ("bull", "bear")}
            replies = {r: task.result() for r, task in tasks.items()}
        # 只把本机验证过的证据下标和质询编号交给裁判。模型原文不回流。
        debate = [dict(d) for d in data]
        for d in debate:
            for role, answers in replies.items():
                a = answers[d["id"]]
                d[role] = [a["evidence"], a["challenge"]]
        replies["verdict"] = _batch("verdict", debate, root, executable)
    output = []
    for code, d in zip(codes, data):
        comments = {role: _summary(d["x"], answers[d["id"]]) for role, answers in replies.items()}
        output.append({"code": code, **comments})
    return {"engine": "Codex CLI 多空复核", "items": output}
