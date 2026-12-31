"""Run with Python + lupa (Lua 5.1); no network or router credentials needed."""
import pathlib
import unittest
from lupa.lua51 import LuaRuntime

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

    def test_disconnect_and_vanish_are_instant_offline(self):
        self.lua.execute("""
            local m='aa:bb:cc:dd:ee:ff'
            local c={state='connected',updated_at=129,wireless={[m]=true},clients={[m]='offline'},offline_since={[m]=100}}
            assert(api.ready(c,m,129)=='offline') -- explicit disconnect, no 30s window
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
            -- all six vanish at once: collection glitch, no instant offline
            local d2=api.collect_ssh({}, {}, prev, 1000); d2.updated_at=1000
            assert(api.state(d2,'aa:bb:cc:dd:ee:01',1000)=='absent_stale')
            -- absent_since carried while still absent, cleared on return
            local d3=api.collect_ssh(wsta,{},d,1007); d3.updated_at=1007
            assert(api.state(d3,'aa:bb:cc:dd:ee:01',1007)=='absent')
            local back={} for i=1,6 do back[#back+1]={mac=string.format('aa:bb:cc:dd:ee:%02x',i)} end
            local d4=api.collect_ssh(back,{},d3,1014); d4.updated_at=1014
            assert(api.state(d4,'aa:bb:cc:dd:ee:01',1014)=='online' and d4.absent_since['aa:bb:cc:dd:ee:01']==nil)
        """)


if __name__ == '__main__':
    unittest.main()
