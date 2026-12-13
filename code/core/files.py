"""本机 JSON 快照的读写。"""
import json
import os


def load(file, default):
    if file.exists():
        return json.loads(file.read_text(encoding="utf-8"))
    return default


def dump(file, obj):
    file.parent.mkdir(exist_ok=True,parents=True)
    tmp = file.with_suffix(".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, file)
