#!/bin/sh
set -eu
umask 077
unbound_pid=''
hostapd_pid=''
dnsmasq_pid=''
cleanup() {
  for pid in "$hostapd_pid" "$dnsmasq_pid" "$unbound_pid"; do
    [ -z "$pid" ] || kill "$pid" 2>/dev/null || true
  done
  for pid in "$hostapd_pid" "$dnsmasq_pid" "$unbound_pid"; do
    [ -z "$pid" ] || wait "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT
trap 'exit 0' INT TERM

: "${DOWNSTREAM_IF:?DOWNSTREAM_IF is required}"
: "${DOWNSTREAM_ADDR:=10.77.0.1/24}"
: "${DOWNSTREAM_SUBNET:=10.77.0.0/24}"
: "${CLIENT_MTU:=1400}"
: "${DHCP_START:=10.77.0.20}"
: "${DHCP_END:=10.77.0.200}"
: "${DHCP_LEASE:=12h}"
: "${DNS_SERVERS:=1.1.1.1,9.9.9.9}"
: "${DOWNSTREAM_MODE:=ethernet}"
: "${WIFI_CLIENT_ISOLATION:=1}"
: "${ETHERNET_IF:=}"
: "${ETHERNET_ADDR:=10.79.0.1/24}"
: "${ETHERNET_SUBNET:=10.79.0.0/24}"
: "${ETHERNET_DHCP_START:=10.79.0.20}"
: "${ETHERNET_DHCP_END:=10.79.0.200}"

gateway_addr=${DOWNSTREAM_ADDR%/*}
ethernet_gateway_addr=${ETHERNET_ADDR%/*}

cat > /tmp/dnsmasq.conf <<EOF
interface=${DOWNSTREAM_IF}
bind-dynamic
except-interface=lo
dhcp-range=${DHCP_START},${DHCP_END},${DHCP_LEASE}
dhcp-option=option:router,${gateway_addr}
dhcp-option=option:dns-server,${gateway_addr}
dhcp-option=option:mtu,${CLIENT_MTU}
domain-needed
bogus-priv
port=0
EOF

if [ -n "$ETHERNET_IF" ]; then
  cat >> /tmp/dnsmasq.conf <<EOF
interface=${ETHERNET_IF}
dhcp-range=${ETHERNET_IF},${ETHERNET_DHCP_START},${ETHERNET_DHCP_END},${DHCP_LEASE}
dhcp-option=${ETHERNET_IF},option:router,${ethernet_gateway_addr}
dhcp-option=${ETHERNET_IF},option:dns-server,${ethernet_gateway_addr}
dhcp-option=${ETHERNET_IF},option:mtu,${CLIENT_MTU}
EOF
fi

cat > /tmp/unbound.conf <<EOF
server:
  interface: ${gateway_addr}
  port: 53
  do-ip4: yes
  do-ip6: no
  do-udp: yes
  do-tcp: yes
  access-control: ${DOWNSTREAM_SUBNET} allow
  outgoing-interface: ${gateway_addr}
  username: unbound
  directory: /tmp
  pidfile: /tmp/unbound.pid
  logfile: ""
  use-syslog: no
  verbosity: 1
  tcp-upstream: yes
${ETHERNET_IF:+  interface: ${ethernet_gateway_addr}}
${ETHERNET_IF:+  access-control: ${ETHERNET_SUBNET} allow}
forward-zone:
  name: "."
EOF

old_ifs=$IFS
IFS=,
for dns_server in $DNS_SERVERS; do
  printf '  forward-addr: %s\n' "$dns_server" >> /tmp/unbound.conf
done
IFS=$old_ifs

unbound -d -c /tmp/unbound.conf &
unbound_pid=$!

if [ "$DOWNSTREAM_MODE" = wifi ]; then
  case "$WIFI_CLIENT_ISOLATION" in 0|1) ;; *) echo 'Invalid Wi-Fi client isolation setting' >&2; exit 2;; esac
  : "${WIFI_SSID_HEX:?WIFI_SSID_HEX is required}"
  wifi_psk=$(cat /run/secrets/wifi_psk)
  case "$wifi_psk" in *[!0-9a-fA-F]*|'') echo 'Invalid Wi-Fi PSK' >&2; exit 2;; esac
  [ "${#wifi_psk}" -eq 64 ] || exit 2
  wifi_channel=${WIFI_CHANNEL:-6}
  wifi_band=${WIFI_BAND:-}
  if [ -z "$wifi_band" ]; then
    if [ "$wifi_channel" -le 14 ]; then wifi_band=2.4; else wifi_band=5; fi
  fi
  case "$wifi_band:$wifi_channel" in
    2.4:1|2.4:2|2.4:3|2.4:4|2.4:5|2.4:6|2.4:7|2.4:8|2.4:9|2.4:10|2.4:11|2.4:12|2.4:13|2.4:14) ;;
    5:36|5:40|5:44|5:48|5:52|5:56|5:60|5:64|5:100|5:104|5:108|5:112|5:116|5:120|5:124|5:128|5:132|5:136|5:140|5:144|5:149|5:153|5:157|5:161|5:165|5:169|5:173|5:177) ;;
    *) echo 'Channel does not match Wi-Fi band' >&2; exit 2;;
  esac
  case "$wifi_channel" in
    1|2|3|4|5|6|7|8|9|10|11|12|13|14)
      wifi_hw_mode=g
      wifi_generation=''
      ;;
    *)
      wifi_hw_mode=a
      wifi_generation='ieee80211ac=1'
      ;;
  esac
  cat > /tmp/hostapd.conf <<EOF
interface=${DOWNSTREAM_IF}
driver=nl80211
ssid2=${WIFI_SSID_HEX}
country_code=${WIFI_COUNTRY:-US}
hw_mode=${wifi_hw_mode}
channel=${wifi_channel}
ieee80211n=1
${wifi_generation}
wmm_enabled=1
ap_isolate=${WIFI_CLIENT_ISOLATION}
auth_algs=1
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_psk=${wifi_psk}
EOF
  hostapd /tmp/hostapd.conf &
  hostapd_pid=$!
elif [ "$DOWNSTREAM_MODE" != ethernet ]; then
  echo "DOWNSTREAM_MODE must be ethernet or wifi" >&2
  exit 2
fi

dnsmasq --keep-in-foreground --conf-file=/tmp/dnsmasq.conf &
dnsmasq_pid=$!
# A live DHCP process alone does not mean DNS or the AP is working.
while :; do
  for process in "unbound:$unbound_pid" "hostapd:$hostapd_pid" "dnsmasq:$dnsmasq_pid"; do
    name=${process%%:*}
    pid=${process#*:}
    [ -n "$pid" ] || continue
    if ! kill -0 "$pid" 2>/dev/null; then
      code=0
      wait "$pid" || code=$?
      [ "$code" -ne 0 ] || code=1
      echo "$name exited unexpectedly (status $code)" >&2
      exit "$code"
    fi
  done
  sleep 1
done
