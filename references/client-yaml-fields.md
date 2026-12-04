# mihomo 客户端 YAML 字段速查

面向 FlClash / Clash Verge / mihomo 内核。字段名错一个字符，配置就整体不生效，而且往往只有一句笼统的报错。

## 顶层

| 字段 | 常用值 | 说明 / 错填后果 |
|---|---|---|
| `mixed-port` | `7890` | HTTP + SOCKS 共用端口。和系统里其他代理软件的端口冲突会导致起不来 |
| `allow-lan` | `false` | 要让虚拟机/局域网设备连才改 `true`，同时 `bind-address: '*'` |
| `bind-address` | `'*'` | 只在 `allow-lan: true` 时生效 |
| `mode` | `rule` | `global` 会忽略所有规则，全走代理 |
| `log-level` | `info` / `warning` | 排查期用 `info`，日常 `warning` 少写日志 |
| `ipv6` | `true` | 关掉的话 IPv6 节点无法解析 |
| `external-controller` | `127.0.0.1:47890` | 与 GUI 通信的控制接口。**多个代理客户端同时占用同一端口会打架** |
| `secret` | `""` | 本机自用留空；`allow-lan: true` 时建议设一个 |

## dns

| 字段 | 说明 |
|---|---|
| `enable: true` | 不开的话 `nameserver` 全部无效，DNS 走系统解析 → 污染 |
| `enhanced-mode` | `fake-ip`（浏览器友好、启动快）或 `redir-host`（兼容性好、部分老程序更稳） |
| `fake-ip-range` | `198.18.0.1/16`，不要和局域网网段重叠 |
| `fake-ip-filter` | **必须有**。列出不该被 fake-ip 接管的域名 |
| `default-nameserver` | 用来解析 `nameserver` 里的 DoH 域名，必须是 IP（`223.5.5.5`） |
| `nameserver` | 日常解析，用 DoH（`https://223.5.5.5/dns-query`）避免污染 |
| `proxy-server-nameserver` | 解析**节点服务器域名**用的。节点写 IP 时可省 |
| `nameserver-policy` | 按域名分派解析器，`'geosite:cn,private'` 走国内 DNS |

`fake-ip-filter` 最小可用集：

```yaml
  fake-ip-filter:
    - '*.lan'
    - '*.local'
    - '+.msftconnecttest.com'    # 不加 → Windows 任务栏常驻"无 Internet"
    - '+.msftncsi.com'
    - '+.pool.ntp.org'
    - 'time.windows.com'
```

`nameserver` 全用 `https://` 开头的 DoH。写裸 UDP 的 `223.5.5.5` 在部分网络下会被劫持。

## proxies —— VLESS + REALITY

```yaml
  - name: "节点-主"
    type: vless
    server: 1.2.3.4
    port: 16175
    uuid: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    network: tcp
    udp: true
    tls: true
    flow: xtls-rprx-vision
    servername: www.microsoft.com
    client-fingerprint: chrome
    reality-opts:
      public-key: "服务端生成的 PublicKey"
      short-id: "服务端生成的 short-id"
```

| 字段 | 错填后果 |
|---|---|
| `uuid` | 与服务端 `users[].uuid` 不一致 → **静默超时**，无任何报错 |
| `flow` | 必须是 `xtls-rprx-vision`，与服务端一致。漏写能连但性能与稳定性下降 |
| `servername` | 必须等于服务端 `tls.server_name` |
| `client-fingerprint` | 漏写 → TLS 特征不是浏览器，REALITY 伪装失效 |
| `reality-opts.public-key` | 填成 **private** key 是最常见的错误。客户端要 public |
| `reality-opts.short-id` | 必须与服务端完全一致（含大小写） |
| `udp: true` | 不写则 UDP 流量（QUIC、游戏、部分语音）无法转发 |

**这一类错误全部表现为"连接超时"，没有任何日志提示。** 排查只能逐字符比对，或用 `deploy.py` 的摘要回读服务端实际值。

## proxies —— Hysteria2

```yaml
  - name: "节点-备2"
    type: hysteria2
    server: 1.2.3.4
    port: 8443
    password: "服务端设的密码"
    sni: www.bing.com
    skip-cert-verify: true
    alpn: [h3]
    up: "30 Mbps"
    down: "150 Mbps"
```

| 字段 | 说明 |
|---|---|
| `password` | 服务端 `users[].password` |
| `skip-cert-verify: true` | 服务端用自签证书时必须为 true |
| `alpn: [h3]` | 与服务端 `tls.alpn` 一致 |
| **`up` / `down`** | **必填**。Hysteria2 的拥塞控制依赖这两个值。不填按保守值走，实测速度约为实际带宽的 1/3。按 VPS 真实带宽填 |

## proxy-groups

| 类型 | 行为 | 何时用 |
|---|---|---|
| `select` | 手动挑一个 | 日常主组，用户自己切换 |
| `fallback` | 按顺序测，第一个通的就用 | 自动降级，故障时不用人管 |
| `url-test` | 全部测速，选延迟最低 | 多节点轮询。**注意**：会来回跳，且测速本身消耗流量 |
| `load-balance` | 按策略分流 | 大流量多节点 |

给不熟的人用，主组配 `select`（含 `fallback` 子组），让他默认点「自动选择」即可：

```yaml
proxy-groups:
  - name: 自动选择
    type: fallback
    proxies: [节点-主, 节点-备1, 节点-备2]
    url: https://www.gstatic.com/generate_204
    interval: 180
  - name: 手动选择
    type: select
    proxies: [自动选择, 节点-主, 节点-备1, 节点-备2, DIRECT]
```

组可以引用组，`手动选择` 引用 `自动选择` 是合法的。

## rules

```yaml
rules:
  - GEOIP,LAN,DIRECT,no-resolve
  - GEOSITE,cn,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,手动选择
```

| 要点 | 说明 |
|---|---|
| **`no-resolve`** | 所有 `GEOIP` 规则都要加。不加则每条 IP 规则触发一次 DNS 解析，网页明显变卡 |
| 最后一条必须是 `MATCH` | 兜底规则。缺了它，未匹配的流量行为未定义 |
| `GEOSITE,cn` 在前 | 域名匹配比 IP 匹配快，先过域名能减少解析次数 |
| 规则顺序 | 从上到下第一个命中即生效 |

## 常见整体性错误

| 错误 | 表现 |
|---|---|
| YAML 缩进用 Tab | 解析失败，报错位置和真实错误位置无关 |
| 列表项缩进少一个空格 | 该节点被解析成上一个节点的字段 |
| 组引用了不存在的节点名 | 启动失败或该组不可用 |
| 中文节点名带引号不一致 | 能用，但显示异常；建议统一加双引号 |
| 同时开两个客户端抢系统代理 | 后开的赢，先开的静默失效，表现为"明明开了代理却连不上" |
