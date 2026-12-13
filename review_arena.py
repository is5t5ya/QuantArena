"""按需对本地最近的完整日终档案做匿名量价复核。需已登录的 Codex CLI。"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"code"))
from agent.research import review_archive


if __name__=="__main__":
    cli=argparse.ArgumentParser(description="将匿名指标和票值交给 Codex 复核，不接触账户。")
    cli.add_argument("--home",type=Path,default=ROOT.parent if ROOT.name=="repo" else ROOT/".local")
    cli.add_argument("--date",help="指定已有档案 YYYY-MM-DD")
    cli.add_argument("--codex",default="codex",help="Codex CLI 的可执行路径")
    args=cli.parse_args()
    days=sorted(p.stem for p in (args.home/"data"/"snapshots").glob("????-??-??.json"))
    if not days or args.date and args.date not in days:
        cli.error("没有可用的日终档案")
    result=review_archive(args.home,args.date or days[-1],args.codex)
    print(result["date"],result["engine"],len(result["items"]),"只样本已复核")
