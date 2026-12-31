-- TP-LINK wireless state via SSH-collected CAPWAP/uac data. No web session, no router configuration actions.
local M = {}

function M.mac(value)
    if type(value) ~= 'string' then return nil end
    value = value:lower():gsub('-', ':')
    if value:match('^%x%x:%x%x:%x%x:%x%x:%x%x:%x%x$') then return value end
end

function M.state(cache, mac, now)
    local key = M.mac(mac) or ''
    if type(cache) ~= 'table' or type(cache.wireless) ~= 'table' or not cache.wireless[key] then return 'unmanaged' end
    if cache.state ~= 'connected' or
        type(cache.updated_at) ~= 'number' or now < cache.updated_at or
        now - cache.updated_at > 30 or type(cache.clients) ~= 'table' then
        -- Collection failure / stale cache: hold online briefly to ride
        -- out transients, but never forever -- after 5 minutes without a
        -- successful collection, fall back to native probing so a dead
        -- TP/SSH path cannot pin every wireless device online.
        local last = tonumber(cache.last_connected_at) or
            (cache.state == 'connected' and tonumber(cache.updated_at)) or nil
        if last and now - last > 300 then return 'absent_stale' end
        return 'unknown'
    end
    local value = cache.clients[key]
    -- logs_ok == false does not suspend an offline judgement: the event
    -- was captured earlier, vanishing is visible in wsta alone, and the
    -- caller vetoes offline when the device is still reachable.
    -- Fresh connected snapshot, station not associated, no disconnect
    -- event captured (quiet departure / log window missed it, or a
    -- sleeping device silently dropping out of the table -- printer
    -- 2026-12-28: vanished ~5 min per sleep cycle, no TP disconnect
    -- event, 32 false offline pushes). 'absent': it was online in the
    -- previous snapshot and vanished (absent_since stamped at that
    -- transition) -> caller must NEVER offline it on vanishing alone,
    -- however long it stays absent (Jarod 2026-12-28: only a TP log
    -- disconnect event reports a wireless device offline; no ping,
    -- no neighbour check, no timeout). If a disconnect event later
    -- appears in the log, clients[key] becomes 'offline' above.
    -- 'absent_stale': absent with no observed transition (never seen
    -- online this session / mass-vanish glitch) -> caller falls back
    -- to native probing.
    if value == nil then
        local since = type(cache.absent_since) == 'table' and tonumber(cache.absent_since[key]) or nil
        if since and since <= now then return 'absent' end
        return 'absent_stale'
    end
    return (value == 'online' or value == 'offline') and value or 'unknown'
end

-- Instant judgement: latest explicit disconnect event is offline now,
-- even if the association table still carries a stale row; a completed
-- roam/reconnect logs a later online event and wins. No 30-second window.
function M.ready(cache, mac, now)
    return M.state(cache, mac, now)
end

function M.recent_count(result, previous, now, logs)
    previous = type(previous) == 'table' and previous or {}
    local since, count = {}, 0
    for mac, state in pairs(result.clients) do
        if state == 'offline' then
            local stamp = type(previous.offline_since) == 'table' and tonumber(previous.offline_since[mac]) or nil
            if type(previous.clients) == 'table' and previous.clients[mac] == 'online' then stamp = now end
            if logs and logs[mac] then stamp = math.max(stamp or 0, logs[mac]) end
            if stamp and stamp <= now and stamp >= now - 86400 then since[mac] = stamp; count = count + 1 end
        end
    end
    result.offline_since, result.offline_24h = since, count
end

-- Parse raw [WSTATION] log lines (SSH transport: logger_read output).
function M.parse_log_lines(lines, now, previous)
    local events = {}
    previous = type(previous) == 'table' and previous or {}
    for mac, event in pairs(previous.station_events or {}) do
        if type(event) == 'table' and type(event.time)=='number' and event.time <= now and event.time >= now - 86400 then events[mac] = event end
    end
    for _, line in ipairs(lines or {}) do
        if type(line) == 'string' and line:lower():find('wstation',1,true) then
            local y,m,d,h,min,sec = line:match('(%d%d%d%d)%-(%d%d)%-(%d%d) (%d%d):(%d%d):(%d%d)')
            local mac = M.mac(line:match('STA%(MAC%s+([%x:%-]+)%)'))
            local state = (line:find('断开连接',1,true) or line:find('09115002',1,true) or line:lower():find('disconnect',1,true)) and 'offline' or
                ((line:find('成功连接到AP',1,true) or line:find('成功漫游到AP',1,true) or
                  line:find('09115001',1,true) or line:find('09115006',1,true)) and 'online' or nil)
            if y and mac and state then
                local stamp = os.time({year=tonumber(y),month=tonumber(m),day=tonumber(d),hour=tonumber(h),min=tonumber(min),sec=tonumber(sec)})
                if stamp and stamp <= now and stamp >= now - 86400 then
                    local old = events[mac]
                    if not old or stamp > old.time or stamp == old.time and state == 'online' then
                        events[mac] = {state=state,time=stamp}
                    end
                end
            end
        end
    end
    local times = {}
    for mac, event in pairs(events) do if event.state == 'offline' then times[mac] = event.time end end
    return times, events
end

local function first(row, keys)
    for _, k in ipairs(keys) do if type(row[k]) == 'string' and row[k] ~= '' then return row[k] end end
    return ''
end

-- wsta is the parsed /tmp/wsta_get JSON (array, or table
-- wrapping one). Every listed station is online; offline is confirmed only
-- by an explicit disconnect event.
function M.collect_ssh(wsta, log_lines, previous, now)
    if type(wsta) ~= 'table' then error('invalid_response', 0) end
    local rows = wsta
    if type(wsta.clients) == 'table' then rows = wsta.clients
    elseif type(wsta.wsta) == 'table' then rows = wsta.wsta
    elseif type(wsta.list) == 'table' then rows = wsta.list end
    local logs, station_events
    if log_lines then logs, station_events = M.parse_log_lines(log_lines, now, previous) end
    local clients, wireless, details = {}, {}, {}
    for mac, value in pairs(type(previous)=='table' and previous.wireless or {}) do if value then wireless[mac] = true end end
    local function add(row)
        if type(row) ~= 'table' then return end
        local mac = M.mac(row.mac or row.MAC or row.sta_mac or row.macaddr)
        if not mac then return end
        wireless[mac] = true
        clients[mac] = 'online'
        details[mac] = {mac=mac,
            name=first(row,{'hostname','name','dev_name','origin_hostname'}),
            ip=first(row,{'ip','ipaddr','ip_addr'}),
            ap=first(row,{'ap_name','ap','apname'}),
            ssid=first(row,{'ssid'}),
            interface=first(row,{'interface','band','freq'}),
            connected_at=first(row,{'connect_date','connected_at','connect_time','online_time'})}
    end
    for _, row in ipairs(rows) do add(row) end
    if #rows == 0 then for _, row in pairs(rows) do add(row) end end
    if station_events then
        for mac, event in pairs(station_events) do
            wireless[mac] = true
            -- Latest event offline wins even if wsta still lists the station:
            -- the CAPWAP table can keep a stale row long after disconnect
            -- (iQOO-15 2026-12-26: event 13:50, row still present, ping/ARP
            -- dead). It also wins when the station is absent, however old
            -- the event is relative to the last snapshot: absent+event is
            -- a departure, and the caller's reachability veto covers the
            -- moved-to-wired case. A completed roam/reconnect logs a later
            -- online event, which becomes the latest event and wins instead.
            if event.state == 'offline' and clients[mac] ~= 'unknown' then
                clients[mac] = 'offline'; details[mac] = nil
            end
            if clients[mac] == 'offline' and event.state == 'online' then clients[mac] = 'unknown' end
        end
    end
    -- Stamp absent_since only on an observed online -> vanished transition.
    -- Mass simultaneous vanishing (>=4 and >=half of previously online)
    -- looks like a collection/AP glitch, not departures: stamp nothing,
    -- those devices stay absent_stale (native probing) for this round.
    local absent_since, transitions, prev_online = {}, 0, 0
    if type(previous) == 'table' and type(previous.clients) == 'table' then
        for mac, value in pairs(previous.clients) do
            if value == 'online' then
                prev_online = prev_online + 1
                if clients[mac] == nil then transitions = transitions + 1 end
            end
        end
    end
    local mass_absent = transitions >= 4 and transitions * 2 >= prev_online
    for mac in pairs(wireless) do
        if clients[mac] == nil then
            if type(previous) == 'table' and type(previous.clients) == 'table' and
                previous.clients[mac] == 'online' and not mass_absent then
                absent_since[mac] = now
            elseif type(previous) == 'table' and type(previous.absent_since) == 'table' and
                tonumber(previous.absent_since[mac]) then
                absent_since[mac] = tonumber(previous.absent_since[mac])
            end
        end
    end
    -- Track last-seen per wireless MAC and prune entries unseen for over
    -- 7 days (randomised MACs would otherwise accumulate forever and an
    -- old MAC would stay 'wireless' for good). Legacy caches without
    -- seen_at get a fresh grace stamp on first collection.
    local seen_at = {}
    if type(previous) == 'table' and type(previous.seen_at) == 'table' then
        for mac, stamp in pairs(previous.seen_at) do
            if tonumber(stamp) then seen_at[mac] = tonumber(stamp) end
        end
    end
    for mac in pairs(clients) do seen_at[mac] = now end
    if station_events then for mac in pairs(station_events) do seen_at[mac] = now end end
    for mac in pairs(wireless) do
        if not seen_at[mac] then seen_at[mac] = now end
        if clients[mac] == nil and now - seen_at[mac] > 7 * 86400 then
            wireless[mac] = nil; seen_at[mac] = nil; absent_since[mac] = nil
            if station_events then station_events[mac] = nil end
        end
    end
    local online, offline, online_clients = 0, 0, {}
    for mac, state in pairs(clients) do
        if state == 'online' then online = online + 1; if details[mac] then online_clients[#online_clients+1] = details[mac] end
        elseif state == 'offline' then offline = offline + 1 end
    end
    table.sort(online_clients,function(a,b) return a.mac < b.mac end)
    local output = {logs_ok=station_events ~= nil, online_clients=online_clients, state='connected',
        clients=clients, wireless=wireless, online=online, offline=offline, absent_since=absent_since,
        seen_at=seen_at, last_connected_at=now}
    if now then
        M.recent_count(output, previous, now, logs)
        output.log_checked_at = station_events and now or (previous and previous.log_checked_at)
        output.station_events = station_events or (previous and previous.station_events)
    end
    return output
end

return M
