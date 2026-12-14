"""构建 ui/praisonai-ui-frontend 并把产物同步到 app/aiui_static（aiui 静态伺服目录）。

用法：
    python scripts/sync_aiui_ui.py               # npm run build + 复制
    python scripts/sync_aiui_ui.py --source X    # 指定前端源码目录
    python scripts/sync_aiui_ui.py --copy-only   # 只复制已有 dist（不构建）

产物目录 app/aiui_static/ 已 gitignore；由 register_aiui_static 伺服。
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "ui" / "praisonai-ui-frontend"
DEST = ROOT / "app" / "aiui_static"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="前端源码目录（含 package.json）")
    ap.add_argument("--copy-only", action="store_true", help="跳过 npm run build，只复制已有 dist")
    args = ap.parse_args()

    src: Path = args.source
    dist = src / "dist"
    if not args.copy_only:
        if not (src / "package.json").is_file():
            print(f"缺少 {src / 'package.json'}——前端源码目录不对？", file=sys.stderr)
            return 1
        npm = shutil.which("npm") or shutil.which("npm.cmd")  # Windows: npm 是 npm.cmd
        if not npm:
            print("找不到 npm——请确认 Node.js 在 PATH 中", file=sys.stderr)
            return 1
        print(f"[sync] npm run build @ {src}")
        subprocess.run([npm, "run", "build"], cwd=src, check=True)
    if not dist.is_dir():
        print(f"缺少构建产物 {dist}——先构建（去掉 --copy-only）", file=sys.stderr)
        return 1

    if DEST.exists():
        shutil.rmtree(DEST)
    shutil.copytree(dist, DEST)
    n = sum(1 for _ in DEST.rglob("*") if _.is_file())
    print(f"[sync] {dist} -> {DEST}（{n} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
