-- Scenario matrix for TP-LINK presence judgement. Run: lua5.1 tests/test_tplink_scenarios.lua
package.path = 'root/usr/share/wechatpush/?.lua;' .. package.path
local api = dofile('root/usr/share/wechatpush/tplink_api.lua')
local now = os.time({year=2026, month=12, day=26, hour=14, min=0, sec=0})
local function line(mac, code, t)
    return string.format('<6>%s wstation[123]: 09115%s STA(MAC %s) x',
        os.date('%Y-%m-%d %H:%M:%S', t), code, (mac:gsub(':', '-'):upper()))
end
local function collect(wsta, lines, prev, t)
    local d = api.collect_ssh(wsta, lines, prev, t or now)
    d.updated_at = t or now
    return d
end
local M = 'aa:bb:cc:dd:ee:01'
local prev_online = {updated_at=now-7, wireless={[M]=true}, clients={[M]='online'}, seen_at={[M]=now-7}}

-- 1. Table present, no event -> online (sleeping phone held)
assert(api.state(collect({{mac=M}}, {}, prev_online), M, now) == 'online')
-- 2. Table present (stale row) + latest disconnect event -> offline (iQOO)
assert(api.state(collect({{mac=M}}, {line(M,'002',now-60)}, prev_online), M, now) == 'offline')
-- 3. Table present + disconnect then later online event (roam/reconnect) -> online
assert(api.state(collect({{mac=M}}, {line(M,'002',now-60), line(M,'006',now-30)}, prev_online), M, now) == 'online')
-- 4. Same-second disconnect+online (roam tie) -> online wins
assert(api.state(collect({{mac=M}}, {line(M,'002',now-60), line(M,'001',now-60)}, prev_online), M, now) == 'online')
-- 5. Vanished, no event (quiet departure OR sleeping device) -> absent;
--    caller NEVER offlines it (printer 2026-12-28, Jarod: log has no
--    disconnect -> do not report)
assert(api.state(collect({}, {}, prev_online), M, now) == 'absent')
-- 6. Vanished + disconnect event -> offline
assert(api.state(collect({}, {line(M,'002',now-30)}, prev_online), M, now) == 'offline')
-- 7. Long absent, no transition observed (wired printer) -> absent_stale native
local prev_absent = {updated_at=now-7, wireless={[M]=true}, clients={}, seen_at={[M]=now-3600}}
assert(api.state(collect({}, {}, prev_absent), M, now) == 'absent_stale')
-- 8. Old disconnect event + absent + never observed online -> offline
--    (shell reachable-veto covers the now-wired case)
assert(api.state(collect({}, {line(M,'002',now-3600)}, prev_absent), M, now) == 'offline')
-- 9. Log collection failed (nil lines): vanish still absent, present still online
assert(api.state(collect({}, nil, prev_online), M, now) == 'absent')
assert(api.state(collect({{mac=M}}, nil, prev_online), M, now) == 'online')
-- 10. logs_ok=false cache with offline judgement is not suspended
local c = {state='connected', updated_at=now, wireless={[M]=true}, clients={[M]='offline'}, logs_ok=false}
assert(api.state(c, M, now) == 'offline')
-- 11. Collection failure: hold briefly, native fallback after 5 min
c = {state='request_failed', updated_at=now, wireless={[M]=true}, clients={[M]='online'}, last_connected_at=now-100}
assert(api.state(c, M, now) == 'unknown')
c.last_connected_at = now-301
assert(api.state(c, M, now) == 'absent_stale')
-- 12. Stale connected cache (monitor dead): same fallback
c = {state='connected', updated_at=now-100, wireless={[M]=true}, clients={[M]='online'}, last_connected_at=now-100}
assert(api.state(c, M, now) == 'unknown')
c.updated_at, c.last_connected_at = now-400, now-400
assert(api.state(c, M, now) == 'absent_stale')
-- 13. Mass vanishing (>=4 and >=half): no instant absent
local prev6 = {updated_at=now-7, wireless={}, clients={}, seen_at={}}
for i=1,6 do local m=string.format('aa:bb:cc:dd:ee:%02x',i); prev6.wireless[m]=true; prev6.clients[m]='online'; prev6.seen_at[m]=now-7 end
assert(api.state(collect({}, {}, prev6), 'aa:bb:cc:dd:ee:01', now) == 'absent_stale')
-- 14. Mass vanishing with disconnect events -> offline still instant
local lines = {}
for i=1,6 do lines[#lines+1] = line(string.format('aa:bb:cc:dd:ee:%02x',i), '002', now-30) end
assert(api.state(collect({}, lines, prev6), 'aa:bb:cc:dd:ee:01', now) == 'offline')
-- 15. MAC randomisation: old MAC vanishes (absent), new MAC online
local d = collect({{mac='aa:bb:cc:dd:ee:99'}}, {}, prev_online)
assert(api.state(d, M, now) == 'absent')
assert(api.state(d, 'aa:bb:cc:dd:ee:99', now) == 'online')
-- 16. Prune wireless MAC unseen >7 days; recent absent kept
local prev_old = {updated_at=now-7, wireless={[M]=true, ['aa:bb:cc:dd:ee:02']=true}, clients={},
    seen_at={[M]=now-8*86400, ['aa:bb:cc:dd:ee:02']=now-3600}}
d = collect({}, {}, prev_old)
assert(d.wireless[M] == nil and api.state(d, M, now) == 'unmanaged')
assert(api.state(d, 'aa:bb:cc:dd:ee:02', now) == 'absent_stale')
-- 17. Legacy cache without seen_at: grace stamp, not pruned immediately
d = collect({}, {}, {updated_at=now-7, wireless={[M]=true}, clients={}})
assert(d.wireless[M] == true and d.seen_at[M] == now)
-- 18. Unmanaged (never wireless / wired) and invalid MAC
assert(api.state(collect({}, {}, nil), M, now) == 'unmanaged')
assert(api.state(collect({{mac=M}}, {}, nil), 'not-a-mac', now) == 'unmanaged')
-- 19. Future-dated event (TP clock skew) ignored; vanish still absent
assert(api.state(collect({}, {line(M,'002',now+600)}, prev_online), M, now) == 'absent')
-- 20. absent_since carried across rounds; absent indefinitely --
--     no timeout ever turns a no-event vanish into offline/native
local d1 = collect({}, {}, prev_online, now)
local d2 = collect({}, {}, d1, now+300)
assert(api.state(d2, M, now+300) == 'absent')
local d3 = collect({}, {}, d2, now+901)
assert(api.state(d3, M, now+901) == 'absent')
local d3b = collect({}, {}, d3, now+86400)
assert(api.state(d3b, M, now+86400) == 'absent')
-- 21. Return after absent clears absent_since and is online
local d4 = collect({{mac=M}}, {}, d1, now+30)
assert(api.state(d4, M, now+30) == 'online' and d4.absent_since[M] == nil)
-- 22. Printer sleep cycle: vanish with no event for ~5 min, return with
--     no event -> absent then online, never offline at any point
local p1 = collect({}, {}, prev_online, now)
assert(api.state(p1, M, now) == 'absent')
local p2 = collect({}, {}, p1, now+270)
assert(api.state(p2, M, now+270) == 'absent')
local p3 = collect({{mac=M}}, {}, p2, now+300)
assert(api.state(p3, M, now+300) == 'online' and p3.absent_since[M] == nil)
-- 23. Roam captured as disconnect on one AP + online on the other,
--     station present throughout -> online (no false offline)
assert(api.state(collect({{mac=M}}, {line(M,'002',now-20), line(M,'006',now-15)}, prev_online), M, now) == 'online')
print('PASS: 23 TP-LINK presence scenarios')
