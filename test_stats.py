# -*- coding: utf-8 -*-
"""掉落和制作统计的测试。运行：python -m pytest test_stats.py"""
import json
import threading
import time

import pytest

import tbh_butler


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(tbh_butler, 'find_data_file', lambda name: str(tmp_path / name))
    return tbh_butler.History(lambda text: None)


def drop(history, at, *produced):
    with open(history.path, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'eventId': str(at), 'kind': 'box-loot', 'confirmedAt': at, 'produced': [
            {'itemId': k, 'name': str(k), 'category': '其他', 'grade': '未知', 'count': n} for k, n in produced]}) + '\n')


def test_old_unnamed_drops_get_names_and_count(history):
    """新版刚出时不认识的东西只记了编号，当成“其他”没算进统计。"""
    now = time.time() * 1000
    drop(history, now, (191101, 1), (111005, 2))
    drop(history, now - 48 * 3600 * 1000, (191101, 3), (445141900, 1))
    grade, _boxes, rare, stones, drops = history.stats()
    assert stones == {'day': {'灵魂石碎片': 1}, 'all': {'灵魂石碎片': 4}}
    assert drops == {'day': 3, 'all': 7}
    assert grade['all'] == {'罕见': 2, '至宝': 1}


def test_item_counts_split_drops_and_crafted(history):
    now = time.time() * 1000
    drop(history, now, (191101, 2))
    drop(history, now - 48 * 3600 * 1000, (191101, 3), (191204, 1))
    history.record_crafted(1, [{'itemKey': 191204, 'count': 1}])
    assert history.item_counts() == {191101: [2, 5, 0, 0], 191204: [0, 1, 1, 1]}


def test_new_items_are_named():
    items = tbh_butler.load_items()
    assert items['191204'] == ['丰饶灵魂石 - 折磨', '材料', '天界']
    assert items['190004'][0] == '灵魂石 - 折磨'
    for name, base in tbh_butler.STONE_KINDS:
        assert str(base + 3) in items, name


@pytest.mark.parametrize('on,difficulty,want', [(True, 3, 3), (True, 0, 0), (False, 3, -1)])
def test_craft_setting_reaches_script(on, difficulty, want):
    cfg = dict(tbh_butler.DEFAULTS, craftAbundance=on, craftAbundanceDifficulty=difficulty)
    assert tbh_butler.runtime_config(cfg)['liteCraftStone'] == want


@pytest.mark.parametrize('own,want', [
    ({191004: 12, 191101: 2}, '做下一个还差碎片 3 个。'),
    ({191101: 9}, '做下一个还差空灵魂石 1 个。'),
    ({191004: 1, 191101: 11}, '够做 1 个丰饶灵魂石。'),
])
def test_material_text(own, want):
    assert tbh_butler.stone_material_text(own, 3).endswith(want)


@pytest.mark.parametrize('cfg,want', [({}, (True, 90)), ({'guildAltar': False}, (False, 90)),
                                      ({'guildAltarIntervalMinutes': 5}, (True, 30)), ({'guildAltarIntervalMinutes': 9999}, (True, 720))])
def test_altar_setting_reaches_script(cfg, want):
    out = tbh_butler.runtime_config(dict(tbh_butler.DEFAULTS, **cfg))
    assert (out['liteAltar'], out['liteAltarIntervalMinutes']) == want


@pytest.mark.parametrize('cfg,want', [({}, True), ({'guildAltarFight': False}, False), ({'guildAltar': False}, False)])
def test_altar_fight_setting_reaches_script(cfg, want):
    out = tbh_butler.runtime_config(dict(tbh_butler.DEFAULTS, **cfg))
    assert out['liteAltarFight'] is want
    # 改战斗数值的功能必须一直是关的，不能拿去打公会 Boss
    assert not (out['instantKill'] or out['godMode'] or out['waveLock'])


def test_altar_channel_is_logged():
    """祭坛的日志频道要在白名单里，不然日志里看不到（1.0.11 开发时漏过祭坛）。"""
    src = open(tbh_butler.os.path.join(tbh_butler.os.path.dirname(tbh_butler.__file__), 'tbh_butler.js'), encoding='utf-8').read()
    altar = "channelLog('公会祭坛'"
    assert altar in src and '[公会祭坛]' in tbh_butler.LOG_CHANNELS


def test_altar_reward_is_named_in_log(history):
    """领到的东西要写名字和品质，不认识的写编号。"""
    logs = []
    inst = tbh_butler.Instance.__new__(tbh_butler.Instance)
    inst.pid, inst.log, inst.history , inst.altar_refs = 7, logs.append, history, set()
    inst._on_message({'type': 'send', 'payload': {'type': 'lite_altar_reward', 'text': '已领取第 1 格（甲 献祭）的奖励', 'made': [
        {'itemKey': 134001, 'count': 1}, {'itemKey': 160205, 'count': 2}, {'itemKey': 999999, 'count': 1}]}}, None)
    assert logs == ['[7] [公会祭坛] 已领取第 1 格（甲 献祭）的奖励，领到：不朽铭文卷轴（不朽）、公会纪念币（不朽） ×2、物品 999999。']


def test_crafted_uids_survive_restart(history):
    history.record_crafted(1, [{'itemKey': 503091, 'count': 1, 'uid': '509617364167960000'}])
    with open(history.crafted_path, 'a', encoding='utf-8') as f:
        f.write('{"itemId":503091}\n坏行\n')   # 以前没记编号的、写坏的都跳过
    assert history.crafted_uids() == ['509617364167960000']


@pytest.mark.parametrize('change, want', [
    ({'autoCraft': True}, True),
    ({'autoCraft': False, 'craftFrozenOrb': False}, False),
    ({'autoCraft': True, 'autoCorrosion': False}, False),
    ({'autoCraft': True, 'corrosionCrafted': False}, False),
])
def test_corrode_crafted_config(change, want):
    cfg = dict(tbh_butler.DEFAULTS, autoTradeShip=False, tradeProtectQualified=False, **change)
    out = tbh_butler.runtime_config(cfg, crafted_uids=['1'])
    assert (out['liteCorrodeCrafted'], out['liteCorrodeCraftedMaxGrade'], out['liteCraftedUids']) == (want, 4, ['1'])
    assert tbh_butler.needs_prices(cfg) is want


@pytest.mark.parametrize('basis, priced', [('sell', ['1', '2']), ('buy', ['2'])])
def test_market_values_do_not_depend_on_basis(basis, priced):
    market = tbh_butler.MarketService.__new__(tbh_butler.MarketService)
    row = {'n': 'x', 'v': 9, 'su': 0.03, 'bu': 0, 't': ''}
    market.lock, market.data = threading.Lock(), {'updatedAt': time.time(), 'items': {
        '1': dict(row, s=0.21, b=0.0), '2': dict(row, s=0.5, b=0.7)}}
    out = json.loads(market.payload(basis))
    assert list(out['items']) == priced and out['values'] == {'1': 0.21, '2': 0.7}


@pytest.mark.parametrize('cfg, mode', [({}, 1), ({'sameLevelSynthesis': True, 'crossLevelSynthesis': False}, 0),
                                       ({'sameLevelSynthesis': False}, 2)])
def test_synth_level_mode(cfg, mode):
    assert tbh_butler.synth_level_mode(cfg) == mode
    assert tbh_butler.synth_level_mode(dict(zip(('_', 'sameLevelSynthesis', 'crossLevelSynthesis', '_'), tbh_butler.SYNTH_LEVEL_MODES[mode]))) == mode


@pytest.mark.parametrize('cfg,want', [
    ({}, (False, [k for k, _ in tbh_butler.BOSS_TARGETS], 0)),
    ({'bossFight': True, 'bossTargets': {'torment': False, 'normal': False}, 'bossKeepStones': 5},
     (True, ['tormentPlague', 'hell', 'hellPlague', 'nightmare', 'nightmarePlague'], 5)),
    # 原版那个开关不算数，免得更新后自己开始用灵魂石
    ({'autoBoss': True}, (False, [k for k, _ in tbh_butler.BOSS_TARGETS], 0))])
def test_boss_setting_reaches_script(cfg, want):
    out = tbh_butler.runtime_config({**tbh_butler.DEFAULTS, **cfg})
    assert (out['liteBoss'], out['liteBossTargets'], out['liteBossKeep']) == want
    assert out['autoBoss'] is False


STONE = {'id': 's1', 'slot': 2, 'owner': '乙'}


def test_guild_record_one_row_per_boss(history):
    history.record_guild('fight', {'account': 'steam:1', 'ref': 's1', 'stone': STONE, 'helper': '丙', 'readyAt': 5000}, at=1000)
    history.record_guild('reward', {'account': 'steam:1', 'ref': 's1', 'stone': STONE, 'made': [{'itemKey': 191101, 'count': 2}]}, at=6000)
    history.record_guild('detail', {'account': 'steam:1', 'ref': 's1', 'stone': STONE, 'made': [{'itemKey': 191101, 'count': 2}],
                                    'parts': [['打 Boss', 1], ['助战', 1]]}, at=6010)
    history.record_guild('fight', {'account': 'steam:2', 'ref': 's1', 'stone': STONE, 'helper': ''}, at=2000)   # 另一个号打同一个 Boss
    b, a = history.guild_rows()   # 新的在前
    assert (a['fought'], a['helper'], a['claimed'], a['parts']) == (1000, '丙', 6000, [['打 Boss', 1], ['助战', 1]])
    assert a['items'] == [{'itemId': 191101, 'name': '灵魂石碎片', 'count': 2}]
    assert (b['fought'], b['helper'], b['claimed'], b['items']) == (2000, '', None, None)
    assert tbh_butler.altar_boss_text(a['stone']) == '第 2 格（乙 献祭）'
    assert tbh_butler.altar_parts_text(a['parts']) == '打 Boss 1 件、助战 1 件'


def test_guild_own_claim_joins_its_boss_later(history):
    history.record_guild('fight', {'ref': 's1', 'stone': STONE, 'helper': '丙'}, at=1000)
    history.record_guild('reward', {'ref': 'me-1', 'made': [{'itemKey': 191101, 'count': 1}]}, at=6000)
    assert len(history.guild_rows()) == 2
    history.record_guild('detail', {'ref': 'me-1', 'stone': STONE, 'made': [{'itemKey': 191101, 'count': 1}]}, at=6010)
    row, = history.guild_rows()
    assert (row['fought'], row['claimed']) == (1000, 6000)


def test_no_guild_record_yet(history):
    assert history.guild_rows() == []


@pytest.mark.parametrize('mode,want', [('wait', 'wait'), ('skip', 'skip'), ('random', 'random'), ('乱写', 'wait'), (None, 'wait')])
def test_helper_setting_reaches_script(mode, want):
    cfg = dict(tbh_butler.DEFAULTS, guildAltarHelpers=[{'id': 'x', 'name': '丙'}, {'name': '甲'}], guildAltarHelperBusy=mode)
    out = tbh_butler.runtime_config(cfg)
    assert out['liteAltarHelperBusy'] == want
    assert out['liteAltarHelpers'] == [{'id': 'x', 'name': '丙'}, {'id': '', 'name': '甲'}]


def test_member_list_replace_or_add():
    old = [{'id': 'a', 'name': '甲'}, {'id': 'b', 'name': '乙'}]
    new = [{'id': 'b', 'name': '乙改名'}]
    assert tbh_butler.merge_members(old, {'full': True, 'rows': new}) == new
    assert tbh_butler.merge_members(old, {'full': False, 'rows': new}) == [old[0], new[0]]


def altar_said(history, *payloads):
    said = []
    inst = tbh_butler.Instance.__new__(tbh_butler.Instance)
    inst.pid, inst.log, inst.history, inst.members, inst.altar_refs = 1, said.append, history, None, set()
    for p in payloads:
        inst._on_message({'type': 'send', 'payload': p}, None)
    return said


def test_altar_log_says_boss_and_helper_reward(history):
    made = [{'itemKey': 191101, 'count': 2}]
    reward = {'type': 'lite_altar_reward', 'ref': 's1', 'stone': STONE, 'text': '已领取第 2 格（乙 献祭）的奖励', 'made': made}
    detail = {'type': 'lite_altar_detail', 'ref': 's1', 'stone': STONE, 'name': '第 2 格（乙 献祭）', 'made': made,
              'parts': [['打 Boss', 1], ['助战', 1]], 'helped': True}
    said = altar_said(history, reward, detail)
    assert said[1] == '[1] [公会祭坛] 第 2 格（乙 献祭）的奖励，其中打 Boss 1 件、助战 1 件。'
    alone = altar_said(history, dict(detail, parts=[['打 Boss', 1]], helped=False))
    assert '领到：灵魂石碎片' in alone[0] and '没有助战奖励' in alone[0]
    assert len(history.guild_rows()) == 1
