# -*- coding: utf-8 -*-
"""导出本地 prod 数据（含 pgvector 向量），供线上部署 restore。

用法（本地 Docker 容器 pg 需在运行）：
    python -m tools.export_prod

产物：backup/wanxiang_online.dump（pg_dump 自定义格式）
线上导入步骤见 docs/部署.md。
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "backup" / "wanxiang_online.dump"


def _docker(args: list[str]) -> None:
    subprocess.run(["docker", *args], check=True)


def main() -> None:
    docker = shutil.which("docker")
    if not docker:
        print("找不到 docker，请先启动 Docker Desktop 并把 docker 加进 PATH")
        sys.exit(1)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    print("导出容器 pg 的数据（含 schema + 数据 + pgvector 向量）…")
    _docker(["exec", "pg", "pg_dump", "-U", "postgres", "-d", "wanxiang",
             "-Fc", "-f", "/tmp/wanxiang.dump"])
    _docker(["cp", "pg:/tmp/wanxiang.dump", str(OUT)])
    _docker(["exec", "pg", "rm", "-f", "/tmp/wanxiang.dump"])
    size = OUT.stat().st_size / 1024
    print(f"已导出 {OUT}（{size:.0f} KB）")
    print("线上导入：pg_restore --no-owner -d <线上连接串> 该文件；详见 docs/部署.md")


if __name__ == "__main__":
    main()
