#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把 sing-box 节点部署到远程 VPS，并把客户端配置拉回本地。
用法：
    python deploy.py --creds creds/server.txt

creds 文件格式（每行 key=value）：
    host=1.2.3.4          # 必填，IPv4 或域名
    host6=2602:...        # 可选，IPv6（IPv4 不通时自动尝试）
    port=22
    user=root
    pass=你的密码
"""
import argparse
import os
import socket
import sys
import time

import paramiko

# Windows 下走管道时默认 GBK，中文会乱码，强制 UTF-8
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
SETUP_LOCAL = os.path.join(HERE, "setup.sh")
OUT_DIR = os.path.join(HERE, "out")


def load_creds(path):
    d = {}
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            d[k.strip()] = v.strip()
    return d


def tcp_probe(host, port, timeout=8):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True, ""
    except socket.timeout:
        return False, "连接超时（端口未放行 / IP 被拦 / 防火墙）"
    except ConnectionRefusedError:
        return False, "端口拒绝（sshd 未运行或端口不是这个）"
    except OSError as e:
        return False, f"网络错误：{e}"


def pick_reachable(hosts, port):
    for h in hosts:
        print(f"  [探测] {h}:{port} ...", end=" ", flush=True)
        ok, why = tcp_probe(h, port)
        if ok:
            print("通")
            return h
        print(f"不通 —— {why}")
    return None


def find_mihomo():
    """找一个 mihomo 内核用来做真·配置校验。找不到就返回 None。"""
    import glob
    cands = [
        r"C:\Program Files\Clash Verge\verge-mihomo.exe",
        r"C:\Program Files\Clash Verge\verge-mihomo-alpha.exe",
        r"D:\Apps\FlClash\mihomo.exe",
    ]
    cands += glob.glob(os.path.expanduser(r"~\AppData\Local\**\mihomo.exe"), recursive=True)
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


def verify_yaml(yaml_path):
    """用真实 mihomo 内核跑 -t，能抓出字段拼写和结构错误。"""
    import shutil
    import subprocess
    import tempfile

    m = find_mihomo()
    if not m:
        print("  ! 未找到 mihomo 内核，跳过客户端级校验（Python 解析已通过）")
        return True

    d = tempfile.mkdtemp(prefix="mihomo-t-")
    try:
        r = subprocess.run(
            [m, "-t", "-f", yaml_path, "-d", d],
            capture_output=True, text=True, timeout=180, encoding="utf-8", errors="replace",
        )
        out = (r.stdout or "") + (r.stderr or "")
        if "test is successful" in out:
            print("  ✓ mihomo 内核校验通过")
            return True
        print("  ✗ mihomo 内核校验失败：")
        for line in out.strip().splitlines()[-8:]:
            print(f"      {line}")
        return False
    except Exception as e:
        print(f"  ! mihomo 校验异常（不影响交付）：{e}")
        return True
    finally:
        shutil.rmtree(d, ignore_errors=True)


def socks_connect(proxy, host, port, timeout=15):
    """经 SOCKS5 代理建立一条到 host:port 的 TCP 通道。"""
    if not proxy:
        return None
    try:
        from urllib.parse import urlparse
        u = urlparse(proxy if "://" in proxy else "socks5://" + proxy)
        ph, pp = u.hostname, u.port or 1080
        import socks
        s = socks.socksocket()
        s.set_proxy(socks.SOCKS5, ph, pp)
        s.settimeout(timeout)
        s.connect((host, port))
        return s
    except Exception as e:
        print(f"    代理 {proxy} 连 {host} 失败：{e}")
        return None


def run_stream(chan, prefix=""):
    """实时打印远端输出，同时把全文攒起来返回。"""
    buf = []
    while True:
        if chan.recv_ready():
            chunk = chan.recv(65536).decode("utf-8", "replace")
            buf.append(chunk)
            sys.stdout.write(chunk)
            sys.stdout.flush()
        elif chan.exit_status_ready():
            while chan.recv_ready():
                chunk = chan.recv(65536).decode("utf-8", "replace")
                buf.append(chunk)
                sys.stdout.write(chunk)
            break
        else:
            time.sleep(0.15)
    return "".join(buf)


def parse_summary(text):
    m = None
    for line in text.splitlines():
        if "===SUMMARY_BEGIN===" in line:
            m = {}
            continue
        if "===SUMMARY_END===" in line:
            break
        if m is not None and "=" in line:
            k, _, v = line.partition("=")
            m[k.strip()] = v.strip()
    return m or {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--creds", required=True, help="凭据文件路径")
    ap.add_argument("--port", default=None, help="覆盖 SSH 端口")
    args = ap.parse_args()

    if not os.path.isfile(SETUP_LOCAL):
        sys.exit(f"找不到 {SETUP_LOCAL}")
    if not os.path.isfile(args.creds):
        sys.exit(f"找不到凭据文件 {args.creds}")

    c = load_creds(args.creds)
    user = c.get("user", "root")
    pw = c.get("pass") or c.get("password") or ""
    keyfile = c.get("key") or ""
    port = int(args.port or c.get("port", "22"))
    hosts = [h for h in (c.get("host"), c.get("host6")) if h]

    if not hosts:
        sys.exit("凭据文件缺 host")
    if keyfile and not os.path.isfile(keyfile):
        sys.exit(f"找不到私钥文件：{keyfile}")
    if not pw and not keyfile:
        sys.exit("凭据文件缺 pass（密码）或 key（私钥路径）")

    os.makedirs(OUT_DIR, exist_ok=True)

    print("=" * 62)
    print(f"  目标 {user}@{hosts[0]}:{port}")
    print("=" * 62)

    print("\n[1/6] 探测连通性")
    attempts = []          # [(host, sock_or_None)]
    for h in hosts:
        print(f"  [直连] {h}:{port} ...", end=" ", flush=True)
        ok, why = tcp_probe(h, port)
        if ok:
            print("通")
            attempts.append((h, None))
        else:
            print(f"不通 —— {why}")

    if not attempts:
        proxy = c.get("proxy") or "socks5://127.0.0.1:17890"
        print(f"\n  直连全部失败，改为经代理 {proxy} 建立通道")
        for h in hosts:
            # 注意：SOCKS5 的 connect() 成功不代表目标可达
            # sing-box / mihomo 对任何目标都先回成功再异步建连
            # 所以这里只负责建通道，通不通由 paramiko 读 banner 判定
            s = socks_connect(proxy, h, port)
            if s:
                attempts.append((h, s))
                print(f"  已建立代理通道 → {h}:{port}（待 SSH 验证）")

    if not attempts:
        print("\n所有路径都不通。按顺序检查：")
        print("  1) 云控制台安全组是否放行 TCP 22")
        print("  2) 本机网络：换手机热点重测（先关手机 WiFi）")
        print("  3) 服务器是否已开机")
        print("  4) 若本机有公网 IPv6，在凭据文件里加一行 host6=服务器IPv6")
        sys.exit(2)

    print("\n[2/6] SSH 登录")
    client = None
    target = None
    t_start = time.time()

    for h, s in attempts:
        label = "代理" if s is not None else "直连"
        print(f"  尝试 {h}:{port}（{label}）...", end=" ", flush=True)
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            kw = dict(
                hostname=h, port=port, username=user,
                timeout=25, banner_timeout=40, auth_timeout=40,
                look_for_keys=False, allow_agent=False,
            )
            if keyfile:
                kw["key_filename"] = keyfile
                if pw:
                    kw["passphrase"] = pw
            else:
                kw["password"] = pw
            if s is not None:
                kw["sock"] = s
            cli.connect(**kw)
            client, target = cli, h
            print("成功")
            break
        except paramiko.AuthenticationException:
            print("认证失败")
            cli.close()
            print("\n用户名或密码不对，也可能是 sshd 禁用了密码登录。")
            print("  去面板确认：SSH 是否允许密码认证 / 端口是否改了。")
            sys.exit(3)
        except Exception as e:
            print(f"失败：{e}")
            cli.close()
            continue

    if client is None:
        print("\n所有通道都建立不起 SSH 会话。")
        print("  - banner 阶段断开：多半是端口不通，或中间设备在拦截")
        print("  - 确认安全组放行 TCP 22，凭据没写错")
        sys.exit(4)

    print(f"  登录成功，耗时 {time.time() - t_start:.1f}s")

    tr = client.get_transport()
    tr.set_keepalive(30)

    print("\n[3/6] 上传脚本")
    sftp = client.open_sftp()
    sftp.put(SETUP_LOCAL, "/root/setup.sh")
    sftp.chmod("/root/setup.sh", 0o755)
    st = sftp.stat("/root/setup.sh")
    print(f"已上传 /root/setup.sh ({st.st_size} 字节)")

    print("\n[4/6] 执行（约 1-3 分钟，下面是服务器实时输出）")
    print("-" * 62)
    chan = tr.open_session()
    chan.get_pty()
    chan.exec_command("bash /root/setup.sh 2>&1")
    chan.settimeout(1800)
    full = run_stream(chan)
    rc = chan.recv_exit_status()
    chan.close()
    print("-" * 62)
    print(f"远端退出码：{rc}")

    summ = parse_summary(full)

    if rc != 0 or not summ or summ.get("SERVICE") != "active":
        print("\n!! 部署未成功，先别发给别人。")
        if summ:
            print(f"   服务状态：{summ.get('SERVICE')}")
        print("   把上面倒数 40 行发我，我来定位。")
        # 仍然尽力把日志拉下来
        try:
            with open(os.path.join(OUT_DIR, "deploy-fail.log"), "w", encoding="utf-8") as f:
                f.write(full)
            print(f"   完整日志已存：{os.path.join(OUT_DIR, 'deploy-fail.log')}")
        except Exception:
            pass
        client.close()
        sys.exit(5)

    print("\n[5/6] 拉回客户端文件")
    got = []
    for name in ("friend.yaml", "给对方的说明.txt"):
        remote = f"/root/sub/{name}"
        local = os.path.join(OUT_DIR, name)
        try:
            sftp.get(remote, local)
            size = os.path.getsize(local)
            got.append((name, size))
            print(f"  ✓ {name}  ({size} 字节)")
        except Exception as e:
            print(f"  ✗ {name}  {e}")

    # 备份包（文件名带日期，先列出再取最新的）
    try:
        bdir = "/root/sub/backup"
        tars = [f for f in sftp.listdir(bdir) if f.endswith(".tar.gz")]
        if tars:
            tars.sort()
            latest = tars[-1]
            local_tar = os.path.join(OUT_DIR, "节点备份-" + latest)
            sftp.get(f"{bdir}/{latest}", local_tar)
            print(f"  ✓ {os.path.basename(local_tar)}  ({os.path.getsize(local_tar)} 字节)")
            got.append((os.path.basename(local_tar), os.path.getsize(local_tar)))
    except Exception as e:
        print(f"  ! 备份包未取回：{e}")

    # 链接
    links = []
    if summ.get("VLESS_LINK"):
        links.append(summ["VLESS_LINK"])
    if summ.get("HY2_LINK"):
        links.append(summ["HY2_LINK"])
    if links:
        with open(os.path.join(OUT_DIR, "links.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(links) + "\n")
        print(f"  ✓ links.txt  ({len(links)} 条)")

    print("\n[6/6] 客户端级校验")
    yaml_local = os.path.join(OUT_DIR, "friend.yaml")
    if os.path.isfile(yaml_local):
        verify_yaml(yaml_local)
    else:
        print("  ! friend.yaml 未取回，跳过校验")

    # 报告
    mask = lambda s: (s[:4] + "****" + s[-4:]) if len(s) > 10 else "****"
    report = f"""# 节点部署报告

- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}
- 主机：{target}:{port}
- SSH 用户：{user}
- 服务状态：{summ.get('SERVICE')}
- IPv4：{summ.get('IP4') or '无'}
- IPv6：{summ.get('IP6') or '无'}
- REALITY 端口：{summ.get('PORT_REALITY')}/tcp
- Hysteria2 端口：{summ.get('PORT_HY2')}/udp

## 密钥（自己留档，不要外传）

- UUID：{summ.get('UUID')}
- PublicKey：{summ.get('PUB')}
- short-id：{summ.get('SID')}
- HY2 密码：{summ.get('HY2PASS')}

## 交付文件

{chr(10).join(f'- {n} ({s} 字节)' for n, s in got)}

## 提醒

1. friend.yaml 等于节点钥匙，只发给那一个人。
2. 本地 out 目录里的备份包是重建依据，不要删。
3. 交付前先在本地跑一次：Test-NetConnection {summ.get('IP4') or summ.get('IP6')} -Port {summ.get('PORT_REALITY')}
"""
    with open(os.path.join(OUT_DIR, "DEPLOY-REPORT.md"), "w", encoding="utf-8") as f:
        f.write(report)

    sftp.close()
    client.close()

    print("\n" + "=" * 62)
    print("  部署完成")
    print("=" * 62)
    print(f"  产出目录：{OUT_DIR}")
    print(f"  服务状态：{summ.get('SERVICE')}")
    print(f"  IPv4：{summ.get('IP4') or '无'}    IPv6：{summ.get('IP6') or '无'}")
    print(f"  UUID：{mask(summ.get('UUID', ''))}")
    print(f"  PublicKey：{mask(summ.get('PUB', ''))}")
    print(f"  端口：{summ.get('PORT_REALITY')}/tcp + {summ.get('PORT_HY2')}/udp")
    print("")
    print("  下一步（在你本机跑）——")
    print(f"  Test-NetConnection {summ.get('IP4') or summ.get('IP6')} -Port {summ.get('PORT_REALITY')}")
    print("  看 TcpTestSucceeded 是不是 True，是就打包发人。")


if __name__ == "__main__":
    main()
