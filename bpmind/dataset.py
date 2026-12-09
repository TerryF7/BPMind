"""Command-line entry point for the local Tencent dataset."""

import argparse
import fcntl
import importlib
import sys
from contextlib import closing
from pathlib import Path

from .dataset_archive import Archive

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT / "data/raw/kpl/responses.sqlite3"
DEFAULT_OUTPUT = ROOT / "data/kpl"


def main():
    parser = argparse.ArgumentParser(description="腾讯公开接口 KPL 数据集")
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    sub = parser.add_subparsers(dest="command", required=True)
    collect = sub.add_parser("collect", help="下载接口响应，复用已缓存的历史详情")
    collect.add_argument("--only", choices=("matches", "news"))
    collect.add_argument("--refresh", action="store_true", help="重新检查接口数据")
    build = sub.add_parser("build", help="离线构建 SQLite、CSV 与覆盖报告")
    build.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    build.add_argument("--revision", type=int, help="按指定归档序号复现快照")
    raw = sub.add_parser("raw", help="离线读取一个腾讯接口的原始响应")
    raw.add_argument("url")
    raw.add_argument("--revision", type=int)
    args = parser.parse_args()
    if args.command == "raw":
        with closing(Archive(args.archive, offline=True, revision=args.revision)) as archive:
            sys.stdout.buffer.write(archive.read(args.url))
        return
    if args.command == "build":
        from .dataset_export import publish
        with closing(Archive(args.archive, offline=True, revision=args.revision)) as archive:
            print(publish(archive, args.output), flush=True)
        return
    with closing(Archive(args.archive)) as archive:
        for source in (args.only,) if args.only else ("matches", "news"):
            lock_path = args.archive.with_name(args.archive.name + "." + source + ".lock")
            with lock_path.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                module = importlib.import_module(".dataset_" + source, __package__)
                module.collect(archive, args.refresh)


if __name__ == "__main__":
    main()
