"""双击此文件，启动本地服务并打开默认浏览器。"""
from pathlib import Path
import subprocess
import sys
import time
import webbrowser
from urllib.request import build_opener, ProxyHandler
import json

ROOT = Path(__file__).resolve().parent
URL="http://127.0.0.1:8787/"
opener=build_opener(ProxyHandler({}))


def ready():
    try:
        with opener.open(URL+"api/health",timeout=1) as r:
            return json.load(r).get("app")=="agent-cn-local"
    except (OSError,ValueError,AttributeError):
        return False


if not ready():
    subprocess.Popen([sys.executable,"-B",str(ROOT/"main.py")],cwd=ROOT,
                     creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    for _ in range(40):
        if ready():
            break
        time.sleep(.25)
if ready():
    webbrowser.open(URL)
else:
    from tkinter import messagebox
    messagebox.showerror("Agent 量化","无法启动，请检查 8787 端口占用及 logs/market.log。")
