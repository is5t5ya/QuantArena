"""美股 V2 研究命令行，不修改 V1。"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/"code"))
from lab import history


def main():
    parser = argparse.ArgumentParser(description="QuantRivals 美股 V2 研究")
    parser.add_argument("action", choices=("prices", "download", "events", "run", "refresh"),
                        help="采集日线、下载档案、导入事件、离线重跑，或采集后运行")
    parser.add_argument("--home", type=Path, default=ROOT.parent if ROOT.name == "repo" else ROOT/".local")
    parser.add_argument("--end", help="美股收盘日，默认最近已核对交易日")
    parser.add_argument("--source", type=Path, help="财报、预期和日历原始档案目录")
    parser.add_argument("--observe", action="store_true", help="收盘后至下一开盘前冻结独立模拟计划")
    args = parser.parse_args()
    if args.observe and args.action not in ("run", "refresh"):
        parser.error("仅运行实验时可冻结观察计划")
    if args.action in ("events", "download") and not args.source:
        parser.error("请用 --source 指定独立的原始档案目录")
    if args.source and args.action not in ("events", "download", "refresh"):
        parser.error("--source 仅用于 events、download 或 refresh")
    home = args.home.resolve()
    end = args.end or history.latest(history.utc())
    if end > history.latest(history.utc()):
        parser.error("截止日不能超过最近已核对收盘日")
    if args.action == "download":
        from lab.download import download
        download(home, args.source.resolve(), end)
        return
    if args.action in ("prices", "refresh"):
        meta = history.collect(home, end)
        print(f"收盘快照 {meta['end']}，共 {meta['sessions']} 天、{len(meta['assets'])} 个标的", flush=True)
    if args.source:
        from lab import archive
        events = archive.prepare(home, args.source.resolve(), end)
        print(f"冻结 {len(events['data']['rows'])} 条事件", flush=True)
    if args.action in ("run", "refresh"):
        from lab import study
        report = study.run(home, end, observe=args.observe)
        print(f"模拟 {len(report['days'])} 日，实验摘要 {report['result_sha256']}")
        for k, r in report["results"].items():
            print(f"{report['methods'][k]}　净收益 {r['net']:+.2f}%　最大回撤 {r['draw']:.2f}%　成交 {r['trades']} 笔")
        if args.observe:
            print(f"已冻结观察计划，下一模拟开盘为 {report['forward']['plan']['execute_on']}")
        print(home/"runs/us/us-v2/report.json")


if __name__ == "__main__":
    main()
