# -*- coding: utf-8 -*-
"""重启游戏前等云同步的测试。不碰真的游戏和 Steam。运行：python -m pytest test_restart.py"""
import json
import os

import pytest

import steam_cloud
import tbh_butler

APP = '3678970'


def lines(*msgs, app=APP):
    return ''.join('[2026-12-15 11:20:02] [AppID %s] %s\n' % (app, m) for m in msgs)


EXIT = 'Starting sync (up,AC Exit,)'


@pytest.mark.parametrize('text,want', [
    ('', 'none'),
    (lines('Starting sync (AC Launch,down,)', 'Successfully synced to ChangeNumber 0'), 'none'),
    (lines(EXIT, 'AutoCloud complete', 'Need to upload file a.es3', 'Upload OK for file a.es3'), 'syncing'),
    (lines(EXIT, 'Upload complete, result OK'), 'ok'),
    (lines(EXIT, 'Upload complete in build list'), 'ok'),
    (lines(EXIT, 'Upload complete, result OK', 'Job Canceled'), 'ok'),
    (lines(EXIT, 'Upload batch initiated, ID: 1', 'Job Canceled'), 'failed'),
    (lines(EXIT, 'Upload complete, result Timeout'), 'failed'),
    (lines(EXIT, "BYieldingBuildFileListToSync Failed for 'up,AC Exit,'"), 'failed'),
    (lines('Starting sync (AC Exit,Sync Disabled,)', "Failed sync for 'AC Exit,Sync Disabled,' [login=false]"), 'failed'),
    # 失败以后 Steam 重连补传成功
    (lines(EXIT, "BYieldingBuildFileListToSync Failed for 'up,AC Exit,'", 'Starting sync (eval,)', 'Eval complete',
           'Starting sync (up,)', 'Upload complete, result OK'), 'ok'),
    # 失败以后的下载、比对不能当成传完
    (lines(EXIT, "BYieldingBuildFileListToSync Failed for 'up,AC Exit,'", 'Starting sync (eval,)',
           "Currently already synced to global change number '89', should be nothing to download"), 'failed'),
    # 失败以后 Steam 重连比对，发现文件都和云端一致，不会再传（2026-12-15 11:37 的真实情况）
    (lines(EXIT, "BYieldingBuildFileListToSync Failed for 'up,AC Exit,'", 'Starting sync (eval,)',
           "Currently already synced to global change number '89', should be nothing to download",
           'File is in sync a.es3', 'File is in sync b.es3', 'Eval complete'), 'ok'),
    # 比对发现还有没传的、云端有更新的，或者比对没做完，都不能当成传完
    (lines(EXIT, 'Upload complete, result Failure', 'Starting sync (eval,)', 'File is in sync a.es3',
           'Need to upload file b.es3', 'Eval complete'), 'failed'),
    (lines(EXIT, 'Upload complete, result Failure', 'Starting sync (eval,)', 'File is in sync a.es3',
           'Need to download file b.es3', 'Eval complete'), 'failed'),
    (lines(EXIT, 'Upload complete, result Failure', 'Starting sync (eval,)', 'File is in sync a.es3'), 'failed'),
    (lines(EXIT, 'Upload complete, result Failure', 'Starting sync (eval,)', 'Eval complete'), 'failed'),
    # 还没开始上传时的比对不算
    (lines('Starting sync (eval,)', 'File is in sync a.es3', 'Eval complete'), 'none'),
    # 别的游戏的同步不算
    (lines(EXIT, 'Upload complete, result OK', app='730'), 'none'),
])
def test_sync_state(text, want):
    assert steam_cloud.sync_state(text, APP) == want


def test_watch_ignores_older_records_and_survives_rotation(tmp_path):
    log = tmp_path / 'cloud_log.txt'
    log.write_text(lines(EXIT, 'Upload complete, result OK'), encoding='utf-8')
    w = steam_cloud.CloudWatch(APP, str(log))
    assert w.state() == 'none'
    with open(str(log), 'a', encoding='utf-8') as f:
        f.write(lines(EXIT))
    assert w.state() == 'syncing'
    os.replace(str(log), str(tmp_path / 'cloud_log.previous.txt'))
    log.write_text(lines('Upload complete, result OK')[:60] + '\n', encoding='utf-8')
    log.write_text('[x] [AppID %s] Upload complete, result OK\n' % APP, encoding='utf-8')
    assert w.state() == 'ok'


def test_watch_without_steam_log():
    assert steam_cloud.CloudWatch(APP, '').state() == 'unknown'


class FakeInst:
    def __init__(self, pid):
        self.pid = pid
        self.closed = False

    def close(self):
        self.closed = True

    def stop(self):
        pass


class Rig:
    """假的游戏进程和 Steam，手动拨时间。"""

    def __init__(self, monkeypatch):
        self.pids, self.sync, self.logs = {100}, 'none', []
        self.closed, self.killed, self.launched = [], [], []
        self.now = 1000.0
        rig = self

        class Watch:
            def __init__(self, app_id):
                assert 100 in rig.pids, '要在关游戏之前开始看日志'

            def state(self):
                return rig.sync

        monkeypatch.setattr(steam_cloud, 'CloudWatch', Watch)
        monkeypatch.setattr(steam_cloud, 'close_windows', lambda pid: self.closed.append(pid) or 1)
        self.steam, self.steam_on, self.steam_quits, self.other_app = [], True, True, 0
        monkeypatch.setattr(steam_cloud, 'run_steam', self.run_steam)   # 绝不能碰真的 Steam
        monkeypatch.setattr(steam_cloud, 'running_app', lambda: self.other_app)
        monkeypatch.setattr(tbh_butler.subprocess, 'run', self.kill)
        monkeypatch.setattr(tbh_butler.os, 'startfile', self.launched.append, raising=False)
        c = tbh_butler.Controller(self.logs.append, {'autoRecoverGame': True}, None, None, None)
        c.game_pids = lambda: set(self.pids)
        c.steam_running = lambda: self.steam_on
        self.c = c
        self.inst = FakeInst(100)
        c.instances[100] = self.inst
        c.restart_game(self.inst, '测试', self.now)

    def kill(self, args, **kw):
        self.killed.append(int(args[2]))
        self.pids.discard(int(args[2]))

    def run_steam(self, argument):
        self.steam.append(argument)
        if argument == '-silent':
            self.steam_on = True
        elif self.steam_quits:
            self.steam_on = False

    def go(self, seconds):
        for _ in range(int(seconds // 5)):
            self.now += 5
            self.c.restart_progress(self.now)

    def said(self, word):
        return sum(word in x for x in self.logs)


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def test_normal_close_then_wait_for_upload(rig):
    assert rig.closed == [100] and rig.inst.closed
    rig.pids.clear()
    rig.go(10)
    assert rig.killed == []
    rig.sync = 'syncing'
    rig.go(60)
    assert rig.launched == []
    rig.sync = 'ok'
    rig.go(5)
    assert rig.launched == ['steam://rungameid/' + APP]
    rig.pids.add(200)
    rig.go(5)
    assert rig.c.restart_pending is None


def test_force_kill_only_when_close_does_not_work(rig):
    rig.go(10)
    assert rig.killed == []
    rig.go(15)
    assert rig.killed == [100]


def test_failed_sync_keeps_game_closed_until_retry_succeeds(rig):
    rig.pids.clear()
    rig.sync = 'failed'
    rig.go(3600)
    assert rig.launched == []
    assert rig.said('没有重开') == 1
    rig.sync = 'ok'
    rig.go(5)
    assert len(rig.launched) == 1


@pytest.mark.parametrize('state', ['none', 'unknown', 'syncing'])
def test_unconfirmed_sync_never_reopens(rig, state):
    rig.pids.clear()
    rig.sync = state
    rig.go(3600)
    assert rig.launched == []
    assert rig.said('没有重开') == 1


def test_manual_reopen_while_waiting_ends_the_wait(rig):
    rig.pids.clear()
    rig.sync = 'failed'
    rig.go(30)
    rig.pids.add(300)
    rig.go(5)
    assert rig.c.restart_pending is None and rig.launched == []


def test_stop_cancels_pending_reopen(rig):
    rig.pids.clear()
    rig.c.handle(('stop', None))
    rig.sync = 'ok'
    rig.go(30)
    assert rig.launched == []


def test_does_not_attach_again_while_game_is_closing(rig, monkeypatch):
    monkeypatch.setattr(tbh_butler, 'Instance', lambda *a: pytest.fail('不该再连正在关的游戏'))
    rig.c.enabled = True
    rig.c.refresh_status = lambda: None
    rig.c.tick(rig.now + 5)
    assert rig.c.instances == {}


def test_failed_upload_restarts_steam_then_reopens_game(rig):
    rig.pids.clear()
    rig.sync = 'failed'
    rig.go(170)
    assert rig.steam == []                       # 先给 Steam 自己恢复、或人点重试的时间
    rig.go(20)
    assert rig.steam == ['-shutdown', '-silent']
    assert rig.launched == []
    rig.sync = 'syncing'
    rig.go(10)
    assert rig.launched == []
    rig.sync = 'ok'
    rig.go(5)
    assert rig.launched == ['steam://rungameid/' + APP]


def test_upload_recovering_by_itself_leaves_steam_alone(rig):
    rig.pids.clear()
    rig.sync = 'failed'
    rig.go(120)
    rig.sync = 'syncing'
    rig.go(120)
    rig.sync = 'failed'
    rig.go(120)
    assert rig.steam == []


def test_steam_restarts_are_limited(rig):
    rig.pids.clear()
    rig.sync = 'failed'
    rig.go(7200)
    assert rig.steam == ['-shutdown', '-silent'] * 3
    assert rig.launched == [] and rig.said('请检查网络') == 1


def test_stuck_upload_also_restarts_steam(rig):
    rig.pids.clear()
    rig.sync = 'syncing'
    rig.go(590)
    assert rig.steam == []
    rig.go(30)
    assert rig.steam == ['-shutdown', '-silent']


def test_other_steam_game_blocks_steam_restart(rig):
    rig.pids.clear()
    rig.sync, rig.other_app = 'failed', 730
    rig.go(1200)
    assert rig.steam == [] and rig.said('别的 Steam 游戏') == 1
    rig.other_app = 0
    rig.go(15)
    assert rig.steam == ['-shutdown', '-silent']


def test_slow_steam_exit_is_waited_for_not_killed(rig):
    rig.pids.clear()
    rig.sync, rig.steam_quits = 'failed', False
    rig.go(900)
    assert rig.steam == ['-shutdown'] and rig.killed == []
    rig.steam_on = False
    rig.go(5)
    assert rig.steam == ['-shutdown', '-silent']


@pytest.mark.parametrize('ship,protect,want', [(True, True, True), (True, False, True), (False, True, True), (False, False, False)])
def test_prices_are_fetched_for_protection_without_ship(ship, protect, want):
    assert tbh_butler.needs_prices({'autoTradeShip': ship, 'tradeProtectQualified': protect}) is want


@pytest.fixture
def hang(monkeypatch):
    """没重启过的控制器，窗口是不是“未响应”由测试决定。"""
    rig = Rig(monkeypatch)
    rig.closed.clear()
    rig.logs.clear()
    c = rig.c
    c.restart_pending, c.restart_times, c.enabled = None, [], True
    rig.inst = FakeInst(100)
    rig.inst.started, rig.inst.detached, rig.hung = True, False, True
    c.instances[100] = rig.inst
    rig.box = ''
    monkeypatch.setattr(steam_cloud, 'window_hung', lambda pid: rig.hung)
    monkeypatch.setattr(steam_cloud, 'fatal_box', lambda pid: rig.box)

    def wait(seconds, step=5):
        for _ in range(int(seconds // step)):
            rig.now += step
            c.check_hang(rig.now)
    rig.wait = wait
    return rig


def test_hung_window_is_killed_then_waits_for_upload(hang):
    hang.wait(120)
    assert hang.killed == []
    hang.wait(10)
    assert hang.killed == [100] and hang.closed == []   # 卡死的窗口收不到关闭消息，直接结束
    assert hang.said('没有响应')
    hang.c.handle(hang.c.cmds.get_nowait())
    assert hang.inst.closed and 100 not in hang.c.instances
    hang.go(60)
    assert hang.launched == []
    hang.sync = 'ok'
    hang.go(10)
    assert len(hang.launched) == 1


def test_short_hang_or_sleep_is_not_a_hang(hang):
    hang.wait(100)
    hang.hung = False
    hang.wait(5)
    hang.hung = True
    hang.wait(100)
    hang.wait(3600, 3600)   # 电脑睡了一小时，醒来不能把睡着的时间算进去
    hang.wait(100)
    assert hang.killed == []


@pytest.mark.parametrize('off', ['stopped', 'setting', 'not_started'])
def test_hung_window_left_alone(hang, off):
    if off == 'stopped':
        hang.c.enabled = False
    elif off == 'setting':
        hang.c.cfg['autoRecoverGame'] = False
    else:
        hang.inst.started = False
    hang.wait(600)
    assert hang.killed == []


def test_hang_counts_toward_restart_limit(hang):
    hang.c.restart_times = [hang.now] * tbh_butler.RESTART_MAX_IN_WINDOW
    hang.wait(600)
    assert hang.killed == [] and hang.said('不再重启') == 1


def test_window_hung_reads_real_windows():
    assert steam_cloud.window_hung(os.getpid()) is False


# 2026-12-26 15:18：游戏刚打开 3 秒就接入，游戏弹“Fatal error in GC”，窗口又不算“未响应”，一直停在那
@pytest.mark.parametrize('attached', [True, False])
def test_crash_box_restarts_game(hang, attached):
    hang.hung, hang.box, hang.inst.started = False, 'Fatal error in GC', False
    if not attached:
        hang.c.instances.clear()
        hang.c.new_pids[100] = [hang.now, None]
    hang.wait(15)
    assert hang.killed == []
    hang.wait(5)
    assert hang.killed == [100] and hang.said('Fatal error in GC') == 1
    hang.c.handle(hang.c.cmds.get_nowait())
    assert hang.c.restart_pending['pid'] == 100 and hang.inst.closed is attached
    hang.sync = 'ok'
    hang.go(10)
    assert len(hang.launched) == 1


@pytest.fixture
def fresh(hang, monkeypatch):
    """游戏刚打开、还没接入。"""
    hang.hung, hang.window, hang.attached = False, False, []
    hang.c.instances.clear()
    monkeypatch.setattr(steam_cloud, 'game_window_open', lambda pid: hang.window)

    def attach(pid, *_):
        hang.attached.append(hang.now)
        raise RuntimeError('测试里不接入')
    monkeypatch.setattr(tbh_butler, 'Instance', attach)

    def tick(seconds):
        for _ in range(seconds):
            hang.now += 1
            hang.c.tick(hang.now)
        return len(hang.attached)
    hang.tick = tick
    return hang


def test_attach_waits_for_game_window(fresh):
    assert fresh.tick(20) == 0
    fresh.window = True
    assert fresh.tick(5) == 0
    assert fresh.tick(1) == 1


def test_attach_without_window_after_a_minute(fresh):
    assert fresh.tick(60) == 0
    assert fresh.tick(1) == 1


def test_never_attach_to_crashed_game(fresh):
    fresh.box, fresh.window = 'Fatal error in GC', True
    assert fresh.tick(200) == 0


def test_window_checks_read_real_windows():
    assert steam_cloud.fatal_box(os.getpid()) == '' and steam_cloud.game_window_open(os.getpid()) is False


class PopupApi:
    def __init__(self):
        self.reply = {'active': False}

    def liteserverpopup(self, press):
        if isinstance(self.reply, Exception):
            raise self.reply
        return json.dumps(self.reply)


@pytest.fixture
def popup(hang):
    hang.hung = False
    hang.inst.api, hang.inst.popup_errors, hang.inst.last_box_ok, hang.inst.attached_at = PopupApi(), 0, 0, hang.now

    def check(age, times=1, **state):
        hang.inst.api.reply = dict({'active': True, 'ageMs': age * 1000, 'text': '测试'}, **state)
        for _ in range(times):
            hang.c.watchdog(hang.now)
        return hang.c.restart_pending is not None
    hang.check = check
    return hang


@pytest.mark.parametrize('started', [True, False])   # 没登录进去时弹出来也要处理
@pytest.mark.parametrize('state,limit', [
    ({'visibleButton': True, 'fatal': True}, 15),     # 接不上服务器，带“前往 Steam 公告”
    ({'visibleButton': False, 'fatal': False}, 60),   # 正在重试
    ({'visibleButton': True, 'fatal': False}, 120),   # 普通提示，点不掉
])
def test_stuck_popup_restarts_game(popup, state, limit, started):
    popup.inst.started = started
    assert not popup.check(limit - 1, **state)
    assert popup.check(limit, **state)
    assert popup.closed == [100] and popup.said('服务器错误提示') == 1


def test_popup_respects_switch_and_restart_limit(popup):
    popup.c.cfg['autoRecoverGame'] = False
    assert not popup.check(999, fatal=True)
    popup.c.cfg['autoRecoverGame'] = True
    popup.c.restart_times = [popup.now] * tbh_butler.RESTART_MAX_IN_WINDOW
    assert not popup.check(999, times=5, fatal=True)
    assert popup.said('不再重启') == 1


def test_unreadable_popup_is_reported_once_only_if_it_persists(popup):
    popup.inst.api.reply = RuntimeError('字段变了')
    for _ in range(5):
        popup.c.watchdog(popup.now)
    assert popup.said('读不到') == 0
    for _ in range(50):
        popup.c.watchdog(popup.now)
    assert popup.said('读不到') == 1 and popup.c.restart_pending is None


class SynthInst:
    pid, started, started_at, synth_paused_since, cube_retries = 7, True, 0, 0, 0

    def __init__(self):
        self.starts = 0

    def start(self, cfg):
        self.starts += 1


def synth_rig(cfg=None, **syn):
    logs = []
    c = tbh_butler.Controller(logs.append, dict({'mainEnabled': True, 'autoCorrosion': True}, **(cfg or {})), None, None, None)
    c.status_at = 1
    c.status_snapshot = {7: {'synthesis': dict({'enabled': True, 'mode': 'native', 'paused': ''}, **syn), 'corrosion': {'enabled': True}, 'queue': 0}}
    return c, SynthInst(), logs


def run_synth(c, inst, seconds, start=1000):
    for t in range(start, start + seconds + 1, 5):
        c.recover_synthesis(inst, t)


def test_cube_not_ready_retries_after_one_minute_then_slows_down():
    c, inst, logs = synth_rig(enabled=False)
    run_synth(c, inst, 60)
    assert inst.starts == 1 and '魔方还没加载好' in logs[0] and '1 分钟' in logs[0]
    run_synth(c, inst, 1000, 1065)
    assert inst.starts == 6 and '10 分钟' in logs[-1]


def test_real_synthesis_error_still_waits_ten_minutes():
    c, inst, logs = synth_rig(enabled=False, paused='合成请求等待超时')
    run_synth(c, inst, 595)
    assert inst.starts == 0 and logs == ['[7] 合成已暂停：合成请求等待超时；10 分钟后自动重试。']
    run_synth(c, inst, 5, 1600)
    assert inst.starts == 1


def test_status_read_before_start_is_ignored():
    c, inst, logs = synth_rig(enabled=False)
    inst.started_at = 2
    run_synth(c, inst, 600)
    assert logs == [] and inst.starts == 0


def test_corrosion_alone_is_recovered_too():
    c, inst, logs = synth_rig({'mainEnabled': False}, enabled=False)
    run_synth(c, inst, 100)
    assert inst.starts == 0
    c.status_snapshot[7]['corrosion']['enabled'] = False
    run_synth(c, inst, 60)
    assert inst.starts == 1
