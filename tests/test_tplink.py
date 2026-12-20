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

    def test_disconnect_window_requires_new_valid_observation(self):
        self.lua.execute("""
            local m='aa:bb:cc:dd:ee:ff'
            local c={state='connected',updated_at=129,wireless={[m]=true},clients={[m]='offline'},offline_since={[m]=100}}
            assert(api.ready(c,m,129)=='pending')
            assert(api.ready(c,m,130)=='pending') -- observation predates deadline
            c.updated_at=130
            assert(api.ready(c,m,130)=='offline')
            assert(api.ready(c,m,161)=='unknown')
            c.state='request_failed';assert(api.ready(c,m,130)=='unknown')
            c.state='connected';c.clients[m]='online';assert(api.ready(c,m,130)=='online')
            c.clients[m]=nil;assert(api.ready(c,m,130)=='unknown')
            c.clients[m]='offline';c.offline_since={};assert(api.ready(c,m,130)=='pending')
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
                assert(api.ready(d,m,now)=='unknown')
            end
            local c={state='connected',updated_at=now,wireless={[m]=true},clients={[m]='offline'},logs_ok=false,offline_since={[m]=now-100}}
            assert(api.ready(c,m,now)=='unknown')
        """)


    def test_old_disconnect_cannot_override_newer_online_observation(self):
        self.lua.execute("""
            local m='76:b6:e9:9f:86:25'
            local now=os.time({year=2026,month=10,day=22,hour=18,min=45,sec=0})
            local previous={updated_at=now-10,clients={[m]='online'},wireless={[m]=true}}
            local lines={'<1>2026-10-22 18:40:00[WSTATION]STA(MAC 76-B6-E9-9F-86-25)断开连接。'}
            local d=api.collect_ssh({},lines,previous,now);d.updated_at=now
            assert(api.ready(d,m,now)=='unknown')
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
            assert(api.state(d, 'aa:bb:cc:dd:ee:ff', 1000) == 'unknown')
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
                if mode=='disconnect' then assert(state=='offline' and data.offline_24h==1)
                elseif mode=='present' then assert(state=='online')
                else assert(state=='unknown') end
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
            -- no log lines: missing MAC must not be confirmed offline
            local d2=api.collect_ssh(wsta,nil,prev,now); d2.updated_at=now
            assert(d2.logs_ok==false and api.state(d2,'11:22:33:44:55:66',now)=='unknown')
            -- wrapped wsta table and alternate keys
            local d3=api.collect_ssh({clients={{MAC='AA-BB-CC-DD-EE-FF',ipaddr='192.0.2.5'}}},lines,nil,now)
            assert(d3.online==1)
        ''')


if __name__ == '__main__':
    unittest.main()
