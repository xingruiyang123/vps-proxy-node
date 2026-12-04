---
name: vps-proxy-node
description: 自建 VPS 代理节点的完整落地流程——租机、装 sing-box、配 VLESS+REALITY 与 Hysteria2、生成 mihomo/FlClash 客户端 YAML、用真内核校验、分发给别人。当用户说 自建节点、搭机场、VPS 建代理、翻墙节点、REALITY、Hysteria2、sing-box 服务端、给自己/别人弄个节点、mihomo 配置、机场搭建、节点怎么发给别人 时使用。Build and ship a self-hosted proxy node: sing-box server, VLESS/REALITY + Hysteria2, mihomo/FlClash client YAML, verified with the real mihomo kernel before delivery.
---

# 自建 VPS 代理节点

从一台空机器做到「对方导入 YAML 就能用」。全程脚本化，交付前必须用真实内核验过。

## 何时用

- 用户要自建节点 / 搭机场 / 给某人弄个能用的节点
- 已有 VPS，要换协议、换配置、加备用通道
- 节点配好了但客户端导入失败、连不上、时通时断
- 要生成 mihomo / FlClash / Clash 系客户端的 YAML

不适用：纯客户端排错（本 skill 只管服务端到交付这一段）、商业机场的多用户计费面板。

## 三条路，先选对再动手

| 场景 | 服务端 | 客户端 | 用什么 |
|---|---|---|---|
| 单人自用 | 单 UUID | 手写或 GUI | `scripts/setup.sh`（单用户段） |
| 只送一个人 | 单 UUID + 双入口 | 发一份 YAML | `scripts/setup.sh` + 双入口 |
| 多人共用 | 每人独立 UUID | 每人一份 / 订阅 | 服务端按用户数组展开，一人一 UUID |

**一人一 UUID 是硬规矩**，不要多人共用一个。共用之后日志分不清人、泄露连坐、踢人要全员换配置。

## 主流程

```
① 租机        Ubuntu 24.04，1C1G 起
② 安全组      云控制台放行 REALITY 端口/TCP 与 Hysteria2 端口/UDP   ← 脚本改不到
③ 部署        scripts/deploy.py --creds creds/server.txt
④ 验活        外部 Test-NetConnection / socket 探端口
⑤ 校验        真 mihomo 跑 -t（见 scripts/check-yaml.py）
⑥ 打包        YAML + 说明 + 备份 tar.gz
⑦ 交付        发文件 + 三句话
```

`deploy.py` 自动完成 ③④⑤⑥：SSH 登录（直连 IPv4 → IPv6 → SOCKS 代理三级回退）、上传、执行、拉回文件、内核校验。

## 四条红线

**1. 安全组在云控制台，脚本碰不到。**
服务器内部 `ufw` 开了不算数。Vultr/DigitalOcean 的 Firewall、阿里云/腾讯云的安全组都要单独放入方向。漏了这一步，脚本全绿、端口不通，会浪费大量时间查一个不在服务器上的问题。

**2. REALITY 的三个值必须来自同一次生成。**
`private_key`（服务端）/ `public_key`（客户端）/ `short_id`（两端一致）。配错任何一个，客户端**不报错，只超时**。这是最难查的一类故障——没有任何日志提示。
重新生成一对 keypair 后，必须同步更新客户端 YAML，不能只改一边。

**3. `client-fingerprint: chrome` 不能省。**
mihomo 侧不开 uTLS 指纹，TLS 握手就是 Go 的默认特征，和真浏览器对不上，REALITY 的伪装前提就没了。

**4. `fake-ip-filter` 必须包含 Windows 连通性检测域名。**
不加 `+.msftconnecttest.com` 和 `+.msftncsi.com`，任务栏会常驻"无 Internet"图标，用户以为节点坏了。

## 必踩的坑（都是实测出来的）

| 现象 | 真因 | 处置 |
|---|---|---|
| **SOCKS 代理 `connect()` 返回成功，实际没通** | sing-box / mihomo 的混合入站对任何目标都先回成功再异步建连 | 不能拿 SOCKS 的返回值判断可达性，必须读应用层（SSH banner / HTTP 响应）才算数 |
| 客户端一直超时，无任何日志 | REALITY 的 pbk / sid / uuid 有一个字符不对 | 逐字符比对；用 `sing-box generate reality-keypair` 重生成后两端同步 |
| 只有浏览器能用，命令行不行 | 只配了系统代理，没设 `HTTP_PROXY` | 设环境变量，或改用 mixed 入站让程序自己读 |
| 任务栏显示"无 Internet" | `fake-ip-filter` 缺 msftconnecttest | 补 filter 列表 |
| Hysteria2 速度只有几十兆 | 没写 `up` / `down` | 按 VPS 真实带宽填，拥塞控制靠这两个值 |
| 网页打开明显变慢 | GEOIP 规则没加 `no-resolve` | 每条 GEOIP 规则补 `no-resolve`，否则每条都触发 DNS 解析 |
| 客户端导入报格式错误 | IPv4-only 或 IPv6-only 机器上节点命名/组引用错位 | 用 `scripts/check-yaml.py` 跑真内核校验，别只靠肉眼看缩进 |
| 改了服务器配置，只有部分人失效 | 多人共用一个 UUID | 改成一人一 UUID，改配置只影响被改的那个人 |
| 分发后想换一台机器重建 | 没留备份包 | 部署完立刻把 `server-*.tar.gz` 拉回本地，里面有全部密钥，重装后原样恢复，客户端 YAML 一个字都不用改 |

## 关键参数怎么选

**端口**：REALITY 用高位端口（如 16175）比 443 更好——靠 TLS 握手伪装，端口不参与伪装逻辑，高位端口能避开针对 443 的批量扫段。Hysteria2 用另一个高位 UDP 端口（如 8443）。

**SNI / `server_name`**（REALITY 的伪装目标）必须同时满足：
- 支持 TLS 1.3 + HTTP/2
- 域名本身没被墙
- 不挂在 Cloudflare 后面（会连回 CF，特征明显）
- 不是用户自己的域名

稳妥选择：`www.microsoft.com`、`www.apple.com`、`www.lovelive-anime.jp`、`dl.google.com`。

**协议组合**：REALITY 主力 + Hysteria2 备用 +（可选）Shadowsocks-2022 第三备用。三条不同端口、不同协议，一条挂了手动切。单人场景不必上 CDN 中转——多 200ms，且只在 IP 必封时才值得。

## 客户端 YAML 的三层降级

分发给别人时，配置里要自带容错，因为对方不懂、你也不会随时在：

```yaml
proxy-groups:
  - name: 自动选择
    type: fallback          # 按顺序测，第一个通的就用
    proxies: [节点-主, 节点-备1, 节点-备2]
    url: https://www.gstatic.com/generate_204
    interval: 180
  - name: 手动选择
    type: select
    proxies: [自动选择, 节点-主, 节点-备1, 节点-备2, DIRECT]
rules:
  - GEOIP,LAN,DIRECT,no-resolve
  - GEOSITE,cn,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,手动选择
```

IPv4 主、IPv6 备、Hysteria2 兜底。对方什么都不用懂，IPv4 挂了 180 秒内自动跳。

**命名要保证永远存在一个「节点-主」**：只有 IPv6 的机器上，IPv6 节点要叫「节点-主」而不是「节点-备1」，否则说明书里写的名字对不上。

## 脚本

| 文件 | 用途 | 用法 |
|---|---|---|
| `scripts/setup.sh` | 服务端一键脚本，由 deploy.py 上传执行 | 不要手动跑，除非做排错 |
| `scripts/deploy.py` | 本地部署器：SSH 上去装好并把配置拉回 | `python deploy.py --creds creds/server.txt` |
| `scripts/check-yaml.py` | 用真实 mihomo 跑 `-t` 校验客户端配置 | `python check-yaml.py friend.yaml` |
| `assets/server.txt.example` | 凭据文件模板 | 复制成 `creds/server.txt` 后填值 |

`deploy.py` 的凭据文件支持密码和私钥两种登录，直连不通会自动走 SOCKS 代理（默认 `socks5://127.0.0.1:17890`）。

**凭据永远放本地文件，不要让用户贴进聊天窗口。** 服务器 root 密码进聊天记录等于已经泄露，事后必须重置。

## 交付清单

发出去之前，这四项必须齐：

1. `friend.yaml` —— 客户端配置
2. `给对方的说明.txt` —— 三步做法 + 不行怎么办 + 别做什么
3. `server-YYYY-MM-DD.tar.gz` —— **自己留着**，重建依据
4. 外部探活结果 —— 端口从公网真能连上

缺第 3 项，机器被停或换 IP 就只能让对方面对一份全新配置；缺第 4 项，交付的是"看起来配好了"而不是"能用的东西"。

## 参考文件

- `references/protocol-selection.md` —— 协议对比、抗封能力、选型判断
- `references/client-yaml-fields.md` —— mihomo 字段逐个说明与常见错填
- `references/troubleshooting.md` —— 故障树：从"连不上"到具体某一行配置
- `references/distribution.md` —— 分发给别人的形态（文件 / 订阅 / 单条链接）、踢人流程
