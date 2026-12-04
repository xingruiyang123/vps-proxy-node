#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
用真实 mihomo 内核校验 Clash/mihomo 配置，比肉眼和 YAML 解析严格。

    python check-yaml.py friend.yaml
    python check-yaml.py a.yaml b.yaml c.yaml

退出码：0 全通过；2 有失败；1 找不到内核（无法判定）
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

CANDIDATES = [
    r"C:\Program Files\Clash Verge\verge-mihomo.exe",
    r"C:\Program Files\Clash Verge\verge-mihomo-alpha.exe",
    r"C:\Program Files\mihomo\mihomo.exe",
    r"D:\Apps\FlClash\mihomo.exe",
    "/usr/local/bin/mihomo",
    "/usr/bin/mihomo",
]


def find_mihomo():
    for p in CANDIDATES:
        if os.path.isfile(p):
            return p
    for pattern in (
        os.path.expanduser(r"~\AppData\Local\**\mihomo*.exe"),
        os.path.expanduser(r"~\scoop\apps\mihomo\current\mihomo.exe"),
    ):
        hits = glob.glob(pattern, recursive=True)
        if hits:
            return hits[0]
    return shutil.which("mihomo")


def check(mihomo, path):
    d = tempfile.mkdtemp(prefix="mihomo-t-")
    try:
        r = subprocess.run(
            [mihomo, "-t", "-f", os.path.abspath(path), "-d", d],
            capture_output=True, text=True, timeout=180,
            encoding="utf-8", errors="replace",
        )
        out = (r.stdout or "") + (r.stderr or "")
        if "test is successful" in out:
            return True, ""
        keep = [ln for ln in out.strip().splitlines()
                if any(k in ln for k in ("error", "fatal", "panic", "level=error"))]
        return False, "\n".join(keep[-8:]) or out.strip()[-600:]
    except subprocess.TimeoutExpired:
        return False, "校验超时（180s）"
    except Exception as e:
        return False, f"执行异常：{e}"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if not args or "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0

    m = find_mihomo()
    if not m:
        print("[!] 未找到 mihomo 内核，无法做客户端级校验。")
        print("    装一个：https://github.com/MetaCubeX/mihomo/releases")
        print("    或把已有内核路径加进本脚本的 CANDIDATES")
        return 1

    print(f"内核: {m}")
    failed = 0
    for p in args:
        if not os.path.isfile(p):
            print(f"[{os.path.basename(p)}] 文件不存在")
            failed += 1
            continue
        ok, why = check(m, p)
        if ok:
            print(f"[{os.path.basename(p)}] 通过")
        else:
            failed += 1
            print(f"[{os.path.basename(p)}] 失败")
            for line in why.splitlines():
                print(f"    {line}")

    print()
    if failed:
        print(f"{failed} 个配置未通过，不要发出去。")
        return 2
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
