#!/bin/bash
# Deterministic fixtures; never source or modify the installed daemon/configuration.
source_file="${1:-root/usr/share/wechatpush/wechatpush}"
testdir=$(mktemp -d) || exit 1
trap 'rm -rf "$testdir"' EXIT
sed -n '/^tplink_neigh_reachable() {/,/^}/p; /^tplink_reachable() {/,/^}/p; /^tplink_hold_offline() {/,/^}/p; /^qwrt_arping_rescue() {/,/^}/p; /^down() {/,/^}/p' "$source_file" > "$testdir/functions.sh"
. "$testdir/functions.sh"
set -- "$testdir"
lua() { :; }
refresh_tplink_fallback() { :; }

dir="$1"
devices_json="$dir/devices.json"
tmp_devices_json="$dir/devices.tmp"
getmac() { echo 'aa:bb:cc:dd:ee:ff'; }
getping() { return "$test_native"; }
getname() { echo 'fixture'; }
getinterface() { echo 'br-lan'; }
silent_run() { :; }
tplink_mac_state() { printf '%s' "$test_tplink"; }
# Real tplink_reachable: REACHABLE/DELAY neighbour with matching MAC is
# proof, otherwise two 1-second pings decide; residual conntrack must not veto.
ip() { printf '%s' "$test_neigh"; }
ping() { printf '%s' "$*" > "$testdir/ping_args"; return "$test_ping"; }
test_neigh='192.0.2.1 dev br-lan lladdr AA:BB:CC:DD:EE:FF REACHABLE'; test_ping=1
tplink_reachable 192.0.2.1 aa:bb:cc:dd:ee:ff || { echo 'FAIL reachable neighbour veto'; exit 1; }
test_neigh='192.0.2.1 dev br-lan lladdr aa:bb:cc:dd:ee:ff DELAY'
tplink_reachable 192.0.2.1 aa:bb:cc:dd:ee:ff || { echo 'FAIL delay neighbour veto'; exit 1; }
test_neigh='192.0.2.1 dev br-lan lladdr 11:22:33:44:55:66 REACHABLE'
tplink_reachable 192.0.2.1 aa:bb:cc:dd:ee:ff && { echo 'FAIL wrong-MAC neighbour veto'; exit 1; }
# Residual conntrack entries must not veto TP offline.
test_neigh='192.0.2.1 dev br-lan FAILED'; test_ping=1
rm -f "$testdir/ping_args"
tplink_reachable 192.0.2.1 aa:bb:cc:dd:ee:ff && { echo 'FAIL residual conntrack vetoed offline'; exit 1; }
[ -f "$testdir/ping_args" ] || { echo 'FAIL ping not used after conntrack removal'; exit 1; }
# Matching neighbour without a usable state, conntrack missing: ping fallback
# uses two probes to tolerate Wi-Fi DTIM sleep jitter.
test_neigh='192.0.2.1 dev br-lan FAILED'; test_ping=0
rm -f "$testdir/ping_args"
tplink_reachable 192.0.2.1 aa:bb:cc:dd:ee:ff || { echo 'FAIL ping veto'; exit 1; }
[ "$(cat "$testdir/ping_args")" = '-c 2 -W 1 192.0.2.1' ] || { echo 'FAIL ping arguments'; exit 1; }
test_ping=1
tplink_reachable 192.0.2.1 aa:bb:cc:dd:ee:ff && { echo 'FAIL dead device veto'; exit 1; }
echo 'PASS: reachability veto (REACHABLE/DELAY neighbour / 2-probe ping, no conntrack veto)'
tplink_reachable() { [ "$test_reachable" = 1 ]; }
down_timeout=0
timeout_retry_count=1
reset_device() { echo '{"devices":[{"ip":"192.0.2.1","mac":"aa:bb:cc:dd:ee:ff","name":"fixture","interface":"br-lan","status":"online"}]}' > "$devices_json"; }
expect_state() { actual=$(jq -r '.devices[0].status' "$devices_json"); [ "$actual" = "$1" ] || { echo "FAIL $case expected=$1 actual=$actual"; exit 1; }; }
for qwrt_online_enable in 0 1; do
  for tplink_enable in 0 1; do
    for test_native in 0 1; do
      for test_tplink in online offline unknown '' unmanaged pending absent absent_stale; do
       for test_reachable in 0 1; do
        case="$qwrt_online_enable/$tplink_enable/$test_native/$test_tplink/$test_reachable"
        reset_device
        down 192.0.2.1
        down 192.0.2.1
        expected=online
        # 'offline' (explicit disconnect event) is instant; 'absent'
        # (vanished, no event) must NEVER offline (printer sleep).
        if { [ "$tplink_enable" = 1 ] && [ "$test_reachable" = 0 ] && [ "$test_tplink" = offline ]; } || { [ "$test_native" = 1 ] && { [ "$tplink_enable" = 0 ] || { [ "$test_tplink" = unmanaged ] || [ "$test_tplink" = absent_stale ]; }; }; }; then expected=offline; fi
        expect_state "$expected"
       done
      done
    done
  done
done
echo 'PASS: 128 native/legacy/auxiliary/reachable state combinations'
# Absent (vanished, NO disconnect event): never offline, however long,
# and no ping / neighbour check on this path (Jarod 2026-12-28: log has
# no disconnect -> do not report). Returning to the table produces no
# connection push either (status stayed online, up() early-returns).
tplink_enable=1; qwrt_online_enable=1; test_tplink=absent; test_reachable=0
ping() { echo 'FAIL: ping used on absent path'; exit 1; }
ip() { echo 'FAIL: neighbour check used on absent path'; exit 1; }
tplink_neigh_reachable() { echo 'FAIL: neighbour check used on absent path'; exit 1; }
reset_device
down 192.0.2.1
expect_state online
jq -e '.devices[0] | has("qwrt_offline_since") | not' "$devices_json" >/dev/null || { echo 'FAIL absent stamped a pending marker'; exit 1; }
# Still absent far beyond any old timeout, with a stale marker: online
jq --argjson since "$(($(date +%s) - 86400))" '.devices[0].qwrt_offline_since = $since | .devices[0].qwrt_offline_retries = 99' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
down 192.0.2.1
expect_state online
jq -e '.devices[0] | has("qwrt_offline_since") | not' "$devices_json" >/dev/null || { echo 'FAIL absent did not clear stale marker'; exit 1; }
echo 'PASS: absent never offlines, no ping/neighbour/timeout (printer sleep)'
reset_device
tplink_enable=1; test_tplink=online
jq '.devices[0].name="unknown"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
down 192.0.2.1
[ "$(jq -r '.devices[0].name' "$devices_json")" = fixture ] || exit 1
expect_state online
echo 'PASS: auxiliary online branch refreshes device names without changing presence'
# Returning TP-LINK presence must clear prior QWRT debounce markers.
qwrt_online_enable=1; tplink_enable=1; test_native=1; test_tplink=online
echo '{"devices":[{"ip":"192.0.2.1","status":"unknown","qwrt_offline_since":1,"qwrt_offline_retries":3}]}' > "$devices_json"
down 192.0.2.1
expect_state online
jq -e '.devices[0] | has("qwrt_offline_since") | not' "$devices_json" >/dev/null || exit 1
echo 'PASS: auxiliary presence clears pending offline counters'

# An already-offline wireless client recovered before notification preparation.
sed -n '/^down_send() {/,/^}/p' "$source_file" >> "$testdir/functions.sh"
. "$testdir/functions.sh"
tplink_reachable() { [ "$test_reachable" = 1 ]; }
blackwhitelist() { return 0; }
clear_offline_devices() { :; }
current_device() { echo 'FAIL: unexpected offline notification'; exit 1; }
tplink_enable=1; test_tplink=online; notification_offline=1
reset_device
jq '.devices[0].status="offline"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
content=''
down_send
expect_state online
[ "$offline_push_pending" = 0 ] && [ -z "$content" ] || exit 1
echo 'PASS: recovered wireless client is cancelled before notification content'

# TP-LINK offline blocks up() only while the device does not answer;
# a reachable device (missed online event / wired move) may come online.
sed -n '/^up() {/,/^}/p' "$source_file" >> "$testdir/functions.sh"
. "$testdir/functions.sh"
tplink_reachable() { [ "$test_reachable" = 1 ]; }
getping() { echo 'FAIL: local probe used for unreachable TP-LINK offline/pending' >&2; exit 1; }
test_reachable=0
for test_tplink in offline pending; do
    reset_device
    jq '.devices[0].status="offline"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
    up 192.0.2.1
    expect_state offline
done
echo 'PASS: unreachable TP-LINK offline/pending client cannot resurrect in up()'
# offline or pending + reachable: up() proceeds to the native probe
# (getping stubbed to report online); device returns to online list.
# pending must not block a device that demonstrably answers.
getping() { return 0; }
check_http_access() { echo ''; }
blackwhitelist() { return 1; }
notification_online=''
up_timeout=0
test_reachable=1
for test_tplink in offline pending; do
    reset_device
    jq '.devices[0].status="offline"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
    up 192.0.2.1
    expect_state online
done
echo 'PASS: reachable TP-LINK offline/pending client can come back online in up()'
# down_send cancels when the device answers again before notification.
test_tplink=offline; test_reachable=1; notification_offline=1
reset_device
jq '.devices[0].status="offline"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
content=''
down_send
expect_state online
[ "$offline_push_pending" = 0 ] && [ -z "$content" ] || exit 1
echo 'PASS: reachable client cancelled in down_send before notification'

# down_send: an absent device in the offline list (legacy entry) is
# cancelled unconditionally -- no ping, no neighbour check, no push.
tplink_neigh_reachable() { echo 'FAIL: neighbour check used for absent down_send'; exit 1; }
ping() { echo 'FAIL: ping used for absent down_send'; exit 1; }
test_tplink=absent; test_reachable=0; notification_offline=1
reset_device
jq '.devices[0].status="offline"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
content=''
down_send
expect_state online
[ "$offline_push_pending" = 0 ] && [ -z "$content" ] || exit 1
echo 'PASS: absent cancelled in down_send without ping/neighbour check'
# Back in the table after absent: status was online all along, so up()
# early-returns and no "new device connected" push is generated.
getping() { echo 'FAIL: probe used for already-online return'; exit 1; }
test_tplink=online
reset_device
content=''
up 192.0.2.1
expect_state online
[ -z "$content" ] || exit 1
echo 'PASS: return from absent generates no connection push'

# down_send queries tplink_mac_state once for the hold check and once in
# the reachability case (cached), not twice in the case block.
state_calls_file="$testdir/state_calls"
tplink_mac_state() { echo x >> "$state_calls_file"; printf '%s' "$test_tplink"; }
tplink_reachable() { [ "$test_reachable" = 1 ]; }
test_tplink=offline; test_reachable=1; notification_offline=1
reset_device
jq '.devices[0].status="offline"' "$devices_json" > "$tmp_devices_json" && mv "$tmp_devices_json" "$devices_json"
content=''
rm -f "$state_calls_file"
down_send
expect_state online
state_calls=$(wc -l < "$state_calls_file")
[ "$state_calls" -eq 2 ] || { echo "FAIL down_send tplink_mac_state calls=$state_calls"; exit 1; }
echo 'PASS: down_send caches TP state per offline device'
# QWRT arping rescue: idle wired devices vanish from the ARP snapshot
# when the neighbour entry expires; that alone must not offline them
# (PVE-Win10, 2027-01-02). Real getping + rescue, stubbed snapshot/arping.
sed -n '/^getping() {/,/^}/p' "$source_file" >> "$testdir/functions.sh"
. "$testdir/functions.sh"
run_with_tag() { "$@"; }
arping() { printf '%s' "$*" > "$testdir/arping_args"; printf '%s' "$test_arping_out"; }
qwrt_overview_mac_online() { return "$test_arp_snapshot"; }
refresh_qwrt_overview_arp() { :; }
qwrt_online_enable=1; test_arp_snapshot=1
test_arping_out='Unicast reply from 192.0.2.1 [AA:BB:CC:DD:EE:FF]  1.234ms'
rm -f "$testdir/arping_args"
getping 192.0.2.1 aa:bb:cc:dd:ee:ff 10 2 || { echo 'FAIL arping rescue did not report online'; exit 1; }
[ "$(cat "$testdir/arping_args")" = '-I br-lan -c 2 -f -w 1 192.0.2.1' ] || { echo 'FAIL arping arguments'; exit 1; }
test_arping_out='Sent 2 probes (2 broadcast(s))'
getping 192.0.2.1 aa:bb:cc:dd:ee:ff 10 2 && { echo 'FAIL silent arping reported online'; exit 1; }
# Up-confirmation must not rescue: no arping on the up path.
test_arping_out='Unicast reply from 192.0.2.1 [AA:BB:CC:DD:EE:FF]  1.234ms'
rm -f "$testdir/arping_args"
getping 192.0.2.1 aa:bb:cc:dd:ee:ff 0 1 up && { echo 'FAIL up path rescued by arping'; exit 1; }
[ ! -f "$testdir/arping_args" ] || { echo 'FAIL arping used on up path'; exit 1; }
# Snapshot hit needs no arping.
test_arp_snapshot=0
getping 192.0.2.1 aa:bb:cc:dd:ee:ff 10 2 || { echo 'FAIL snapshot online not reported'; exit 1; }
[ ! -f "$testdir/arping_args" ] || { echo 'FAIL arping used despite snapshot hit'; exit 1; }
# Invalid IPv4 never reaches arping.
test_arp_snapshot=1
qwrt_arping_rescue 999.1.1.1 && { echo 'FAIL invalid IPv4 rescued'; exit 1; }
qwrt_arping_rescue '192.0.2.1;id' && { echo 'FAIL non-IPv4 rescued'; exit 1; }
[ ! -f "$testdir/arping_args" ] || { echo 'FAIL arping used for invalid IPv4'; exit 1; }
echo 'PASS: arping rescue probe (args, silent, up-path, snapshot hit, invalid IPv4)'
# down() integration, unmanaged wired device: snapshot miss + arping
# answer stays online with no pending marker; stale pending markers are
# cleared by the rescue instead of direct-offlining; silence offlines.
tplink_enable=1; only_timeout_push=0; down_timeout=10; timeout_retry_count=2
tplink_mac_state() { printf 'unmanaged'; }
reset_device
down 192.0.2.1
expect_state online
jq -e '.devices[0] | has("qwrt_offline_since") | not' "$devices_json" >/dev/null || { echo 'FAIL rescued device stamped pending'; exit 1; }
echo '{"devices":[{"ip":"192.0.2.1","mac":"aa:bb:cc:dd:ee:ff","name":"fixture","interface":"br-lan","status":"unknown","qwrt_offline_since":1,"qwrt_offline_retries":99}]}' > "$devices_json"
down 192.0.2.1
expect_state online
jq -e '.devices[0] | has("qwrt_offline_since") | not' "$devices_json" >/dev/null || { echo 'FAIL rescue did not clear pending markers'; exit 1; }
test_arping_out='Sent 2 probes (2 broadcast(s))'
echo '{"devices":[{"ip":"192.0.2.1","mac":"aa:bb:cc:dd:ee:ff","name":"fixture","interface":"br-lan","status":"unknown","qwrt_offline_since":1,"qwrt_offline_retries":99}]}' > "$devices_json"
down 192.0.2.1
expect_state offline
echo 'PASS: arping rescue in down() (online, markers cleared, silence offlines)'
