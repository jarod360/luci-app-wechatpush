"""Run with Python + lupa (Lua 5.1); no network or router credentials needed."""
import pathlib
import unittest
from lupa.lua51 import LuaRuntime, LuaError

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TPLinkTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.api = self.lua.execute((ROOT / 'root/usr/share/wechatpush/tplink_api.lua').read_text(encoding='utf-8'))
        self.lua.globals().api = self.api

    def test_offline_requires_fresh_explicit_matching_mac(self):
        self.lua.execute('''
            local cache = {state='connected', updated_at=100, wireless={['aa:bb:cc:dd:ee:ff']=true}, clients={['aa:bb:cc:dd:ee:ff']='offline'}}
            assert(api.state(cache, 'AA-BB-CC-DD-EE-FF', 130) == 'offline')
            assert(api.state(cache, 'aa:bb:cc:dd:ee:ff', 131) == 'unknown')
            assert(api.state(cache, 'aa:bb:cc:dd:ee:ff', 99) == 'unknown')
            assert(api.state(cache, '11:22:33:44:55:66', 110) == 'unmanaged')
            assert(api.state(cache, nil, 110) == 'unmanaged')
            for _, state in ipairs({'request_failed','authentication_failed','invalid_response'}) do
                cache.state = state
                assert(api.state(cache, 'aa:bb:cc:dd:ee:ff', 110) == 'unknown')
            end
            assert(api.state(nil, 'aa:bb:cc:dd:ee:ff', 110) == 'unmanaged')
        ''')


    def test_wireless_scope_survives_stale_or_failed_cache(self):
        self.lua.execute("""
            local c={state='request_failed',updated_at=1,wireless={['aa:bb:cc:dd:ee:ff']=true},clients={}}
            assert(api.state(c,'aa:bb:cc:dd:ee:ff',100)=='unknown')
            assert(api.state(c,'11:22:33:44:55:66',100)=='unmanaged')
            local wsta={{mac='11:22:33:44:55:66',hostname='phone',ip='192.0.2.2',ap_name='AP-A',ssid='WiFi'}}
            local d=api.collect_ssh(wsta,{},c,100)
            assert(d.online==1 and d.offline==0)
            assert(#d.online_clients==1 and d.online_clients[1].mac=='11:22:33:44:55:66')
            assert(d.online_clients[1].ap=='AP-A' and d.online_clients[1].name=='phone')
        """)

    def test_disconnect_and_vanish_respect_grace_window(self):
        self.lua.execute("""
            local m='aa:bb:cc:dd:ee:ff'
            local c={state='connected',updated_at=129,wireless={[m]=true},clients={[m]='offline'},offline_since={[m]=100}}
            assert(api.ready(c,m,129,0)=='offline') -- grace 0 = instant judgement
            assert(api.ready(c,m,129)=='pending') -- default 45s grace window
            assert(api.ready(c,m,129,30)=='pending') -- 29s elapsed
            assert(api.ready(c,m,144,45)=='pending') -- 44s elapsed
            assert(api.ready(c,m,145,45)=='offline') -- 45s elapsed
            assert(api.ready(c,m,160)=='unknown') -- stale cache still conservative
            c.state='request_failed';assert(api.ready(c,m,130)=='unknown')
            c.state='connected';c.updated_at=130;c.clients[m]='online';assert(api.ready(c,m,130)=='online')
            -- vanished since previous snapshot, no event: absent (caller never offlines)
            c.clients[m]=nil;c.absent_since={[m]=128};assert(api.ready(c,m,130)=='absent')
            -- long absent, no observed transition (wired printer): native probing
            c.absent_since={};assert(api.ready(c,m,130)=='absent_stale')
            c.absent_since={[m]=130-300};assert(api.ready(c,m,130)=='absent') -- no-event vanish never offlines
            c.absent_since={[m]=130-90100};assert(api.ready(c,m,130)=='absent') -- no timeout, however long absent
            c.clients[m]='offline';c.offline_since={};assert(api.ready(c,m,130)=='offline')
        """)

    def test_ready_grace_prefers_event_time_and_handles_edges(self):
        self.lua.execute("""
            local m='aa:bb:cc:dd:ee:ff'
            local c={state='connected',updated_at=1000,wireless={[m]=true},clients={[m]='offline'},
                station_events={[m]={state='offline',time=990}},offline_since={[m]=900}}
            assert(api.ready(c,m,1000,45)=='pending') -- event 10s ago
            assert(api.ready(c,m,1000,'10')=='offline') -- string grace 10s elapsed boundary
            c.updated_at=1034;assert(api.ready(c,m,1034,45)=='pending') -- 44s
            c.updated_at=1035;assert(api.ready(c,m,1035,45)=='offline') -- 45s
            c.updated_at=1000
            -- online event does not supply offline_at: offline_since is used
            c.station_events[m]={state='online',time=995};c.offline_since={[m]=980}
            assert(api.ready(c,m,1000,45)=='pending')
            -- future offline timestamp (clock skew): not pending, offline now
            c.station_events[m]={state='offline',time=1050};c.offline_since={}
            assert(api.ready(c,m,1000,45)=='offline')
            -- no timestamp at all: offline even with grace
            c.station_events={};c.offline_since={}
            assert(api.ready(c,m,1000,45)=='offline')
            -- non-managed wireless state never becomes pending
            assert(api.ready(c,'11:22:33:44:55:66',1000,45)=='unmanaged')
        """)

    def test_parse_connected_ts_formats(self):
        self.lua.execute("""
            local base=os.time({year=2026,month=12,day=28,hour=13,min=40,sec=5})
            assert(api.parse_connected_ts({connect_date='2026-12-28 13:40:05'})==base)
            assert(api.parse_connected_ts({connect_date='2026-12-28',connect_time='13:40:05'})==base)
            assert(api.parse_connected_ts({connect_date='2026/12/28',connect_time='13:40:05'})==base)
            assert(api.parse_connected_ts({connect_date='2026-12-28T13:40:05'})==base)
            assert(api.parse_connected_ts({connect_date='2026-12-28',connect_time='13:40'})==base-5)
            assert(api.parse_connected_ts({connect_date='2026-12-28'})==os.time({year=2026,month=12,day=28,hour=0,min=0,sec=0}))
            assert(api.parse_connected_ts({connect_date=''})==nil)
            assert(api.parse_connected_ts({})==nil)
            assert(api.parse_connected_ts(nil)==nil)
            assert(api.parse_connected_ts({connect_date='garbage'})==nil)
            assert(api.parse_connected_ts({connect_date='2026-13-40 99:99:99'})==nil)
        """)

    def test_present_station_and_connected_ts_bounds_stale_disconnect(self):
        self.lua.execute("""
            local now=os.time({year=2026,month=12,day=28,hour=14,min=0,sec=0})
            local m='aa:bb:cc:dd:ee:01'
            local prev={updated_at=now-5,wireless={[m]=true},clients={[m]='online'},seen_at={[m]=now-5}}
            local disc=string.format('<6>%s wstation[123]: 09115002 STA(MAC AA-BB-CC-DD-EE-01) x',os.date('%Y-%m-%d %H:%M:%S',now-30))
            local function row(t)
                return {{mac='AA-BB-CC-DD-EE-01',connect_date=os.date('%Y-%m-%d',t),connect_time=os.date('%H:%M:%S',t)}}
            end
            -- connect timestamp newer than disconnect: reconnected, online
            local d=api.collect_ssh(row(now-10),{disc},prev,now);d.updated_at=now
            assert(d.clients[m]=='online' and api.state(d,m,now)=='online')
            assert(d.online_clients[1] and d.online_clients[1].mac==m)
            -- older connect timestamp: disconnect still wins within 600s
            local d2=api.collect_ssh(row(now-40),{disc},prev,now);d2.updated_at=now
            assert(d2.clients[m]=='offline' and api.state(d2,m,now)=='offline')
            -- disconnect older than 600s cannot override a present row
            local old=string.format('<6>%s wstation[123]: 09115002 STA(MAC AA-BB-CC-DD-EE-01) x',os.date('%Y-%m-%d %H:%M:%S',now-601))
            local d3=api.collect_ssh({{mac='AA-BB-CC-DD-EE-01'}},{old},prev,now);d3.updated_at=now
            assert(d3.clients[m]=='online' and api.state(d3,m,now)=='online')
            -- absent from wsta + old disconnect still offline
            local d4=api.collect_ssh({},{old},prev,now);d4.updated_at=now
            assert(api.state(d4,m,now)=='offline')
        """)

    def test_seen_at_only_renewed_by_online_observation(self):
        self.lua.execute("""
            local now=os.time({year=2026,month=12,day=28,hour=14,min=0,sec=0})
            local m='aa:bb:cc:dd:ee:01'
            local prev={updated_at=now-5,wireless={[m]=true},clients={},seen_at={[m]=now-3600}}
            local function line(code)
                return string.format('<6>%s wstation[123]: 09115%s STA(MAC AA-BB-CC-DD-EE-01) x',os.date('%Y-%m-%d %H:%M:%S',now-30),code)
            end
            local d=api.collect_ssh({}, {line('002')}, prev, now)
            assert(d.seen_at[m]==now-3600) -- stale offline event did not renew
            local d2=api.collect_ssh({}, {line('001')}, prev, now)
            assert(d2.seen_at[m]==now-30) -- online event renews to event.time
            -- present wsta row overridden to offline by the event: final
            -- clients state is offline, so seen_at does not renew either
            local d3=api.collect_ssh({{mac=m}}, {line('002')}, prev, now)
            assert(d3.seen_at[m]==now-3600)
            local d4=api.collect_ssh({{mac=m}}, {}, prev, now)
            assert(d4.seen_at[m]==now) -- present wsta row stays online
        """)

    def test_log_parsing_accepts_small_future_clock_skew(self):
        self.lua.execute("""
            local now=os.time({year=2026,month=12,day=28,hour=14,min=0,sec=0})
            local m='aa:bb:cc:dd:ee:01'
            local function line(dt,code)
                return string.format('<6>%s wstation[123]: 09115%s STA(MAC AA-BB-CC-DD-EE-01) x',os.date('%Y-%m-%d %H:%M:%S',now+dt),code)
            end
            local _, ev=api.parse_log_lines({line(20,'001')},now,nil)
            assert(ev[m] and ev[m].state=='online' and ev[m].time==now+20)
            local _, carried=api.parse_log_lines({},now+5,{station_events=ev})
            assert(carried[m] and carried[m].time==now+20)
            local _, big=api.parse_log_lines({line(31,'001')},now,nil)
            assert(big[m]==nil)
            local _, old=api.parse_log_lines({line(-86401,'001')},now,nil)
            assert(old[m]==nil)
        """)

    def run_helper(self, command, grace_value, offline_age=10):
        source = (ROOT / 'root/usr/share/wechatpush/tplink.lua').read_text(encoding='utf-8')
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.globals().SOURCE = '\n'.join(source.splitlines()[1:])
        lua.globals().COMMAND = command
        if grace_value is None:
            lua.globals().GRACE = None
        else:
            lua.globals().GRACE = grace_value
        lua.globals().OFFLINE_AGE = offline_age
        return lua.execute(f'''
            package.path = {str(ROOT / 'root/usr/share/wechatpush')!r} .. '/?.lua;' .. package.path
            local out = ''
            io.write = function(...)
                for i = 1, select('#', ...) do out = out .. tostring(select(i, ...)) end
            end
            local NOW = os.time()
            local MAC = 'aa:bb:cc:dd:ee:ff'
            local OFF = NOW - OFFLINE_AGE
            local data = {{state='connected', updated_at=NOW, wireless={{[MAC]=true}},
                clients={{[MAC]='offline'}}, offline_since={{[MAC]=OFF}},
                station_events={{[MAC]={{state='offline', time=OFF}}}}}}
            package.preload['luci.jsonc'] = function() return {{ parse=function() return data end }} end
            package.preload['nixio.fs'] = function() return {{ readfile=function() return '' end }} end
            package.preload['nixio'] = function() return {{ getpid=function() return 1 end }} end
            package.preload['luci.model.uci'] = function()
                return {{ cursor=function() return {{ get=function(self, s, o, k)
                    if k == 'tplink_offline_grace' then return GRACE end
                end }} end }}
            end
            arg = {{[0]='tplink.lua', [1]=COMMAND, [2]=MAC}}
            assert(loadstring(SOURCE))()
            return out
        ''')

    def test_helper_ready_reads_and_clamps_grace(self):
        # default (option absent) = 45s
        self.assertEqual(self.run_helper('ready', None, 10), 'pending')
        self.assertEqual(self.run_helper('ready', None, 46), 'offline')
        # configured values
        self.assertEqual(self.run_helper('ready', '30', 10), 'pending')
        self.assertEqual(self.run_helper('ready', '5', 10), 'offline')
        self.assertEqual(self.run_helper('ready', '0', 1), 'offline')
        self.assertEqual(self.run_helper('ready', '-5', 1), 'offline')
        self.assertEqual(self.run_helper('ready', 'abc', 10), 'pending')
        # upper clamp keeps the window under one minute
        self.assertEqual(self.run_helper('ready', '60', 50), 'pending')
        self.assertEqual(self.run_helper('ready', '999', 75), 'offline')
        # 'state' stays grace-free
        self.assertEqual(self.run_helper('state', '45', 10), 'offline')

    def test_helper_refreshes_live_wsta_and_reads_grace(self):
        source = (ROOT / 'root/usr/share/wechatpush/tplink.lua').read_text(encoding='utf-8')
        self.assertIn('j.jcsUI2uac("wstation"', source)
        self.assertLess(source.index('jcsUI2uac'), source.index('__WSTA_BEGIN__'))
        self.assertIn('tplink_offline_grace', source)
        self.assertIn('ping -c 2', (ROOT / 'root/usr/share/wechatpush/wechatpush').read_text(encoding='utf-8'))
        config = (ROOT / 'root/etc/config/wechatpush').read_text(encoding='utf-8')
        self.assertIn("option tplink_offline_grace '45'", config)


    def test_log_failure_and_same_second_recovery_are_conservative(self):
        self.lua.execute("""
            local m='76:b6:e9:9f:86:25'
            local now=os.time({year=2026,month=10,day=22,hour=18,min=45,sec=0})
            for _, reverse in ipairs({false,true}) do
                local lines={'<1>2026-10-22 18:40:00[WSTATION]STA(MAC 76-B6-E9-9F-86-25)断开连接。',
                    '<1>2026-10-22 18:40:00[WSTATION]STA(MAC 76-B6-E9-9F-86-25)成功漫游到AP test'}
                if reverse then lines[1],lines[2]=lines[2],lines[1] end
                local d=api.collect_ssh({},lines,nil,now);d.updated_at=now
                assert(d.station_events[m].state=='online')
                assert(api.ready(d,m,now)=='absent_stale') -- no previous snapshot, no transition
            end
            local c={state='connected',updated_at=now,wireless={[m]=true},clients={[m]='offline'},logs_ok=false,offline_since={[m]=now-100}}
            assert(api.ready(c,m,now)=='offline') -- log failure does not suspend offline; shell veto covers wired
        """)


    def test_old_disconnect_cannot_override_newer_online_observation(self):
        self.lua.execute("""
            local m='76:b6:e9:9f:86:25'
            local now=os.time({year=2026,month=10,day=22,hour=18,min=45,sec=0})
            local previous={updated_at=now-10,clients={[m]='online'},wireless={[m]=true}}
            local lines={'<1>2026-10-22 18:40:00[WSTATION]STA(MAC 76-B6-E9-9F-86-25)断开连接。'}
            local d=api.collect_ssh({},lines,previous,now);d.updated_at=now
            assert(api.ready(d,m,now)=='offline') -- vanished + disconnect event, however old vs snapshot
        """)


    def test_ssh_wsta_rows_and_no_web_transport(self):
        self.lua.execute("""
            local wsta={{mac='AA-BB-CC-DD-EE-FF',ip='192.0.2.1'},{mac='invalid'},{hostname='no-mac'}}
            local data = api.collect_ssh(wsta, {}, nil, 1000)
            assert(data.online == 1 and data.offline == 0)
            assert(data.clients['aa:bb:cc:dd:ee:ff'] == 'online')
            assert(api.collect == nil and api.encode == nil and api.disconnects == nil)
        """)


    def test_malformed_wsta_fails_without_false_offline(self):
        self.lua.execute("""
            assert(not pcall(api.collect_ssh, nil, {}, nil, 1000))
            assert(not pcall(api.collect_ssh, 'bad', {}, nil, 1000))
            local d = api.collect_ssh({}, nil, {wireless={['aa:bb:cc:dd:ee:ff']=true}}, 1000)
            d.updated_at = 1000
            assert(api.state(d, 'aa:bb:cc:dd:ee:ff', 1000) == 'absent_stale')
        """)

    def test_helper_lua51_syntax(self):
        source = (ROOT / 'root/usr/share/wechatpush/tplink.lua').read_text(encoding='utf-8')
        self.lua.eval('function(s) return assert(loadstring(s)) end')('\n'.join(source.splitlines()[1:]))

    def test_recent_offline_counts_current_state_and_24h_boundary(self):
        self.lua.execute('''
            local now = 200000
            local data = {clients={a='offline',b='offline',c='offline',d='offline',e='online',f='offline'}}
            local old = {clients={a='online'},offline_since={b=now-86400,c=now-86401,d=now+10}}
            api.recent_count(data,old,now,{e=now-10,f=now-60})
            assert(data.offline_24h == 3)
            assert(data.offline_since.a == now)
            assert(data.offline_since.b == now-86400)
            assert(data.offline_since.f == now-60)
            assert(not data.offline_since.c and not data.offline_since.d and not data.offline_since.e)
            -- Stable offline devices do not become newly offline on every poll.
            local next = {clients=data.clients}
            api.recent_count(next,data,now+1,nil)
            assert(next.offline_24h == 2 and next.offline_since.a == now)
        ''')


    def test_missing_client_requires_latest_explicit_disconnect(self):
        self.lua.execute("""
            local now = os.time({year=2026,month=10,day=22,hour=18,min=45,sec=0})
            for _, mode in ipairs({'disconnect','reconnect','present','logs_fail'}) do
                local wsta = mode=='present' and {{mac='76-B6-E9-9F-86-25'}} or {}
                local lines = nil
                if mode ~= 'logs_fail' then
                    lines = {'<1>2026-10-22 18:39:00[WSTATION]STA(MAC 76-B6-E9-9F-86-25)断开连接。'}
                    if mode=='reconnect' then table.insert(lines,1,'<1>2026-10-22 18:40:00[WSTATION]STA(MAC 76-B6-E9-9F-86-25)成功连接到AP test') end
                end
                local data = api.collect_ssh(wsta, lines, {wireless={['76:b6:e9:9f:86:25']=true}}, now)
                data.updated_at=now
                local state=api.state(data,'76:b6:e9:9f:86:25',now)
                if mode=='disconnect' or mode=='present' then
                    -- 'present': wsta still lists the station (stale CAPWAP
                    -- row) but latest event is disconnect -> offline wins
                    assert(state=='offline' and data.offline_24h==1)
                else assert(state=='absent_stale') end -- no transition observed
            end
        """)

    def test_ssh_collect_wsta_and_log_lines(self):
        self.lua.execute('''
            local now=os.time({year=2026,month=12,day=20,hour=13,min=40,sec=0})
            local wsta={{mac='AA:BB:CC:DD:EE:FF',ip='192.0.2.5',ap_name='客厅AP',ssid='WiFi',hostname='phone'}}
            local lines={'<1>2026-12-20 13:39:00[WSTATION]STA(MAC 11-22-33-44-55-66)断开连接。',
                         '<1>2026-12-20 13:39:30[WSTATION]STA(MAC AA-BB-CC-DD-EE-FF)成功漫游到AP 客厅AP'}
            local prev={wireless={['11:22:33:44:55:66']=true},clients={['11:22:33:44:55:66']='online'},updated_at=now-120}
            local d=api.collect_ssh(wsta,lines,prev,now); d.updated_at=now
            assert(d.state=='connected' and d.online==1 and d.offline==1)
            assert(api.state(d,'aa:bb:cc:dd:ee:ff',now)=='online')
            assert(api.state(d,'11:22:33:44:55:66',now)=='offline')
            assert(d.online_clients[1].ap=='客厅AP' and d.online_clients[1].name=='phone')
            assert(d.logs_ok==true)
            -- no log lines: association table alone still shows the vanish
            local d2=api.collect_ssh(wsta,nil,prev,now); d2.updated_at=now
            assert(d2.logs_ok==false and api.state(d2,'11:22:33:44:55:66',now)=='absent')
            -- wrapped wsta table and alternate keys
            local d3=api.collect_ssh({clients={{MAC='AA-BB-CC-DD-EE-FF',ipaddr='192.0.2.5'}}},lines,nil,now)
            assert(d3.online==1)
        ''')


    def test_vanish_transition_and_mass_absent_guard(self):
        self.lua.execute("""
            local prev={updated_at=900,wireless={},clients={}}
            for i=1,6 do local m=string.format('aa:bb:cc:dd:ee:%02x',i); prev.wireless[m]=true; prev.clients[m]='online' end
            -- one of six vanishes: absent (never offlined without disconnect event)
            local wsta={}
            for i=2,6 do wsta[#wsta+1]={mac=string.format('aa:bb:cc:dd:ee:%02x',i)} end
            local d=api.collect_ssh(wsta,{},prev,1000); d.updated_at=1000
            assert(api.state(d,'aa:bb:cc:dd:ee:01',1000)=='absent')
            assert(api.state(d,'aa:bb:cc:dd:ee:02',1000)=='online')
            -- all six vanish at once: collection glitch -> held 'unknown'
            -- (tplink_hold_offline), not absent_stale native probing
            local d2=api.collect_ssh({}, {}, prev, 1000); d2.updated_at=1000
            assert(d2.clients['aa:bb:cc:dd:ee:01']=='unknown')
            assert(api.state(d2,'aa:bb:cc:dd:ee:01',1000)=='unknown')
            assert(d2.absent_since['aa:bb:cc:dd:ee:01']==nil)
            -- absent_since carried while still absent, cleared on return
            local d3=api.collect_ssh(wsta,{},d,1007); d3.updated_at=1007
            assert(api.state(d3,'aa:bb:cc:dd:ee:01',1007)=='absent')
            local back={} for i=1,6 do back[#back+1]={mac=string.format('aa:bb:cc:dd:ee:%02x',i)} end
            local d4=api.collect_ssh(back,{},d3,1014); d4.updated_at=1014
            assert(api.state(d4,'aa:bb:cc:dd:ee:01',1014)=='online' and d4.absent_since['aa:bb:cc:dd:ee:01']==nil)
        """)


if __name__ == '__main__':
    unittest.main()
