#!/usr/bin/env bash
# 单用户节点服务端一键脚本（非交互版）
# 由 deploy.py 上传到 /root/setup.sh 后执行
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

REALITY_PORT=16175
HY2_PORT=8443
SNI=www.microsoft.com
HY2_SNI=www.bing.com

log() { echo ""; echo ">>>>> $*"; }

[ "$(id -u)" = "0" ] || { echo "FATAL: 需要 root"; exit 1; }

# ---------- 1. 系统信息 ----------
log "[1/9] 系统信息"
. /etc/os-release 2>/dev/null || true
echo "OS       : ${PRETTY_NAME:-unknown}"
echo "KERNEL   : $(uname -r)"
echo "ARCH     : $(uname -m)"
echo "DISK     : $(df -h / | awk 'NR==2{print $4" free / "$2" total"}')"
echo "MEM      : $(free -m | awk 'NR==2{print $2" MB"}')"

# ---------- 2. 依赖 ----------
log "[2/9] 安装依赖"
apt-get update -qq
apt-get install -y -qq curl openssl ca-certificates ufw >/dev/null
echo "依赖就绪"

# ---------- 3. 内核参数 ----------
log "[3/9] BBR + 缓冲区"
cat > /etc/sysctl.d/99-proxy.conf <<'SYSCTL'
net.core.default_qdisc=fq
net.ipv4.tcp_congestion_control=bbr
net.ipv4.tcp_fastopen=3
net.core.rmem_max=16777216
net.core.wmem_max=16777216
net.ipv4.tcp_rmem=4096 87380 16777216
net.ipv4.tcp_wmem=4096 65536 16777216
net.ipv4.tcp_mtu_probing=1
fs.file-max=1000000
SYSCTL
sysctl --system >/dev/null 2>&1
echo "拥塞控制: $(sysctl -n net.ipv4.tcp_congestion_control)"
echo "qdisc   : $(sysctl -n net.core.default_qdisc)"

# ---------- 4. sing-box ----------
log "[4/9] 安装 sing-box"
if ! command -v sing-box >/dev/null 2>&1; then
  bash -c "$(curl -fsSL https://sing-box.app/deb-install.sh)"
fi
echo "$(sing-box version | head -1)"

# ---------- 5. 密钥 ----------
log "[5/9] 生成密钥"
UUID=$(sing-box generate uuid)
KP=$(sing-box generate reality-keypair)
PRIV=$(echo "$KP" | grep -i private | awk '{print $2}')
PUB=$(echo "$KP"  | grep -i public  | awk '{print $2}')
SID=$(sing-box generate rand --hex 8)
HY2_PASS=$(sing-box generate rand --base64 24 | tr -d '=' | tr '+/' '-_')
echo "UUID      : $UUID"
echo "PublicKey : $PUB"
echo "short-id  : $SID"

# ---------- 6. 服务端配置 ----------
log "[6/9] 写配置"
mkdir -p /etc/sing-box
if [ -f /etc/sing-box/config.json ]; then
  cp /etc/sing-box/config.json "/etc/sing-box/config.json.bak.$(date +%s)"
  echo "已备份旧配置"
fi

openssl req -x509 -nodes -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
  -keyout /etc/sing-box/hy2.key -out /etc/sing-box/hy2.crt \
  -subj "/CN=${HY2_SNI}" -days 3650 2>/dev/null
chmod 600 /etc/sing-box/hy2.key

cat > /etc/sing-box/config.json <<JSON
{
  "log": { "level": "warn", "timestamp": true },
  "inbounds": [
    {
      "type": "vless",
      "tag": "reality-in",
      "listen": "::",
      "listen_port": ${REALITY_PORT},
      "users": [ { "uuid": "${UUID}", "flow": "xtls-rprx-vision", "name": "friend" } ],
      "tls": {
        "enabled": true,
        "server_name": "${SNI}",
        "reality": {
          "enabled": true,
          "handshake": { "server": "${SNI}", "server_port": 443 },
          "private_key": "${PRIV}",
          "short_id": ["${SID}"]
        }
      }
    },
    {
      "type": "hysteria2",
      "tag": "hy2-in",
      "listen": "::",
      "listen_port": ${HY2_PORT},
      "users": [ { "password": "${HY2_PASS}", "name": "friend" } ],
      "masquerade": "https://news.ycombinator.com/",
      "tls": {
        "enabled": true,
        "alpn": ["h3"],
        "certificate_path": "/etc/sing-box/hy2.crt",
        "key_path": "/etc/sing-box/hy2.key"
      }
    }
  ],
  "outbounds": [ { "type": "direct", "tag": "direct" } ]
}
JSON

sing-box check -c /etc/sing-box/config.json
echo "配置校验通过"

# ---------- 7. 服务 ----------
log "[7/9] 启动服务"
mkdir -p /etc/systemd/system/sing-box.service.d
printf '[Service]\nRestart=always\nRestartSec=3\nLimitNOFILE=1000000\n' \
  > /etc/systemd/system/sing-box.service.d/override.conf
systemctl daemon-reload
systemctl enable sing-box >/dev/null 2>&1 || true
systemctl restart sing-box
sleep 3
echo "服务状态: $(systemctl is-active sing-box)"
echo "监听端口:"
ss -tulnp 2>/dev/null | grep -E ":${REALITY_PORT}|:${HY2_PORT}" || echo "  (未看到监听，需排查)"

# ---------- 8. 防火墙 ----------
log "[8/9] 防火墙"
ufw --force reset >/dev/null 2>&1 || true
ufw default deny incoming >/dev/null 2>&1
ufw default allow outgoing >/dev/null 2>&1
ufw allow 22/tcp >/dev/null 2>&1
ufw allow ${REALITY_PORT}/tcp >/dev/null 2>&1
ufw allow ${HY2_PORT}/udp >/dev/null 2>&1
ufw --force enable >/dev/null 2>&1
ufw status | grep -E "22|${REALITY_PORT}|${HY2_PORT}"

echo ""
echo "最近日志（找 error/fail）："
journalctl -u sing-box -n 20 --no-pager 2>/dev/null | grep -iE 'error|fail|panic' && echo "!! 上面有错误" || echo "无错误"

# ---------- 9. 探测地址 + 生成 YAML ----------
log "[9/9] 探测公网地址并生成客户端配置"
IP6=$(curl -6 -s --max-time 8 https://ifconfig.co 2>/dev/null || true)
IP4=$(curl -4 -s --max-time 8 https://ifconfig.co 2>/dev/null || true)
[ -z "${IP4:-}" ] && IP4=$(curl -4 -s --max-time 8 https://api.ipify.org 2>/dev/null || true)
IP4=$(echo "${IP4:-}" | tr -d '[:space:]')
IP6=$(echo "${IP6:-}" | tr -d '[:space:]')
echo "IPv4: ${IP4:-未探到}"
echo "IPv6: ${IP6:-无公网IPv6}"

if [ -z "${IP4:-}" ] && [ -z "${IP6:-}" ]; then
  echo "FATAL: 公网地址探测失败，无法生成客户端配置"
  exit 1
fi

mkdir -p /root/sub /root/sub/backup

NODES=""
GROUPLIST=""

# 命名：有 IPv4 时 IPv4 叫「节点-主」；只有 IPv6 时 IPv6 才叫「节点-主」
# 保证客户端永远存在一个叫「节点-主」的节点
V4_NAME=""
V6_NAME=""
if [ -n "${IP4:-}" ] && [ -n "${IP6:-}" ]; then
  V4_NAME="节点-主"; V6_NAME="节点-备1"
elif [ -n "${IP4:-}" ]; then
  V4_NAME="节点-主"
elif [ -n "${IP6:-}" ]; then
  V6_NAME="节点-主"
fi

if [ -n "${V4_NAME}" ]; then
  NODES+="    - name: \"${V4_NAME}\"
      type: vless
      server: ${IP4}
      port: ${REALITY_PORT}
      uuid: \"${UUID}\"
      network: tcp
      udp: true
      tls: true
      flow: xtls-rprx-vision
      servername: ${SNI}
      client-fingerprint: chrome
      reality-opts:
        public-key: \"${PUB}\"
        short-id: \"${SID}\"
"
  GROUPLIST+="\"${V4_NAME}\", "
fi

if [ -n "${V6_NAME}" ]; then
  NODES+="    - name: \"${V6_NAME}\"
      type: vless
      server: ${IP6}
      port: ${REALITY_PORT}
      uuid: \"${UUID}\"
      network: tcp
      udp: true
      tls: true
      flow: xtls-rprx-vision
      servername: ${SNI}
      client-fingerprint: chrome
      reality-opts:
        public-key: \"${PUB}\"
        short-id: \"${SID}\"
"
  GROUPLIST+="\"${V6_NAME}\", "
fi

HY2_HOST="${IP4:-$IP6}"
NODES+="    - name: \"节点-备2\"
      type: hysteria2
      server: ${HY2_HOST}
      port: ${HY2_PORT}
      password: \"${HY2_PASS}\"
      sni: ${HY2_SNI}
      skip-cert-verify: true
      alpn:
        - h3
      up: \"30 Mbps\"
      down: \"150 Mbps\"
"
GROUPLIST+="\"节点-备2\""

cat > /root/sub/friend.yaml <<YAML
# 这份文件不要修改任何内容，改了就断线
mixed-port: 7890
allow-lan: false
bind-address: '*'
mode: rule
log-level: warning
ipv6: true
external-controller: 127.0.0.1:47890
secret: ""

dns:
  enable: true
  ipv6: true
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - '*.lan'
    - '*.local'
    - '+.msftconnecttest.com'
    - '+.msftncsi.com'
    - '+.pool.ntp.org'
    - 'time.windows.com'
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  nameserver:
    - https://223.5.5.5/dns-query
    - https://1.12.12.12/dns-query
  proxy-server-nameserver:
    - https://223.5.5.5/dns-query
  fallback:
    - https://1.1.1.1/dns-query
    - https://dns.google/dns-query
  fallback-filter:
    geoip: true
    geoip-code: CN
    ipcidr:
      - 240.0.0.0/4
  nameserver-policy:
    'geosite:cn,private':
      - https://223.5.5.5/dns-query
      - https://119.29.29.29/dns-query

proxies:
${NODES}
proxy-groups:
  - name: 手动选择
    type: select
    proxies: [自动选择, ${GROUPLIST}, DIRECT]
  - name: 自动选择
    type: fallback
    proxies: [${GROUPLIST}]
    url: https://www.gstatic.com/generate_204
    interval: 180

rules:
  - GEOIP,LAN,DIRECT,no-resolve
  - GEOSITE,cn,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,手动选择
YAML

# 单条链接（iOS / v2rayN 用；纯 IPv6 需加方括号）
URI_HOST="${IP4:-}"
[ -z "${URI_HOST}" ] && URI_HOST="[${IP6}]"
VLINK="vless://${UUID}@${URI_HOST}:${REALITY_PORT}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=${SNI}&fp=chrome&pbk=${PUB}&sid=${SID}&type=tcp#node"
HLINK="hysteria2://${HY2_PASS}@${URI_HOST}:${HY2_PORT}?sni=${HY2_SNI}&insecure=1#node"

cat > /root/sub/给对方的说明.txt <<'TXT'
=====================  三 步 走  =====================

第 1 步：装 FlClash
  打开 https://github.com/chen08209/FlClash/releases
  点最新版本的 Assets，下载：
    Windows  → FlClash-x.x.x-windows-amd64-installer.exe
    安卓     → FlClash-x.x.x-android-arm64.apk
  iPhone 用不了这个，用另一条 vless:// 链接，见文末。

第 2 步：导入配置
  打开 FlClash → 左侧「配置」→ 右上角 + → 从文件导入
  选我发你的 friend.yaml
  导入后点一下这个配置，让它显示为当前选中（激活）

第 3 步：开代理
  左侧「代理」→ 组选「手动选择」→ 上面点「自动选择」
  左侧「设置」→ 打开「系统代理」

然后浏览器打开 google.com，能开就成了。

=====================  不 行 怎 么 办  =====================

① 先在「代理」页点右上角的闪电按钮测延迟
   - 全部显示超时 → 你的网络本身有问题，换手机热点再试
   - 有数字、但网页打不开 → 在「手动选择」里把「自动选择」
     依次换成列表里的每一个节点，逐个试（一般「节点-主」就行）

② 还是不行 → 到左侧「连接」页截图给我
   （要能看到有没有流量在走、走的哪个节点）

③ 能上 Google 但某个软件不行
   → 那个软件不读系统代理，属于软件自身设置问题，与节点无关

=====================  别 做 这 些  =====================

× 别修改 friend.yaml 里的任何内容（尤其 uuid、public-key）
× 别打开 TUN 模式（会和虚拟网卡冲突）
× 别把这个文件转发给第三个人

=====================  文 件 丢 了  =====================

跟我说一声，我三十秒能再发你一份。
TXT

cp /etc/sing-box/config.json /etc/sing-box/hy2.crt /etc/sing-box/hy2.key /root/sub/backup/
tar czf /root/sub/backup/server-$(date +%F).tar.gz -C /root/sub/backup config.json hy2.crt hy2.key 2>/dev/null || true
cp /root/sub/friend.yaml /root/sub/backup/

echo ""
echo "生成文件："
ls -lh /root/sub/ | grep -v '^total'
echo ""
echo "YAML 行数: $(wc -l < /root/sub/friend.yaml)"

# ---------- 结构化摘要（供 deploy.py 解析）----------
echo ""
echo "===SUMMARY_BEGIN==="
echo "IP4=${IP4:-}"
echo "IP6=${IP6:-}"
echo "UUID=${UUID}"
echo "PUB=${PUB}"
echo "SID=${SID}"
echo "HY2PASS=${HY2_PASS}"
echo "PORT_REALITY=${REALITY_PORT}"
echo "PORT_HY2=${HY2_PORT}"
echo "SERVICE=$(systemctl is-active sing-box)"
echo "VLESS_LINK=${VLINK}"
echo "HY2_LINK=${HLINK}"
echo "===SUMMARY_END==="
echo ""
echo "ALL DONE"
