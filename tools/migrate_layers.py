# -*- coding: utf-8 -*-
"""一次性迁移脚本：把 app/ 下的平铺模块整理成按层分的包。

迁移映射：
    llm, embed                 → app/adapters/
    store                      → app/data/
    nlu, retrieval, generation, memory, kbreg → app/core/
    kb, kbapi, pb, node, admin → app/web/

做法：移动文件 → 把所有旧引用改写成新路径 → 跑导入检查。
脚本执行后会自检，任何模块导入失败都会打印出来。
"""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "app"
BACKUP = ROOT / "app_backup"

MOVES = {
    "llm": "adapters",
    "embed": "adapters",
    "store": "data",
    "nlu": "core",
    "retrieval": "core",
    "generation": "core",
    "memory": "core",
    "kbreg": "core",
    "kb": "web",
    "kbapi": "web",
    "pb": "web",
    "node": "web",
    "admin": "web",
}

# 旧名 → 新绝对路径
NEW = {name: f"app.{pkg}.{name}" for name, pkg in MOVES.items()}
# 未移动的模块
STAY = {"config", "demo_data", "pipeline", "intent_svc", "smoke", "http_smoke", "main"}


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    shutil.copytree(APP, BACKUP, ignore=shutil.ignore_patterns("__pycache__"))
    print(f"[1/5] 已备份到 {BACKUP}")


def make_packages() -> None:
    for pkg in {"adapters", "data", "core", "web"}:
        d = APP / pkg
        d.mkdir(exist_ok=True)
        init = d / "__init__.py"
        if not init.exists():
            init.write_text(
                f'# -*- coding: utf-8 -*-\n"""{"、".join(sorted(n for n, p in MOVES.items() if p == pkg))}"""\n',
                encoding="utf-8",
            )
    print("[2/5] 包目录已创建：adapters / data / core / web")


def move_files() -> None:
    for name, pkg in MOVES.items():
        src = APP / f"{name}.py"
        dst = APP / pkg / f"{name}.py"
        if src.exists():
            shutil.move(str(src), str(dst))
    print(f"[3/5] 已移动 {len(MOVES)} 个文件")


REL = re.compile(r"^(\s*)from\s+(\.+)\s*(\w+)?\s+import\s+(.+)$", re.M)
ABS = re.compile(r"^(\s*)from\s+app\.(\w+)\s+import\s+(.+)$", re.M)


def fix(path: pathlib.Path) -> None:
    text = path.read_text(encoding="utf-8")
    moved = path.parent.name in {"adapters", "data", "core", "web"}

    def target_of(mod: str) -> str | None:
        if mod in NEW:
            return NEW[mod]
        if moved and (mod in STAY or mod in {"services", "domains"}):
            return f"app.{mod}"
        return None                      # 保持原样（同包内引用）

    def repl_rel(m: re.Match) -> str:
        indent, _dots, mod, names = m.groups()
        if mod:                          # from .x import ...
            t = target_of(mod)
            return f"{indent}from {t} import {names}" if t else m.group(0)

        # from . import a, b
        parts = [n.strip() for n in names.split(",") if n.strip()]
        out = []
        for n in parts:
            if n in NEW:
                out.append(f"{indent}from {NEW[n]} import {n}")
            elif moved:
                out.append(f"{indent}from app import {n}")
            else:
                out.append(f"{indent}from . import {n}")
        return "\n".join(out)

    def repl_abs(m: re.Match) -> str:
        indent, mod, names = m.groups()
        target = NEW.get(mod) or f"app.{mod}"
        return f"{indent}from {target} import {names}"

    text = REL.sub(repl_rel, text)
    text = ABS.sub(repl_abs, text)
    path.write_text(text, encoding="utf-8")


def fix_all() -> None:
    files = list(APP.rglob("*.py"))
    files += list((ROOT / "tools").rglob("*.py"))
    files += [ROOT / "seed.py"]
    n = 0
    for f in files:
        if "__pycache__" in str(f) or not f.exists():
            continue
        fix(f)
        n += 1
    print(f"[4/5] 已改写 {n} 个文件的导入路径")


def verify() -> None:
    code = r'''
import importlib, pathlib, sys
root = pathlib.Path(@@ROOT@@)
mods = []
for p in sorted((root/"app").rglob("*.py")):
    if "__pycache__" in str(p): continue
    rel = p.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts: continue
    mods.append(".".join(parts))
bad = 0
for m in mods:
    try:
        importlib.import_module(m)
    except Exception as e:
        bad += 1
        print(f"  FAIL {m}: {type(e).__name__}: {e}")
print(f"导入检查：{len(mods)-bad}/{len(mods)} 通过")
sys.exit(1 if bad else 0)
'''.replace("@@ROOT@@", repr(str(ROOT)))
    print("[5/5] 导入检查")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=str(ROOT))
    print(r.stdout.strip())
    if r.returncode != 0:
        print(r.stderr[-1500:])


if __name__ == "__main__":
    backup()
    make_packages()
    move_files()
    fix_all()
    verify()
