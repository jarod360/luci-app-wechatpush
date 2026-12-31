#!/usr/bin/lua
-- SSH credentials remain outside the LuCI-readable cache. Web management interface is not used.
package.path = '/usr/share/wechatpush/?.lua;' .. package.path
local api = require 'tplink_api'
local json = require 'luci.jsonc'
local fs = require 'nixio.fs'
local nixio = require 'nixio'
local cache = '/tmp/wechatpush/tplink_status.json'
if arg[1] == 'state' or arg[1] == 'ready' then
    io.write((arg[1] == 'ready' and api.ready or api.state)(json.parse(fs.readfile(cache) or ''), arg[2], os.time()))
    return
end
local uci = require('luci.model.uci').cursor()
local function quote(s) return "'" .. s:gsub("'", "'\\''") .. "'" end
local function publish(data)
    data.updated_at = data.updated_at or os.time()
    local temp = cache .. '.' .. nixio.getpid()
    if fs.writefile(temp, json.stringify(data)) then fs.rename(temp, cache) end
end
if uci:get('wechatpush', 'config', 'tplink_enable') ~= '1' then
    fs.unlink(cache)
    return
end
local old = json.parse(fs.readfile(cache) or '')
local interval = type(old) == 'table' and old.state == 'authentication_failed' and 60 or 2
if type(old) == 'table' and type(old.updated_at) == 'number' and
    os.time() >= old.updated_at and os.time() - old.updated_at < interval and
    (old.state ~= 'connected' or old.offline_24h ~= nil and old.wireless ~= nil) then return end

local host = uci:get('wechatpush', 'config', 'tplink_host') or '192.168.0.1'
-- SSH is the only transport. Legacy tplink_username/tplink_password (web
-- management account) and tplink_ssh_enable are ignored if still present.
local username = uci:get('wechatpush', 'config', 'tplink_ssh_username') or 'root'
local password = uci:get('wechatpush', 'config', 'tplink_ssh_password') or ''
local valid = host:match('^%d+%.%d+%.%d+%.%d+$')
for part in host:gmatch('%d+') do if tonumber(part) > 255 then valid = false end end
local ssh_key = uci:get('wechatpush', 'config', 'tplink_ssh_key') or ''
if not valid or username == '' or (password == '' and ssh_key == '') then
    publish({state='configuration_error', wireless=type(old)=='table' and old.wireless or nil, clients={}, seen_at=type(old)=='table' and old.seen_at or {}, last_connected_at=type(old)=='table' and (old.last_connected_at or (old.state=='connected' and old.updated_at)) or nil})
    return
end

-- Multiple existing scan/push workers may run concurrently. Never overlap polls.
local lock = '/tmp/wechatpush-tplink-poll.lock'
if not fs.mkdir(lock, '700') then
    local stat = fs.stat(lock)
    if not stat or os.time() - stat.mtime <= 60 then return end
    fs.rmdir(lock) -- recover a lock left by an interrupted worker
    if not fs.mkdir(lock, '700') then return end
end

local private = '/tmp/wechatpush-tplink-' .. nixio.getpid()
if not fs.mkdir(private, '700') then
    publish({state='request_failed', wireless=type(old)=='table' and old.wireless or nil, clients={}, seen_at=type(old)=='table' and old.seen_at or {}, last_connected_at=type(old)=='table' and (old.last_connected_at or (old.state=='connected' and old.updated_at)) or nil})
    fs.rmdir(lock)
    return
end

-- SSH only: read CAPWAP/uac state files directly, no web session used.
-- TP dropbear is 2011.54 (group14-sha1/ssh-rsa/hmac-sha1 only), so this
-- needs OpenSSH client; ER2 dbclient 2026.x has no matching kex.
local port = tonumber(uci:get('wechatpush', 'config', 'tplink_ssh_port') or '33400') or 33400
local function fail(state, missing)
    publish({state=state, missing=missing, wireless=type(old)=='table' and old.wireless or nil,
        clients=type(old)=='table' and old.clients or {},
        offline_since=type(old)=='table' and old.offline_since or {},
        station_events=type(old)=='table' and old.station_events or {}, absent_since=type(old)=='table' and old.absent_since or {}, seen_at=type(old)=='table' and old.seen_at or {}, last_connected_at=type(old)=='table' and (old.last_connected_at or (old.state=='connected' and old.updated_at)) or nil,
        log_checked_at=type(old)=='table' and old.log_checked_at or nil})
    fs.rmdir(private); fs.rmdir(lock)
end
local ver = io.popen('ssh -V 2>&1'); local ver_text = ver and ver:read('*a') or ''; if ver then ver:close() end
if not ver_text:find('OpenSSH', 1, true) then fail('missing_dependency', 'openssh-client'); return end
assert(fs.writefile(private .. '/askpass', '#!/bin/sh\nprintf %s "$TPLINK_SSH_PASSWORD"\n'))
os.execute('chmod 700 ' .. quote(private .. '/askpass'))
local auth = (ssh_key ~= '' and fs.stat(ssh_key)) and ('-i ' .. quote(ssh_key) .. ' -o IdentitiesOnly=yes') or
    '-o PreferredAuthentications=password -o PubkeyAuthentication=no'
local remote = 'echo __WSTA_BEGIN__; cat /tmp/wsta_get; echo __WLOG_BEGIN__; ' ..
    'logger_read -m wstation 2>/dev/null | head -n 300; echo __WEND__; exit'
-- TP dropbear exits without a tty: allocate one and feed the command
-- after login. Markers delimit data from tty echo/banner noise.
local command = 'TPLINK_SSH_PASSWORD=' .. quote(password) ..
    ' SSH_ASKPASS=' .. quote(private .. '/askpass') .. ' SSH_ASKPASS_REQUIRE=force' ..
    ' timeout 18 ssh -tt -p ' .. port ..
    (uci:get('wechatpush', 'config', 'tplink_ssh_legacy') ~= '0' and
        ' -oKexAlgorithms=diffie-hellman-group14-sha1 -oHostKeyAlgorithms=ssh-rsa -oMACs=hmac-sha1 -oCiphers=aes128-cbc' or '') ..
    ' -oStrictHostKeyChecking=no -oUserKnownHostsFile=/dev/null' ..
    ' -oConnectTimeout=4 -oNumberOfPasswordPrompts=1 ' .. auth .. ' ' ..
    quote(username .. '@' .. host) ..
    ' > ' .. quote(private .. '/ssh_out') .. ' 2>/dev/null'
-- Delay input so the remote shell is ready; use a feeder subshell.
command = '(sleep 1; printf %s\\n ' .. quote(remote) .. '; sleep 4; echo exit) | ' .. command
local status = os.execute(command)
local out = fs.readfile(private .. '/ssh_out') or ''
-- logger_read is slow; one retry if no log lines made it back.
if not out:lower():find('wstation%[%d+%]') then
    status = os.execute(command)
    local retry = fs.readfile(private .. '/ssh_out') or ''
    if retry:lower():find('wstation%[%d+%]') then out = retry end
end
fs.unlink(private .. '/ssh_out'); fs.unlink(private .. '/askpass')
local wsta_text = out:match('__WSTA_BEGIN__%s*(%b{})%s*__WLOG_BEGIN__') or
    out:match('__WSTA_BEGIN__%s*(%b[])%s*__WLOG_BEGIN__')
if status ~= 0 and not wsta_text then fail('request_failed'); return end
local wsta = wsta_text and json.parse(wsta_text)
if type(wsta) ~= 'table' then fail('invalid_response'); return end
local lines = {}
for line in out:gmatch('[^\r\n]+') do
    if line:lower():find('wstation', 1, true) and line:match('%d%d%d%d%-%d%d%-%d%d') then lines[#lines+1] = line end
end
local ok, result = pcall(api.collect_ssh, wsta, #lines > 0 and lines or nil, old, os.time())
fs.rmdir(private)
if not ok then
    local state = tostring(result)
    if state ~= 'invalid_response' then state = 'request_failed' end
    publish({state=state, wireless=type(old)=='table' and old.wireless or nil,
        clients=type(old)=='table' and old.clients or {},
        offline_since=type(old)=='table' and old.offline_since or {},
        station_events=type(old)=='table' and old.station_events or {}, absent_since=type(old)=='table' and old.absent_since or {}, seen_at=type(old)=='table' and old.seen_at or {}, last_connected_at=type(old)=='table' and (old.last_connected_at or (old.state=='connected' and old.updated_at)) or nil,
        log_checked_at=type(old)=='table' and old.log_checked_at or nil})
else
    result.updated_at = os.time()
    publish(result)
end
fs.rmdir(lock)
