# -*- coding: utf-8 -*-
"""TBH小管家：自动合成、存仓、腐蚀、开箱（含掉落记录）、自动地图。
游戏内脚本换成了不卡帧的原生闸门，见 build_js.py。"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import tkinter as tk
from tkinter import ttk

import frida

import steam_cloud
import tray
import updater

APP_NAME = 'TBH小管家'
VERSION = '1.0.37'
CREDIT = '基于 buguniaoOVO/TBHHelper（TBH助手，by 阿丸AWan）二次开发'
GAME_EXE = 'taskbarhero.exe'
STEAM_APP_ID = '3678970'  # TaskbarHero 的 Steam 编号
FROZEN = getattr(sys, 'frozen', False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
RES_DIR = getattr(sys, '_MEIPASS', APP_DIR)
JS_PATH = os.path.join(RES_DIR, 'tbh_butler.js')
ITEMS_PATH = os.path.join(RES_DIR, 'items.json')
NEW_ITEMS_PATH = os.path.join(RES_DIR, 'items_new.json')   # 1.1.5 新增的物品，名字从游戏里读的
CONFIG_PATH = os.path.join(APP_DIR, 'tbh_butler_config.json')
LOG_PATH = os.path.join(APP_DIR, 'tbh_butler.log')
HISTORY_NAME = 'auto_synthesis_history.jsonl'
RARE_NAME = 'auto_synthesis_rare_drops.jsonl'
CRAFTED_NAME = 'tbh_butler_crafted.jsonl'
GUILD_NAME = 'tbh_butler_guild.jsonl'

GRADES = ['普通', '罕见', '稀有', '传奇', '不朽', '至宝', '超凡', '天界', '神圣', '宇宙']
RARE_GRADES = {'超凡', '天界', '神圣', '宇宙'}
# 合成的等级选项：(文字, sameLevelSynthesis, crossLevelSynthesis, 说明)
SYNTH_LEVEL_MODES = [
    ('只合同等级', True, False, '9 件的等级必须完全一样，80 和 90 级各合各的。凑得慢，但 9 件 90 级必出 90 级。'),
    ('跨等级：80-90 混合合成', True, True,
     '尽量往 90 级合。90 级够 9 件就单独合，必出 90 级；有 5~8 件时，用 5 件 90 级配 4 件 80 级，约 70% 出 90 级，多的 90 级留着；'
     '不到 5 件就不混，混了也不会更容易出。80 级自己够 9 件就单独合，约 30% 出 90 级。'),
    ('不限等级', False, True, '只看类别和品级，不管等级，凑够 9 件就试着合。等级差太多的，游戏不收，会跳过。')]
CATEGORIES = [('equipment', '装备'), ('accessory', '首饰'), ('material', '材料'), ('relic', '圣物')]
# 指定的公会助战都用不了时怎么办
HELPER_BUSY_MODES = [('wait', '先不打，剩 2 小时还不行再带别人'), ('skip', '不打，绝不带别人'), ('random', '马上带别人（等级高的优先）')]
PLAGUE_DIFFICULTIES = ['噩梦', '地狱', '折磨']  # 对应游戏里的 1/2/3
STAGE_DIFFICULTIES = ['普通', '噩梦', '地狱', '折磨']  # 对应游戏里的 0/1/2/3

# 自动打 Boss 用的灵魂石：(游戏内脚本里的名字, 文字)，按先打谁排
BOSS_TARGETS = [('torment', '折磨'), ('tormentPlague', '瘟疫折磨'), ('hell', '地狱'), ('hellPlague', '瘟疫地狱'),
                ('nightmare', '噩梦'), ('nightmarePlague', '瘟疫噩梦'), ('normal', '普通')]

# 小管家不提供的功能，启动时一律强制关闭（autoBoss 是原版的打 Boss，这里换成了自己写的 liteBoss）
FORCED_OFF = {
    'autoBoss': False,
    'autoHalloweenEvent': False, 'instantKill': False,
    'godMode': False, 'waveLock': False, 'memoryClean': False, 'showDropPreview': False,
    'plaguePriceScanEnabled': False, 'autoRestartGame': False,
}

SYNTH_CATEGORIES = [('equipment', '装备'), ('accessory', '首饰'), ('material', '材料')]
# 铭刻材料 = 普通/非凡/稀有/传说/不朽/奥术/超越/天界/神圣/宇宙 铭文卷轴
INSCRIPTION_ITEM_KEYS = [130001, 131001, 132001, 133001, 134001, 135001, 136001, 137001, 138001, 139001]

DEFAULTS = {
    'mainEnabled': True,
    'categories': {'equipment': True, 'accessory': True, 'material': True},
    'maxGrades': {'equipment': 8, 'accessory': 8, 'material': 8},
    'sameLevelSynthesis': True,
    'crossLevelSynthesis': True,
    'synthSkipInscription': True,
    'autoDepositUnsynthable': True,
    'autoDepositAllItems': True,
    'materialStashFirst': True,
    'autoDepositIntervalMinutes': 10,
    'autoCorrosion': True,
    'autoCraft': False,
    'craftMaxGrade': 2,
    'craftFrozenOrb': True,
    'craftAbundance': True,
    'craftAbundanceDifficulty': 3,
    'guildAltar': True,
    'guildAltarIntervalMinutes': 90,
    'guildAltarFight': True,
    'guildAltarHelpers': [],        # 指定的助战，排前面的先带：[{'id': 游戏里的编号, 'name': 名字}]
    'guildAltarHelperBusy': 'wait',
    'guildMembers': {},             # 见过的公会成员，给下拉框用：{账号: [{'id', 'name'}]}
    # 自动打 Boss：不沿用原版的 autoBoss，免得更新后自己开始用灵魂石
    'bossFight': False,
    'bossTargets': {key: True for key, _ in BOSS_TARGETS},
    'bossKeepStones': 0,
    # 打 Boss 换装：没按过“记成 Boss 套”就什么都不做
    'bossSwap': True,
    'bossLoadouts': {},   # {'steam:号': 那一套}
    'corrosionCategoryRules': {
        'equipment': {'enabled': True, 'maxGrade': 6},
        'accessory': {'enabled': True, 'maxGrade': 4},
        'material': {'enabled': False, 'maxGrade': 4},
        'relic': {'enabled': False, 'maxGrade': 4},
    },
    'corrosionCrafted': True,
    'corrosionCraftedMaxGrade': 4,
    'corrosionWarehouseThresholdPercent': 50,
    'corrosionPollutionThreshold': 300,
    'corrosionMinimumIntervalMinutes': 5,
    'corrosionIncludeStash': False,
    'corrosionProtectSoulstones': True,
    'corrosionProtectOfferingMaterials': True,
    'corrosionProtectJackTickets': True,
    'corrosionProtectRelics': True,
    'corrosionExcludeOfferingCoins': True,
    'autoOpenBoxes': True,
    'boxScanIntervalSeconds': 15,
    'autoRecoverGame': True,
    'autoPlagueMapEnabled': False,
    'autoPlagueDifficulty': 3,
    'autoPlagueStageNo': 20,
    'mapByPollution': True,
    'mapPollutionEnter': 300,
    'mapPollutionLeave': 100,
    'normalDifficulty': 3,
    'normalAct': 3,
    'normalStage': 9,
    'autoPlagueCheckIntervalMinutes': 7,
    'mapSwitchMinimumIntervalSeconds': 10,
    'scanIntervalSeconds': 15,
    'scanJitterSeconds': 3,
    'autoStart': False,
    'minimizeToTray': False,
    'autoUpdateCheck': True,
    # 自动交易船：把物品放进游戏的交易船，冷却结束后进 Steam 库存
    'autoTradeShip': False,
    'autoTradeShipIntervalMinutes': 3,
    'autoTradeShipMinPriceCny': 0.5,
    'tradePriceBasis': 'sell',          # sell = 最低在售价（原版做法），buy = 最高求购价
    'tradeRequireBuyOrder': True,
    'tradeMinBuyCny': 0.0,
    'tradeMinVolume': 0,
    'tradeProtectQualified': True,
    'tradeKeepSoulstones': True,
}
MARKET_PATH = os.path.join(RES_DIR, 'market.json')
PRICE_CACHE_PATH = os.path.join(APP_DIR, 'tbh_butler_prices.json')
TRADE_STATE_PATH = os.path.join(APP_DIR, 'tbh_butler_tradeship.json')
PRICE_BASIS = [('sell', '最低在售价'), ('buy', '最高求购价')]


def find_data_file(name):
    """掉落记录和原版助手共用一份：先找程序目录，再找上一级（原版目录）。"""
    for d in (APP_DIR, os.path.dirname(APP_DIR)):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return os.path.join(APP_DIR, name)


def legacy_config():
    """原版助手的设置，翻译成小管家的字段。"""
    for p in (os.path.join(APP_DIR, 'auto_synthesis_config.json'),
              os.path.join(os.path.dirname(APP_DIR), 'auto_synthesis_config.json')):
        if not os.path.exists(p):
            continue
        try:
            cfg = json.load(open(p, encoding='utf-8'))
        except Exception:
            return {}
        out = {k: v for k, v in cfg.items() if k in DEFAULTS}
        if cfg.get('autoDepositCooldownMs'):
            out['autoDepositIntervalMinutes'] = max(1, int(cfg['autoDepositCooldownMs']) // 60000)
        if cfg.get('corrosionMinimumIntervalMs'):
            out['corrosionMinimumIntervalMinutes'] = max(1, int(cfg['corrosionMinimumIntervalMs']) // 60000)
        if cfg.get('autoPlagueCheckIntervalMs'):
            out['autoPlagueCheckIntervalMinutes'] = max(1, int(cfg['autoPlagueCheckIntervalMs']) // 60000)
        last = cfg.get('lastAutomationSettings') or {}
        for key in ('mainEnabled', 'autoDepositUnsynthable', 'autoCorrosion', 'autoOpenBoxes', 'autoPlagueMapEnabled'):
            if key in last:
                out[key] = bool(last[key])
        out.pop('boxScanIntervalMs', None)
        return out
    return {}


def load_config():
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        try:
            cfg = json.load(open(CONFIG_PATH, encoding='utf-8'))
        except Exception:
            cfg = {}
    legacy = legacy_config()
    merged = json.loads(json.dumps(DEFAULTS))
    for key in DEFAULTS:
        if key in cfg:
            merged[key] = cfg[key]
        elif key in legacy:
            merged[key] = legacy[key]
    for key in ('categories', 'maxGrades', 'bossTargets'):
        value = json.loads(json.dumps(DEFAULTS[key]))
        value.update(legacy.get(key) or {})
        value.update(cfg.get(key) or {})
        merged[key] = value
    rules = json.loads(json.dumps(DEFAULTS['corrosionCategoryRules']))
    rules.update(legacy.get('corrosionCategoryRules') or {})
    rules.update(cfg.get('corrosionCategoryRules') or {})
    merged['corrosionCategoryRules'] = rules
    return merged


def save_config(cfg):
    tmp = CONFIG_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


FROZEN_ORB_KEYS = (140003, 140004, 425041)   # 皮革、铜块、至宝冰冻法球（能上市场的那种）


# 灵魂石：(种类, 普通难度的物品键)，同种类按 普通、噩梦、地狱、折磨 依次加 1
STONE_KINDS = [('灵魂石', 190001), ('被污染的灵魂石', 190101), ('空灵魂石', 191001), ('丰饶灵魂石', 191201),
               ('镀金灵魂石', 191301), ('灵魂石（不可交易）', 195001), ('被污染的（不可交易）', 195101),
               ('丰饶（不可交易）', 195201), ('镀金（不可交易）', 195301)]
STONE_SHARD_KEY = 191101
STONE_SHARD_NEED = (2, 3, 4, 5)   # 做一个丰饶灵魂石要的碎片，按难度


def load_items():
    """{物品键: [名字, 类别, 品级]}，原版的表加上新版游戏新增的。"""
    items = {}
    for path in (ITEMS_PATH, NEW_ITEMS_PATH):
        try:
            with open(path, encoding='utf-8') as f:
                items.update(json.load(f))
        except Exception:
            pass
    return items


def load_new_item_keys():
    try:
        with open(NEW_ITEMS_PATH, encoding='utf-8') as f:
            return list(json.load(f))
    except Exception:
        return []


def stone_material_text(own, difficulty):
    """手上的材料还能做几个丰饶灵魂石，不够时说差什么。"""
    empty, shard, need = own.get(191001 + difficulty, 0), own.get(STONE_SHARD_KEY, 0), STONE_SHARD_NEED[difficulty]
    text = '现在有 空灵魂石 - %s %d 个、灵魂石碎片 %d 个，' % (STAGE_DIFFICULTIES[difficulty], empty, shard)
    n = min(empty, shard // need)
    if n:
        return text + '够做 %d 个丰饶灵魂石。' % n
    lack = (['空灵魂石 1 个'] if not empty else []) + (['碎片 %d 个' % (need - shard)] if shard < need else [])
    return text + '做下一个还差%s。' % '、'.join(lack)


def helper_busy_mode(cfg):
    mode = cfg.get('guildAltarHelperBusy')
    return mode if mode in dict(HELPER_BUSY_MODES) else 'wait'


def merge_members(old, got):
    """游戏给的是完整的助战名单就整个换掉；只是奖励名单里的几个人就补进去。"""
    if got.get('full'):
        return list(got['rows'])
    ids = {p['id'] for p in got['rows']}
    return [p for p in old if p['id'] not in ids] + list(got['rows'])


def altar_boss_text(stone):
    """和日志里一样的叫法：第 2 格（甲 献祭）"""
    if not stone:
        return ''
    return '第 %s 格' % stone.get('slot') + ('（%s 献祭）' % stone['owner'] if stone.get('owner') else '')


def altar_parts_text(parts):
    return '、'.join('%s %d 件' % (name, n) for name, n in parts or [])


def loadout_text(loadouts):
    """记下的 Boss 套有什么，写在按钮旁边。"""
    parts = []
    for one in loadouts.values():
        boxes = sum(uid != '0' for uid in one['boxes'])
        relics = sum(uid != '0' for row in one['sockets'] for uid in row)
        skills = len(one.get('skills') or {})
        gear = sum(uid != '0' for row in (one.get('gear') or {}).values() for uid in row)
        text = '圣物匣 %d 个、圣物 %d 件、' % (boxes, relics)
        text += '%d 个英雄的技能、' % skills if skills else '没记技能、'
        parts.append(text + ('装备和饰品 %d 件' % gear if gear else '没记装备（要换就重新记一次）'))
    return '已记下：' + '；'.join(parts) if parts else '还没记，现在不会换'


def craft_material_keys(max_grade):
    """制作用的矿石、锭：物品键 14xxxx，千位是品级（0 普通、1 罕见、2 稀有）。"""
    keys = []
    try:
        items = json.load(open(ITEMS_PATH, encoding='utf-8'))
    except Exception:
        items = {}
    for key in items:
        k = int(key) if key.isdigit() else 0
        if 140000 <= k < 150000 and (k // 1000) % 10 <= max_grade:
            keys.append(k)
    return sorted(keys)


def synth_level_mode(cfg):
    """设置对应 SYNTH_LEVEL_MODES 里的第几项。"""
    if not cfg.get('sameLevelSynthesis', True):
        return 2
    return 1 if cfg.get('crossLevelSynthesis', True) else 0


def needs_prices(cfg):
    """交易船要按价格挑东西；交易船关着时，保护能卖的物品不被合成、腐蚀也要看价格。"""
    return bool(cfg.get('autoTradeShip') or cfg.get('tradeProtectQualified', True) or corrodes_crafted(cfg))


def corrodes_crafted(cfg):
    """自己做的低级装备也腐蚀：查不到市场价的一律留着，所以开着就要取价格。"""
    return bool(cfg.get('autoCorrosion') and (cfg.get('autoCraft') or cfg.get('craftFrozenOrb', True)) and
                cfg.get('corrosionCrafted', True))


def runtime_config(cfg, trade_state=None, crafted_uids=()):
    """把界面设置翻译成游戏内脚本 start() 认识的配置。"""
    out = dict(cfg)
    out.update(FORCED_OFF)
    out['executeMode'] = 'native'
    out['mode'] = 'synthesis'
    out['threshold'] = 9
    out['intervalMs'] = max(5, int(cfg.get('scanIntervalSeconds', 15))) * 1000
    out['scanJitterMs'] = max(0, min(10, int(cfg.get('scanJitterSeconds', 3)))) * 1000
    out['autoDepositCooldownMs'] = max(1, int(cfg.get('autoDepositIntervalMinutes', 10))) * 60000
    out['corrosionMinimumIntervalMs'] = max(1, int(cfg.get('corrosionMinimumIntervalMinutes', 5))) * 60000
    out['boxScanIntervalMs'] = max(15, int(cfg.get('boxScanIntervalSeconds', 15))) * 1000
    out['autoPlagueCheckIntervalMs'] = max(1, int(cfg.get('autoPlagueCheckIntervalMinutes', 7))) * 60000
    # 普通关卡 key = (难度+1)*1000 + 章*100 + 关，游戏内脚本会再用关卡缓存核对一遍
    # 原版脚本自带“合成忽略列表”：列表里的物品不进合成，也不会被腐蚀
    out['synthesisIgnoreItemIds'] = list(INSCRIPTION_ITEM_KEYS) if cfg.get('synthSkipInscription', True) else []
    # 制作：蓝色及以下的矿石、锭（14xxxx）留给魔方制作，不进合成（合成忽略列表同时挡住腐蚀）
    out['liteCraft'] = bool(cfg.get('autoCraft'))
    out['liteCraftMaxGrade'] = max(0, min(2, int(cfg.get('craftMaxGrade', 2))))
    if out['liteCraft']:
        out['synthesisIgnoreItemIds'] = out['synthesisIgnoreItemIds'] + craft_material_keys(out['liteCraftMaxGrade'])
    # 专做 Lv.10~20 副武器：皮革、铜块留给它；做出来的至宝冰冻法球不管价格数据新不新，都不合成、不腐蚀
    out['liteCraftOrb'] = bool(cfg.get('craftFrozenOrb', True))
    if out['liteCraftOrb']:
        out['synthesisIgnoreItemIds'] = sorted(set(out['synthesisIgnoreItemIds']) | set(FROZEN_ORB_KEYS))
    out['liteCorrodeCrafted'] = corrodes_crafted(cfg)
    out['liteCorrodeCraftedMaxGrade'] = max(0, min(5, int(cfg.get('corrosionCraftedMaxGrade', 4))))
    out['liteCraftedUids'] = list(crafted_uids)
    out['liteCraftStone'] = max(0, min(3, int(cfg.get('craftAbundanceDifficulty', 3)))) if cfg.get('craftAbundance', True) else -1
    # 公会祭坛：隔一段时间看一次，没打过的 Boss 带助战去打，封印到期 1 分钟后领奖
    out['liteAltar'] = bool(cfg.get('guildAltar', True))
    out['liteAltarFight'] = out['liteAltar'] and bool(cfg.get('guildAltarFight', True))
    out['liteAltarIntervalMinutes'] = max(30, min(720, int(cfg.get('guildAltarIntervalMinutes', 90))))
    out['liteAltarHelpers'] = [{'id': str(p.get('id') or ''), 'name': str(p.get('name') or '')} for p in cfg.get('guildAltarHelpers') or []]
    out['liteAltarHelperBusy'] = helper_busy_mode(cfg)
    # 自动打 Boss：灵魂石比要留的多就去打 3-10
    targets = cfg.get('bossTargets') or {}
    out['liteBoss'] = bool(cfg.get('bossFight'))
    out['liteBossTargets'] = [key for key, _ in BOSS_TARGETS if targets.get(key, True)]
    out['liteBossKeep'] = max(0, int(cfg.get('bossKeepStones', 0)))
    # 打 Boss 换装：换之前那套按账号写在程序旁边的 tbh_butler_worn_*.json，闪退了也换得回来
    out['liteLoadout'] = bool(cfg.get('bossSwap', True))
    out['liteLoadoutDir'] = os.path.join(APP_DIR, '')
    out['normalStageKey'] = ((int(cfg.get('normalDifficulty', 3)) + 1) * 1000 +
                             int(cfg.get('normalAct', 3)) * 100 + int(cfg.get('normalStage', 9)))
    # 交易船：一次检查放一件，按价格从高到低；不设价格上限
    out['autoTradeShip'] = bool(cfg.get('autoTradeShip'))
    out['autoTradeShipIntervalMs'] = max(1, int(cfg.get('autoTradeShipIntervalMinutes', 3))) * 60000
    out['autoTradeShipPriceMode'] = 'highest'
    out['autoTradeShipMaxPriceCny'] = 0
    out['autoTradeShipMinPriceCny'] = max(0.0, float(cfg.get('autoTradeShipMinPriceCny', 0.5)))
    if trade_state:
        out['tradeShipLockedUids'] = list(trade_state.get('lockedUids') or [])
        out['tradeShipDeferredItems'] = list(trade_state.get('deferredItems') or [])
    return out


def local_iso(ms):
    t = time.localtime(ms / 1000.0)
    off = t.tm_gmtoff
    sign = '+' if off >= 0 else '-'
    off = abs(off)
    return time.strftime('%Y-%m-%dT%H:%M:%S', t) + '%s%02d:%02d' % (sign, off // 3600, off % 3600 // 60)


class Logger:
    def __init__(self):
        self.q = queue.Queue()
        self.lock = threading.Lock()

    def __call__(self, text):
        line = time.strftime('%H:%M:%S ') + str(text)
        self.q.put(line)
        with self.lock:
            try:
                if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 2 * 1024 * 1024:
                    os.replace(LOG_PATH, LOG_PATH + '.old')
                with open(LOG_PATH, 'a', encoding='utf-8') as f:
                    f.write(time.strftime('%Y-%m-%d ') + line + '\n')
            except Exception:
                pass


class History:
    """开箱掉落记录，格式与原版助手的 auto_synthesis_history.jsonl 相同，可以互相读。"""

    def __init__(self, log):
        self.log = log
        self.lock = threading.Lock()
        self.path = find_data_file(HISTORY_NAME)
        self.rare_path = find_data_file(RARE_NAME)
        self.crafted_path = find_data_file(CRAFTED_NAME)
        self.guild_path = find_data_file(GUILD_NAME)
        self.guild_changed = False   # 有新记录，界面开着那页就刷新
        self.items = load_items()
        self.seen = None

    def _load_seen(self):
        seen = set()
        for p in (self.path, self.rare_path):
            if not os.path.exists(p):
                continue
            with open(p, encoding='utf-8') as f:
                for line in f:
                    try:
                        seen.add(json.loads(line).get('eventId'))
                    except Exception:
                        pass
        self.seen = seen

    def _append(self, path, row):
        if row['eventId'] in self.seen:
            return False
        self.seen.add(row['eventId'])
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
        return True

    def info(self, item_id):
        """[名字, 类别, 品级]。开箱记录里偶尔有后面多拼了三位数的编号，去掉再查。"""
        item_id = int(item_id or 0)
        return (self.items.get(str(item_id)) or (self.items.get(str(item_id // 1000)) if item_id >= 1000000 else None)
                or [str(item_id), '其他', ''])

    def _named(self, p):
        """以前不认识、只记了编号的掉落，补上名字、类别和品级。"""
        if p.get('name') != str(p.get('itemId')):
            return p
        name, cat, grade = self.info(p['itemId'])
        p = dict(p, name=name, category=cat)
        if p.get('grade') in (None, '', '未知') and grade:
            p['grade'] = grade
        return p

    def record_crafted(self, pid, made):
        """制作成品单独记一个文件，不混进掉落记录。"""
        at = int(time.time() * 1000)
        try:
            with self.lock, open(self.crafted_path, 'a', encoding='utf-8') as f:
                for row in made:
                    f.write(json.dumps({'at': at, 'time': local_iso(at), 'pid': pid, 'itemId': int(row['itemKey']),
                                        'name': self.info(row['itemKey'])[0], 'count': int(row.get('count') or 1),
                                        'uid': str(row.get('uid') or '')},
                                       ensure_ascii=False, separators=(',', ':')) + '\n')
        except Exception as e:
            self.log('写制作记录失败：%s' % e)

    def record_guild(self, kind, p, at=None):
        """公会祭坛：fight 打完一个 Boss、reward 领到东西、detail 游戏的奖励名单（分得出几件是助战的）。"""
        at = int(at or time.time() * 1000)
        row = {'at': at, 'time': local_iso(at), 'kind': kind, 'account': str(p.get('account') or ''),
               'ref': str(p.get('ref') or ''), 'stone': p.get('stone') or None}
        if kind == 'fight':
            row.update(helper=p.get('helper') or '', readyAt=int(p.get('readyAt') or 0))
        else:
            row['items'] = [{'itemId': int(x['itemKey']), 'name': self.info(x['itemKey'])[0], 'count': int(x.get('count') or 1)}
                            for x in p.get('made') or []]
        if kind == 'detail':
            row['parts'] = p.get('parts') or []
        try:
            with self.lock, open(self.guild_path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            self.guild_changed = True
        except Exception as e:
            self.log('写公会祭坛记录失败：%s' % e)

    def guild_rows(self):
        """一个 Boss 一行，新的在前：{stone, fought, helper, readyAt, claimed, items, parts}，没有的是 None。"""
        raw = []
        try:
            with self.lock, open(self.guild_path, encoding='utf-8') as f:
                for line in f:
                    try:
                        raw.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            return []
        # 自己点领取的，先记的时候还不知道是哪个 Boss，后来的奖励名单才说
        known = {(r['account'], r['ref']): r['stone']['id'] for r in raw if r.get('stone')}
        out = {}
        for r in raw:
            key = (r['account'], known.get((r['account'], r['ref']), r['ref']))
            one = out.setdefault(key, dict.fromkeys(('stone', 'fought', 'helper', 'readyAt', 'claimed', 'items', 'parts')))
            one['stone'] = r.get('stone') or one['stone']
            if r['kind'] == 'fight':
                one.update(fought=r['at'], helper=r['helper'], readyAt=r['readyAt'])
            else:
                one.update(claimed=one['claimed'] or r['at'], items=r['items'], parts=r.get('parts') or one['parts'])
        return sorted(out.values(), key=lambda x: -(x['fought'] or x['claimed']))

    def crafted_uids(self, limit=2000):
        """最近做出来的物品的唯一编号（重启后还认得出哪些是自己做的）。1.0.15 以前没记编号。"""
        uids = []
        try:
            with self.lock, open(self.crafted_path, encoding='utf-8') as f:
                for line in f:
                    try:
                        uid = json.loads(line).get('uid')
                    except ValueError:
                        continue
                    if uid:
                        uids.append(str(uid))
        except OSError:
            pass
        return uids[-limit:]

    def item_counts(self):
        """{物品键: [近24小时掉落, 全部掉落, 近24小时做出, 全部做出]}"""
        day_ago = time.time() * 1000 - 24 * 3600 * 1000
        out = {}

        def add(item_id, n, at, col):
            row = out.setdefault(int(item_id), [0, 0, 0, 0])
            row[col + 1] += n
            if at >= day_ago:
                row[col] += n

        with self.lock:
            for path, col in ((self.path, 0), (self.crafted_path, 2)):
                if not os.path.exists(path):
                    continue
                with open(path, encoding='utf-8') as f:
                    for line in f:
                        try:
                            r = json.loads(line)
                            if col:
                                add(r['itemId'], int(r.get('count') or 1), r['at'], col)
                            elif r.get('kind') == 'box-loot':
                                for p in r.get('produced') or []:
                                    add(p['itemId'], int(p.get('count') or 1), r.get('confirmedAt') or 0, col)
                        except Exception:
                            continue
        return out

    def _produced(self, rows):
        out = []
        for r in rows or []:
            item_id = int(r.get('itemId') or 0)
            count = int(r.get('count') or 0)
            if item_id <= 0 or count <= 0:
                continue
            name, cat, fixed_grade = self.info(item_id)
            out.append({'itemId': item_id, 'name': name, 'category': cat,
                        'grade': r.get('grade') or fixed_grade or '未知', 'count': count})
        return out

    def record(self, pid, p):
        kind = p.get('type')
        if kind not in ('auto_box_open_result', 'auto_box_loot_observed'):
            return
        try:
            with self.lock:
                if self.seen is None:
                    self._load_seen()
                self._record(pid, p)
        except Exception as e:
            self.log('写掉落记录失败：%s' % e)

    def _record(self, pid, p):
        at = int(p.get('confirmedAt') or time.time() * 1000)
        base = {'confirmedAt': at, 'time': local_iso(at), 'pid': pid,
                'boxType': p.get('boxType', -1), 'boxTypeName': p.get('boxTypeName') or '未知宝箱'}
        event_id = str(p.get('eventId') or '')
        if not event_id:
            return
        if p.get('type') == 'auto_box_loot_observed':
            loot_id = event_id
            parent = None
        else:
            if not p.get('success'):
                return
            box = {'eventId': event_id, 'kind': 'box'}
            box.update(base)
            box.update({'mapName': '', 'consumedCount': int(p.get('consumedCount') or 0), 'produced': []})
            self._append(self.path, box)
            if p.get('lootDetection') == 'awaiting-loot-details':
                return
            loot_id = event_id + ':drops'
            parent = event_id
        produced = self._produced(p.get('produced'))
        if not produced:
            return
        loot = {'eventId': loot_id}
        if parent:
            loot['parentEventId'] = parent
        loot['kind'] = 'box-loot'
        loot.update(base)
        loot.update({'mapName': p.get('mapName') or '', 'produced': produced})
        self._append(self.path, loot)
        rare = [{'itemId': r['itemId'], 'grade': r['grade'], 'name': r['name'], 'count': r['count']}
                for r in produced if r['grade'] in RARE_GRADES]
        if rare and self._append(self.rare_path, {
                'eventId': loot_id + ':rare', 'sourceEventId': loot_id, 'kind': 'rare-loot',
                'confirmedAt': at, 'time': base['time'], 'pid': pid,
                'mapName': loot['mapName'], 'produced': rare}):
            self.log('[%d] 珍品掉落：%s' % (pid, '、'.join('%s（%s）x%d' % (r['name'], r['grade'], r['count']) for r in rare)))

    def stats(self):
        """品质概率 = 各品质掉落数量 / 装备材料掉落总数。灵魂石单独统计，宝箱不计入。"""
        now = time.time() * 1000
        day_ago = now - 24 * 3600 * 1000
        grade = {'day': {}, 'all': {}}
        boxes = {'day': {}, 'all': {}}
        rare = {}
        stones = {'day': {}, 'all': {}}
        drops = {'day': 0, 'all': 0}
        with self.lock:
            paths = [self.path] if os.path.exists(self.path) else []
            for path in paths:
                with open(path, encoding='utf-8') as f:
                    for line in f:
                        try:
                            r = json.loads(line)
                        except Exception:
                            continue
                        at = r.get('confirmedAt') or 0
                        windows = ('day', 'all') if at >= day_ago else ('all',)
                        if r.get('kind') == 'box':
                            name = r.get('boxTypeName') or '未知宝箱'
                            for w in windows:
                                boxes[w][name] = boxes[w].get(name, 0) + int(r.get('consumedCount') or 0)
                        elif r.get('kind') == 'box-loot':
                            for p in r.get('produced') or []:
                                p = self._named(p)
                                item_id = str(p.get('itemId') or '')
                                n = int(p.get('count') or 1)
                                if p.get('category') == '其他':
                                    continue  # 宝箱
                                for w in windows:
                                    drops[w] += n
                                if item_id.startswith('19'):  # 灵魂石
                                    name = p.get('name') or item_id
                                    for w in windows:
                                        stones[w][name] = stones[w].get(name, 0) + n
                                    continue
                                g = p.get('grade') or '未知'
                                for w in windows:
                                    grade[w][g] = grade[w].get(g, 0) + n
                                if g in RARE_GRADES:
                                    key = (item_id, g)
                                    row = rare.setdefault(key, {'name': p.get('name') or item_id, 'grade': g,
                                                                'count': 0, 'at': 0, 'map': ''})
                                    row['count'] += n
                                    if at >= row['at']:
                                        row['at'] = at
                                        row['map'] = r.get('mapName') or ''
        return grade, boxes, sorted(rare.values(), key=lambda x: -x['at']), stones, drops


# 游戏内脚本会发很多事件，小管家只显示这些频道的日志
TBHINDEX_ITEMS_URL = 'https://api.tbhindex.com/api/items'
TBHINDEX_HOME = 'https://tbhindex.com/'
FX_URL = 'https://open.er-api.com/v6/latest/BRL'
# TBH Index 网站把美元换成人民币的参数（网站脚本里的 CNY 配置），取不到时用这份
CNY_PROFILE_FALLBACK = {'b': -0.0413, 'tick': 0.01, 'rateAdj': 1.0317}
CNY_MIN = 0.21          # Steam 最低挂单 $0.03，网站按这个人民币下限显示
PRICE_MAX_AGE = 24 * 3600
SCRIPT_URL_RE = re.compile(r'(?:src|href)=["\']([^"\']*/index-[^"\']+\.js)["\']')


def http_get(url, as_json=True, timeout=30):
    """只带通用浏览器头，不带任何账号或个人信息。"""
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0', 'Referer': TBHINDEX_HOME, 'Origin': 'https://tbhindex.com',
        'Accept': 'application/json, text/plain, */*'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = r.read().decode('utf-8', 'replace')
    return json.loads(text) if as_json else text


def usd_number(value):
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else 0.0
    m = re.search(r'\d+(?:\.\d+)?', str(value or '').replace(',', ''))
    return float(m.group(0)) if m else 0.0


class MarketService(threading.Thread):
    """一次请求 TBH Index 拿全部物品的 Steam 市场数据：最低在售价、最高求购价、24 小时成交量。
    换算人民币用网站同一套规则。每小时刷新一次，结果存盘，助手重开后先用存盘的。"""
    REFRESH_SECONDS = 3600
    RETRY_SECONDS = 300

    def __init__(self, log):
        super().__init__(daemon=True)
        self.log = log
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.wanted = False
        self.next_at = 0
        self.version = 0
        self.status = '还没取过价格'
        try:
            self.names = json.load(open(MARKET_PATH, encoding='utf-8'))
        except Exception:
            self.names = {}
        self.data = None
        try:
            cached = json.load(open(PRICE_CACHE_PATH, encoding='utf-8'))
            if cached.get('items') and time.time() - float(cached.get('updatedAt', 0)) < PRICE_MAX_AGE:
                self.data = cached
                self.version = 1
                self.next_at = float(cached['updatedAt']) + self.REFRESH_SECONDS
                self.status = self.summary(cached)
        except Exception:
            pass

    def request(self, force=False):
        self.wanted = True
        if force:
            self.next_at = 0
        self.wake.set()

    def run(self):
        while True:
            self.wake.wait(30)
            self.wake.clear()
            if not self.wanted or time.time() < self.next_at:
                continue
            try:
                self.status = '正在从 TBH Index 读取价格…'
                data = self.fetch()
                with self.lock:
                    self.data = data
                    self.version += 1
                self.next_at = time.time() + self.REFRESH_SECONDS
                self.status = self.summary(data)
                self.log('[交易船] ' + self.status)
                try:
                    tmp = PRICE_CACHE_PATH + '.tmp'
                    with open(tmp, 'w', encoding='utf-8') as f:
                        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
                    os.replace(tmp, PRICE_CACHE_PATH)
                except Exception:
                    pass
            except Exception as e:
                self.next_at = time.time() + self.RETRY_SECONDS
                self.status = '读取价格失败：%s；5 分钟后重试' % (str(e)[:120] or type(e).__name__)
                self.log('[交易船] ' + self.status)

    @staticmethod
    def summary(data):
        items = data.get('items') or {}
        return '价格 %s 更新：%d 种可交易物品有报价，其中 %d 种有人求购（TBH Index / Steam 市场）' % (
            time.strftime('%m-%d %H:%M', time.localtime(float(data.get('updatedAt', 0)))),
            sum(1 for r in items.values() if r.get('s', 0) > 0),
            sum(1 for r in items.values() if r.get('b', 0) > 0))

    def currency_profile(self):
        try:
            html = http_get(TBHINDEX_HOME, as_json=False)
            url = SCRIPT_URL_RE.search(html).group(1)
            if not url.startswith('https://'):
                url = TBHINDEX_HOME + url.lstrip('/')
            m = re.search(r'CNY:\{b:([^,]+),tick:([^,]+),rateAdj:([^}]+)\}', http_get(url, as_json=False))
            b, tick, adj = (float(x) for x in m.groups())
            if tick > 0 and 0.5 < adj < 2 and abs(b) < 5:
                return {'b': b, 'tick': tick, 'rateAdj': adj}
        except Exception:
            pass
        return dict(CNY_PROFILE_FALLBACK)

    def fetch(self):
        payload = http_get(TBHINDEX_ITEMS_URL)
        rows = payload.get('items') if isinstance(payload, dict) else payload
        if not rows:
            raise ValueError('TBH Index 返回的物品列表是空的')
        rates = (http_get(FX_URL).get('rates') or {})
        if not rates.get('USD') or not rates.get('CNY'):
            raise ValueError('汇率接口没给出美元/人民币汇率')
        cny_per_usd = float(rates['CNY']) / float(rates['USD'])
        prof = self.currency_profile()

        def cny(usd):
            if not usd > 0:
                return 0.0
            v = max(CNY_MIN, cny_per_usd * prof['rateAdj'] * usd + prof['b'])
            return round(round(v / prof['tick']) * prof['tick'], 2)

        by_name = {str(r.get('market_hash_name') or ''): r for r in rows if isinstance(r, dict)}
        items = {}
        for key, names in self.names.items():
            row = next((by_name[n] for n in names if n in by_name), None)
            if not row:
                continue
            sell = usd_number(row.get('lowest_sell_order')) or usd_number(row.get('lowest_price'))
            buy = usd_number(row.get('highest_buy_order'))
            items[key] = {'n': row.get('market_hash_name'), 's': cny(sell), 'b': cny(buy),
                          'v': int(usd_number(row.get('volume'))), 'su': sell, 'bu': buy,
                          't': str(row.get('orderbook_updated_at') or row.get('price_updated_at') or '')}
        if not items:
            raise ValueError('TBH Index 的物品名和游戏物品一个都没对上')
        return {'updatedAt': int(time.time()), 'cnyPerUsd': cny_per_usd, 'profile': prof, 'items': items}

    def payload(self, basis):
        """给游戏内脚本 litesetmarket 的数据；超过 24 小时的旧数据不给。"""
        with self.lock:
            data = self.data
        if not data or time.time() - float(data.get('updatedAt', 0)) > PRICE_MAX_AGE:
            return None
        items, values = {}, {}   # values：在售价和求购价里高的那个，没人求购的也有
        for key, r in data['items'].items():
            values[key] = max(r['s'], r['b'])
            price = r['s'] if basis == 'sell' else r['b']
            if not price > 0:
                continue
            items[key] = {'resolved': True, 'priceCny': price, 'marketName': r['n'],
                          'priceSource': 'tbhindex-lowest-listing' if basis == 'sell' else 'tbhindex-highest-buy',
                          'quoteUpdatedAt': r['t'], 'rawPrice': r['su'] if basis == 'sell' else r['bu'],
                          'rawCurrency': 'USD', 'updatedAt': data['updatedAt'],
                          'buyCny': r['b'], 'sellCny': r['s'], 'volume': r['v']}
        return json.dumps({'updatedAt': data['updatedAt'], 'replaceCache': True, 'currency': 'CNY',
                           'priceModel': 'tbhlite-tbhindex-%s' % basis, 'cnyPerUsd': data.get('cnyPerUsd', 0),
                           'items': items, 'values': values}, ensure_ascii=False, separators=(',', ':'))


class TradeState:
    """游戏说“不能卖”的物品（永久跳过）和“某时间前禁售”的物品，存盘，重启后继续跳过。
    第一次运行时从原版助手的设置里接过来。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.locked, self.deferred = [], []
        try:
            d = json.load(open(TRADE_STATE_PATH, encoding='utf-8'))
            self.locked, self.deferred = list(d.get('lockedUids') or []), list(d.get('deferredItems') or [])
        except Exception:
            for p in (os.path.join(APP_DIR, 'auto_synthesis_config.json'),
                      os.path.join(os.path.dirname(APP_DIR), 'auto_synthesis_config.json')):
                try:
                    old = json.load(open(p, encoding='utf-8'))
                except Exception:
                    continue
                self.locked = [str(u) for u in old.get('tradeShipLockedUids') or []]
                self.deferred = list(old.get('tradeShipDeferredItems') or [])
                break

    def snapshot(self):
        now = time.time() * 1000
        with self.lock:
            self.deferred = [r for r in self.deferred if float(r.get('availableAt') or 0) > now]
            return {'lockedUids': list(self.locked), 'deferredItems': list(self.deferred)}

    def _save(self):
        try:
            tmp = TRADE_STATE_PATH + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'lockedUids': self.locked, 'deferredItems': self.deferred}, f, ensure_ascii=False, indent=1)
            os.replace(tmp, TRADE_STATE_PATH)
        except Exception:
            pass

    def clear_locked(self):
        with self.lock:
            n = len(self.locked)
            self.locked = []
            self._save()
        return n

    def on_event(self, kind, p):
        uid = str(p.get('uid') or '')
        if not uid:
            return
        with self.lock:
            if kind == 'auto_trade_ship_locked':
                if uid in self.locked:
                    return
                self.locked.append(uid)
            elif kind == 'auto_trade_ship_deferred':
                self.deferred = [r for r in self.deferred
                                 if not (str(r.get('uid')) == uid and r.get('accountKey') == p.get('accountKey'))]
                self.deferred.append({k: p.get(k) for k in ('accountKey', 'uid', 'availableAt', 'itemKey', 'observedAt')})
            else:
                return
            self._save()


LOG_CHANNELS = ('[自动合成]', '[自动存仓]', '[自动腐蚀]', '[自动开箱]', '[自动地图]', '[自动周期]', '[自动交易船]', '[自动制作]', '[公会祭坛]', '[自动打Boss]', '[Boss换装]')
LOG_KEYWORDS = ('合成', '存仓', '腐蚀', '开箱', '失败', '错误', '不可用', '等待游戏登录')
SYNTH_PAUSE_RESTART_SECONDS = 600
CUBE_NOT_READY_SECONDS = 60   # 刚登录时魔方还没加载好，隔 1 分钟再接；5 次还不行就按 10 分钟一次
# 服务器错误提示：没有确认按钮的（游戏已停住）等 60 秒，有按钮但点了还在的等 120 秒，然后重启游戏
POPUP_FROZEN_RESTART_SECONDS = 60
POPUP_ANY_RESTART_SECONDS = 120
# 已经接不上服务器的提示（带“前往 Steam 公告”那种）：点确认也接不上，等这么久就重启
POPUP_FATAL_RESTART_SECONDS = 15
# 有宝箱却这么久一个都没开成，当作游戏卡住
BOX_STALL_RESTART_SECONDS = 20 * 60
# 游戏窗口连续这么久“未响应”，就直接结束它再重开（关窗口的消息它也收不到）
HANG_RESTART_SECONDS = 120
# 游戏弹了崩溃框（Fatal error）：不会自己好，等这么久就结束它
FATAL_BOX_RESTART_SECONDS = 15
# 刚打开的游戏要等主窗口出来这么久再接入；太早接入会撞上游戏自己的初始化，直接崩（2026-12-26 15:18）
ATTACH_AFTER_WINDOW_SECONDS = 5
# 一直看不到主窗口时，等这么久也接入
ATTACH_WITHOUT_WINDOW_SECONDS = 60
# 自动重启时，先正常关窗口让游戏自己存档退出；这么久还没退才强制结束
CLOSE_WAIT_SECONDS = 20
# 游戏退出后这么久还没看到云存档传完，就提示一次（不重开，继续等）
SYNC_NOTICE_SECONDS = 120
SYNC_NOTICES = {  # 没传完的原因，接下来会怎样
    'failed': ('云存档上传失败', '3 分钟内没恢复，助手会重启 Steam 让它补传；传成功后会自动打开。'),
    'syncing': ('云存档还在上传', '传完后会自动打开。'),
    'none': ('没看到 Steam 开始上传云存档', '请看一下 Steam 里这个游戏的云状态，传完后会自动打开。'),
    'unknown': ('读不到 Steam 的云同步日志', '请在 Steam 里确认云状态正常后，手动打开游戏。'),
}
# 上传失败、或一直卡在上传，这么久还没好就重启 Steam：它重新登录后会比对存档，把没传完的补上。
# 上传中途出错但没掉线时，Steam 自己不会重试，只弹窗等人点（2026-12-15 15:36）
UPLOAD_RETRY_SECONDS = {'failed': 180, 'syncing': 600}
UPLOAD_RETRY_MAX = 3
# 这段时间内最多自动重启几次，超过就停手等人看
RESTART_WINDOW_SECONDS = 2 * 3600
RESTART_MAX_IN_WINDOW = 3


class Instance:
    def __init__(self, pid, log, js_source, history, trade_state=None, loadouts=None, members=None):
        self.pid = pid
        self.log = log
        self.history = history
        self.trade_state = trade_state
        self.loadouts = loadouts
        self.members = members
        self.altar_refs = set()   # 已经写过日志的领奖
        self.market_key = None
        self.last_trade_text = ''
        self.session = frida.attach(pid)
        self.detached = False
        self.session.on('detached', self._on_detached)
        self.script = self.session.create_script(js_source)
        self.script.on('message', self._on_message)
        self.script.set_log_handler(lambda level, text: None)
        self.script.load()
        self.api = self.script.exports_sync
        self.started = False
        self.next_start_at = 0
        self.last_repair = time.time()
        self.synth_paused_since = 0
        self.cube_retries = 0
        self.started_at = 0
        self.attached_at = time.time()
        self.last_box_ok = 0
        self.popup_errors = 0

    def _on_detached(self, reason, *_):
        self.detached = True
        self.log('进程 %d 已断开：%s' % (self.pid, reason))

    def _item_text(self, rows):
        items = getattr(self.history, 'items', {}) or {}
        names = []
        for row in rows or []:
            name, _, grade = items.get(str(row.get('itemKey')), ['物品 %s' % row.get('itemKey'), '', ''])
            grade = row.get('grade') or grade
            count = int(row.get('count') or 1)
            names.append(('%s（%s）' % (name, grade) if grade else name) + (' ×%d' % count if count > 1 else ''))
        return '、'.join(names)

    def _on_message(self, message, data):
        if message.get('type') == 'error':
            self.log('进程 %d 脚本错误：%s' % (self.pid, message.get('description')))
            return
        payload = message.get('payload') or {}
        if not isinstance(payload, dict):
            return
        kind = payload.get('type')
        if kind == 'auto_box_open_result':
            self.last_box_ok = time.time()
        if kind in ('auto_box_open_result', 'auto_box_loot_observed'):
            self.history.record(self.pid, payload)
            return
        text = payload.get('text')
        if text and 'BlockedItem' in text:
            text = text.replace('商品暂不可出售，已加入助手锁定名单', '游戏拒绝放上交易船（BlockedItem，多半是游戏里锁定了），已记入跳过名单')
            text = text.replace('Toast_FailTradeInsert_BlockedItem', '物品被锁定（BlockedItem）')
        if kind in ('auto_trade_ship_locked', 'auto_trade_ship_deferred'):
            if self.trade_state:
                self.trade_state.on_event(kind, payload)
            if text:
                self.log('[%d] %s' % (self.pid, text))
            return
        if kind == 'auto_trade_ship_completed':
            self.log('[%d] [自动交易船] 已放上交易船：%s，参考价 ¥%.2f（冷却结束后进 Steam 库存）' % (
                self.pid, payload.get('marketName') or ('物品编号 %s' % payload.get('itemKey')),
                float(payload.get('priceCny') or 0)))
            return
        if kind == 'lite_loadout_boss':
            if self.loadouts:
                self.loadouts.put((self.pid, payload['account'], payload['boss'], payload['back']))
            return
        if kind == 'lite_craft_done':
            if payload.get('made'):
                self.history.record_crafted(self.pid, payload['made'])
            self.log('[%d] [自动制作] 做出：%s' % (self.pid, self._item_text(payload.get('made')) or '（扫描里没看到新物品）'))
            return
        if kind == 'lite_altar_reward':
            self.altar_refs.add(payload.get('ref'))
            self.history.record_guild('reward', payload)
            self.log('[%d] [公会祭坛] %s，领到：%s。' % (self.pid, text, self._item_text(payload.get('made'))))
            return
        if kind == 'lite_altar_detail':
            self.history.record_guild('detail', payload)
            said = [] if payload.get('ref') in self.altar_refs else ['领到：%s' % self._item_text(payload.get('made'))]
            if payload.get('parts'):
                said.append('其中%s' % altar_parts_text(payload['parts']) +
                            ('' if payload.get('helped') else '，没有助战奖励（这个 Boss 没人用你的英雄助战）'))
            if said:
                self.log('[%d] [公会祭坛] %s的奖励，%s。' % (self.pid, payload.get('name'), '；'.join(said)))
            return
        if kind == 'lite_altar_fight':
            self.history.record_guild('fight', payload)
            return
        if kind == 'lite_altar_members':
            if self.members:
                self.members.put(payload)
            return
        if kind == 'auto_synthesis_log' and text and text.startswith('[自动交易船]'):
            # 交易船每轮都会报一次状态，同一句话不重复刷屏
            if text != self.last_trade_text:
                self.last_trade_text = text
                self.log('[%d] %s' % (self.pid, text))
            return
        if kind == 'auto_synthesis_log' and text:
            if text.startswith(LOG_CHANNELS) or any(k in text for k in LOG_KEYWORDS):
                self.log('[%d] %s' % (self.pid, text))

    def start(self, cfg):
        state = self.trade_state.snapshot() if self.trade_state else None
        result = self.api.start(json.dumps(runtime_config(cfg, state, self.history.crafted_uids()), ensure_ascii=False))
        self.market_key = None
        self.started = str(result).startswith('已启动')
        self.started_at = time.time()
        self.log('[%d] 启动：%s' % (self.pid, result))
        return self.started

    def stop(self):
        try:
            self.api.stop()
        except Exception:
            pass
        self.started = False

    def close(self):
        try:
            self.stop()
            self.script.unload()
        except Exception:
            pass
        try:
            self.session.detach()
        except Exception:
            pass


class Controller(threading.Thread):
    """所有 frida 调用都在这个后台线程里做，界面不卡。"""

    def __init__(self, log, cfg, history, market, trade_state):
        super().__init__(daemon=True)
        self.log = log
        self.cfg = cfg
        self.history = history
        self.market = market
        self.trade_state = trade_state
        self.trade_view = {}
        self.trade_view_at = 0
        self.cmds = queue.Queue()
        self.loadouts = queue.Queue()   # 游戏里读到的 Boss 套，界面线程存进设置
        self.members = queue.Queue()    # 游戏里读到的公会成员，同上
        self.instances = {}
        self.enabled = False
        self.js_source = open(JS_PATH, encoding='utf-8').read()
        self.status_snapshot = {}
        self.status_at = 0
        self.item_view = {}
        self.failed_pids = {}
        self.new_pids = {}   # 还没接入的游戏进程：{pid: [第一次看到的时间, 窗口出来的时间]}
        self.restart_times = []
        self.restart_pending = None
        self.restart_gave_up = False
        self.hung_since = {}
        self.hung_checked = 0

    def run(self):
        threading.Thread(target=self.hang_loop, daemon=True).start()
        last_scan = 0
        while True:
            try:
                cmd = self.cmds.get(timeout=1.0)
            except queue.Empty:
                cmd = None
            try:
                if cmd:
                    self.handle(cmd)
                now = time.time()
                if now - last_scan >= 5:
                    last_scan = now
                    self.tick(now)
            except Exception:
                self.log('后台错误：' + traceback.format_exc().splitlines()[-1])

    def handle(self, cmd):
        kind, arg = cmd
        if kind in ('start', 'apply'):
            self.cfg = arg
            if kind == 'start':
                self.enabled = True
                self.restart_gave_up = False
            if self.enabled:
                for inst in self.instances.values():
                    inst.next_start_at = 0
                    inst.started = False
                self.tick(time.time())
        elif kind == 'hung':
            if self.enabled and not self.restart_pending:
                if arg['inst']:
                    self.drop(arg['inst'])
                self.begin_restart(arg['pid'], arg['watch'], arg['old_pids'], time.time())
        elif kind == 'stop':
            self.enabled = False
            if self.restart_pending:
                self.restart_pending = None
                self.log('[自动周期] 已取消等待，助手不会再自动打开游戏。')
            for inst in self.instances.values():
                inst.stop()
            self.log('已停止全部自动任务。')
        elif kind == 'tradeview':
            view = {}
            for pid, inst in self.instances.items():
                try:
                    self.push_market(inst)
                    view[pid] = json.loads(inst.api.litetradeview())
                except Exception as e:
                    view[pid] = {'error': str(e)}
            self.trade_view = view
            self.trade_view_at = time.time()
        elif kind == 'itemcounts':
            view = {}
            for pid, inst in self.instances.items():
                try:
                    view[pid] = {int(k): n for k, n in json.loads(inst.api.liteitemcounts()).items()}
                except Exception as e:
                    self.log('[%d] 读取物品数量失败：%s' % (pid, e))
            self.item_view = view
        elif kind == 'loadout':
            if not self.instances:
                self.log('[Boss换装] 没连上游戏。先点“开始”。')
            for pid, inst in self.instances.items():
                try:
                    said = inst.api.liteloadout(arg)
                except Exception as e:
                    said = '出错：%s' % e
                if said:
                    self.log('[%d] [Boss换装] 没做：%s' % (pid, said))
        elif kind == 'altarmembers':
            for pid, inst in self.instances.items():
                try:
                    got = json.loads(inst.api.litealtarmembers() or '{}')
                except Exception as e:
                    self.log('[%d] 读取公会成员失败：%s' % (pid, e))
                    continue
                if got.get('rows'):
                    self.members.put(got)
        elif kind == 'refresh_prices':
            self.market.request(force=True)
        elif kind == 'quit':
            for inst in self.instances.values():
                inst.close()
            self.instances.clear()

    def steam_running(self):
        return any(p.name.lower() == 'steam.exe' for p in frida.get_local_device().enumerate_processes())

    def game_pids(self):
        try:
            procs = frida.get_local_device().enumerate_processes()
        except Exception:
            return set()
        return {p.pid for p in procs if p.name.lower() == GAME_EXE}

    def ready_to_attach(self, pid, now):
        """游戏刚打开时先等它把主窗口开出来，再接入。"""
        seen = self.new_pids.setdefault(pid, [now, None])
        if steam_cloud.fatal_box(pid):
            return False
        if seen[1] is None and steam_cloud.game_window_open(pid):
            seen[1] = now
        if seen[1] is not None:
            return now - seen[1] >= ATTACH_AFTER_WINDOW_SECONDS
        return now - seen[0] >= ATTACH_WITHOUT_WINDOW_SECONDS

    def tick(self, now):
        pids = self.game_pids()
        self.new_pids = {pid: seen for pid, seen in self.new_pids.items() if pid in pids}
        for pid in list(self.instances):
            inst = self.instances[pid]
            if inst.detached or pid not in pids:
                inst.close()
                del self.instances[pid]
        if not self.enabled:
            self.refresh_status()
            return
        closing = self.restart_pending['pid'] if self.restart_pending else None
        for pid in pids:
            if pid == closing or pid in self.instances or now < self.failed_pids.get(pid, 0):
                continue
            if not self.ready_to_attach(pid, now):
                continue
            try:
                self.instances[pid] = Instance(pid, self.log, self.js_source, self.history, self.trade_state, self.loadouts, self.members)
                self.new_pids.pop(pid, None)
                self.log('已连接游戏进程 %d' % pid)
            except Exception as e:
                self.failed_pids[pid] = now + 30
                self.log('连接进程 %d 失败（30 秒后重试）：%s' % (pid, e))
        for inst in self.instances.values():
            try:
                if not inst.started and now >= inst.next_start_at:
                    inst.next_start_at = now + 15
                    inst.start(self.cfg)
                elif inst.started and now - inst.last_repair >= 60:
                    inst.last_repair = now
                    inst.api.repairautomation()
                    if self.cfg.get('autoOpenBoxes'):
                        inst.api.repairboxpump()
                self.recover_synthesis(inst, now)
                self.push_market(inst)
            except Exception as e:
                inst.started = False
                inst.next_start_at = now + 15
                self.log('[%d] 启动失败：%s' % (inst.pid, e))
        self.refresh_status()
        self.watchdog(now)

    def watchdog(self, now):
        """游戏卡住时自动恢复：服务器错误提示能点确认就点；点不掉、或游戏已经停住、
        或有宝箱 20 分钟没开成，就关掉游戏（窗口无响应见 check_hang），等云存档传完再通过 Steam 打开，重新登录后数据和服务器对齐。"""
        self.restart_progress(now)
        if not self.cfg.get('autoRecoverGame', True):
            return
        for pid, inst in list(self.instances.items()):
            reason = None
            # 没登录进去时也会弹（比如重开后网还没好），所以不等自动任务启动就检查
            try:
                pop = json.loads(inst.api.liteserverpopup(True))
            except Exception as e:
                pop = {'error': str(e)}
            # 偶尔一次读失败不算；连着读不到多半是游戏更新了，要说出来，不能悄悄失效
            inst.popup_errors = inst.popup_errors + 1 if pop.get('error') and not inst.detached else 0
            if inst.popup_errors == 6:
                self.log('[%d] [自动周期] 读不到游戏的报错弹窗，弹窗卡住时不会自动重启：%s' % (pid, pop['error']))
            if pop.get('active'):
                age = int(pop.get('ageMs') or 0) // 1000
                limit = (POPUP_FATAL_RESTART_SECONDS if pop.get('fatal') else
                         POPUP_ANY_RESTART_SECONDS if pop.get('visibleButton') else POPUP_FROZEN_RESTART_SECONDS)
                if age >= limit:
                    reason = '服务器错误提示 %d 秒没关掉（%s）' % (age, pop.get('text') or '读不到文字')
            if not reason and not inst.started:
                continue
            snap = self.status_snapshot.get(pid) or {}
            box = snap.get('box') or {}
            boxes = int(box.get('boxes') or 0)
            if not reason and self.cfg.get('autoOpenBoxes') and boxes > 0:
                cap = snap.get('backpackCapacity') or 0
                full = cap and (snap.get('backpack') or 0) >= cap
                idle = now - max(inst.last_box_ok, inst.attached_at)
                last = str(box.get('last') or '')
                if (not full and '背包已满' not in last and not last.startswith('box-open-disabled')
                        and idle >= BOX_STALL_RESTART_SECONDS):
                    reason = '有 %d 个宝箱，%d 分钟一个都没开成（%s）' % (boxes, idle // 60, box.get('last') or '')
            if reason:
                self.restart_game(inst, reason, now)

    def hang_loop(self):
        while True:
            time.sleep(5)
            try:
                self.check_hang(time.time())
            except Exception as e:
                self.log('检查游戏是否无响应时出错：%s' % e)

    def check_hang(self, now):
        """游戏窗口一直“未响应”就结束它。单独一个线程：游戏卡死时后台线程可能正等着游戏内脚本
        回话，也一起卡住；游戏进程结束后它才会醒，再去等云存档、重开游戏。"""
        if now - self.hung_checked > 30:
            self.hung_since.clear()   # 电脑刚睡醒，之前的时间不算
        self.hung_checked = now
        if not self.enabled or self.restart_pending or not self.cfg.get('autoRecoverGame', True):
            self.hung_since.clear()
            return
        games = dict.fromkeys(list(self.new_pids))   # 还没接入的也要看：可能一打开就崩了
        games.update(self.instances)
        for pid, inst in games.items():
            if inst and inst.detached:
                self.hung_since.pop(pid, None)
                continue
            box = steam_cloud.fatal_box(pid)
            if not box and not (inst and inst.started and steam_cloud.window_hung(pid)):
                self.hung_since.pop(pid, None)
                continue
            seconds = int(now - self.hung_since.setdefault(pid, now))
            if seconds < (FATAL_BOX_RESTART_SECONDS if box else HANG_RESTART_SECONDS):
                continue
            self.hung_since.pop(pid)
            reason = '游戏自己崩了（%s）' % box if box else '游戏窗口 %d 秒没有响应' % seconds
            if not self.restart_allowed(pid, reason, now):
                continue
            self.cmds.put(('hung', {'pid': pid, 'inst': inst, 'watch': steam_cloud.CloudWatch(STEAM_APP_ID),
                                    'old_pids': self.game_pids() | {pid}}))
            self.kill_game(pid, reason)

    def restart_allowed(self, pid, reason, now):
        recent = [t for t in self.restart_times if now - t < RESTART_WINDOW_SECONDS]
        if len(recent) >= RESTART_MAX_IN_WINDOW:
            if not self.restart_gave_up:
                self.restart_gave_up = True
                self.log('[%d] [自动周期] %s。%d 小时内已经自动重启 %d 次还没好，不再重启，请人工看一下游戏。' % (
                    pid, reason, RESTART_WINDOW_SECONDS // 3600, len(recent)))
            return False
        self.restart_times = recent + [now]
        return True

    def restart_game(self, inst, reason, now):
        pid = inst.pid
        if not self.restart_allowed(pid, reason, now):
            return
        self.log('[%d] [自动周期] %s，先关掉游戏，等云存档传完再重新打开。' % (pid, reason))
        # 日志要从关游戏之前开始看，才不会漏掉退出时的那次上传
        watch = steam_cloud.CloudWatch(STEAM_APP_ID)
        old_pids = self.game_pids() | {pid}
        self.drop(inst)
        try:
            steam_cloud.close_windows(pid)
        except Exception as e:
            self.log('[%d] 正常关闭游戏失败：%s' % (pid, e))
        self.begin_restart(pid, watch, old_pids, now)

    def drop(self, inst):
        inst.close()
        self.instances.pop(inst.pid, None)

    def begin_restart(self, pid, watch, old_pids, now):
        self.restart_pending = {'pid': pid, 'old_pids': old_pids, 'watch': watch, 'kill_at': now + CLOSE_WAIT_SECONDS,
                                'exited_at': None, 'noticed': False, 'synced': False, 'launch_at': 0, 'tries': 0,
                                'state': None, 'state_at': now, 'steam_closing': False, 'steam_tries': 0, 'steam_note': False}

    def restart_progress(self, now):
        """关游戏 → 等云存档传完 → 通过 Steam 打开。没确认传完就一直不开，免得用旧存档盖掉新的。"""
        rp = self.restart_pending
        if not rp:
            return
        pids = self.game_pids()
        if pids - rp['old_pids']:
            self.log('[自动周期] 游戏已重新打开，登录后助手会自动接上。')
            self.restart_pending = None
            return
        if rp['pid'] in pids:
            if now >= rp['kill_at']:
                self.kill_game(rp['pid'])
            return
        if not rp['synced']:
            if rp['exited_at'] is None:
                rp['exited_at'] = now
                self.log('[自动周期] 游戏已退出，正在等 Steam 传完云存档。')
            state = rp['watch'].state()
            if state != 'ok':
                if not rp['noticed'] and (state in ('failed', 'unknown') or now - rp['exited_at'] >= SYNC_NOTICE_SECONDS):
                    rp['noticed'] = True
                    self.log('[自动周期] %s，所以没有重开游戏。%s' % SYNC_NOTICES[state])
                self.retry_upload(rp, state, now)
                return
            rp['synced'] = True
            self.log('[自动周期] 云存档已传完。')
        if now < rp['launch_at']:
            return
        if rp['tries'] >= 3:
            self.log('[自动周期] 通过 Steam 打开游戏 3 次都没起来，请手动打开游戏。')
            self.restart_pending = None
            return
        rp['tries'] += 1
        rp['launch_at'] = now + 180
        try:
            os.startfile('steam://rungameid/' + STEAM_APP_ID)
            self.log('[自动周期] 通过 Steam 打开游戏（第 %d 次）。' % rp['tries'])
        except Exception as e:
            self.log('[自动周期] 通过 Steam 打开游戏失败：%s' % e)

    def retry_upload(self, rp, state, now):
        """云存档没传成又没自己恢复时，正常重启 Steam 让它补传。不强杀 Steam，有别的游戏在跑就不动。"""
        try:
            if rp['steam_closing']:
                if not self.steam_running():
                    rp['steam_closing'] = False
                    rp['state_at'] = now
                    steam_cloud.run_steam('-silent')
                    self.log('[自动周期] 已重新打开 Steam，等它登录后补传云存档。')
                return
            if state != rp['state']:
                rp['state'], rp['state_at'] = state, now
            wait = UPLOAD_RETRY_SECONDS.get(state)
            if wait is None or now - rp['state_at'] < wait:
                return
            if rp['steam_tries'] >= UPLOAD_RETRY_MAX:
                if rp['steam_tries'] == UPLOAD_RETRY_MAX:
                    rp['steam_tries'] += 1
                    self.log('[自动周期] 重启 Steam %d 次云存档还是没传完，请检查网络或在 Steam 里点重试；传完后会自动打开游戏。' % UPLOAD_RETRY_MAX)
                return
            if steam_cloud.running_app() not in (0, int(STEAM_APP_ID)):
                if not rp['steam_note']:
                    rp['steam_note'] = True
                    self.log('[自动周期] 有别的 Steam 游戏在运行，先不重启 Steam；它退出后再补传。')
                return
            rp['steam_tries'] += 1
            rp['state_at'] = now
            self.log('[自动周期] 云存档一直没传成，重启 Steam 让它补传（第 %d 次）。' % rp['steam_tries'])
            if self.steam_running():
                steam_cloud.run_steam('-shutdown')
            rp['steam_closing'] = True   # 下一轮看到 Steam 退干净了再打开
        except Exception as e:
            self.log('[自动周期] 重启 Steam 失败：%s' % e)

    def kill_game(self, pid, why='游戏没有自己退出'):
        self.log('[%d] [自动周期] %s，强制结束。' % (pid, why))
        try:
            subprocess.run(['taskkill', '/PID', str(pid), '/F'], capture_output=True,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000), check=False)
        except Exception as e:
            self.log('[%d] 结束游戏进程失败：%s' % (pid, e))

    def push_market(self, inst):
        """价格有更新、或者换了价格依据，就把数据推给游戏内脚本。交易船开着、或要保护能卖的物品时才去网上取价格。"""
        if needs_prices(self.cfg) and self.enabled:
            self.market.request()
        if not inst.started:
            return
        basis = self.cfg.get('tradePriceBasis', 'sell')
        key = (self.market.version, basis)
        if not self.market.version or inst.market_key == key:
            return
        payload = self.market.payload(basis)
        if not payload:
            return
        res = json.loads(inst.api.litesetmarket(payload))
        inst.market_key = key
        if needs_prices(self.cfg):
            self.log('[%d] [自动交易船] 价格已同步：%s 种物品有%s；符合上船条件、合成和腐蚀不碰的有 %s 种。' % (
                inst.pid, res.get('itemCount', 0), dict(PRICE_BASIS).get(basis, ''), res.get('protectedKeys', 0)))

    def recover_synthesis(self, inst, now):
        """合成出错时游戏内脚本会停掉合成防止重复提交。等 10 分钟、队列空了再重启一次，
        这时上一批要么已经被游戏确认、要么确实没提交，不会重复。
        刚登录时魔方还没加载好，合成和腐蚀都会被关掉，什么也没提交过，隔 1 分钟就再接一次。"""
        synth, corrode = bool(self.cfg.get('mainEnabled')), bool(self.cfg.get('autoCorrosion'))
        if not inst.started or not (synth or corrode):
            inst.synth_paused_since = 0
            return
        if self.status_at <= inst.started_at:
            return   # 状态还是启动之前读的，不算数
        snap = self.status_snapshot.get(inst.pid) or {}
        syn, cor = snap.get('synthesis') or {}, snap.get('corrosion') or {}
        if not syn:
            return
        if not ((synth and not (syn.get('enabled') and syn.get('mode') == 'native')) or
                (corrode and cor.get('enabled') is False)):
            inst.synth_paused_since = inst.cube_retries = 0
            return
        reason = syn.get('paused')
        wait = SYNTH_PAUSE_RESTART_SECONDS if reason or inst.cube_retries >= 5 else CUBE_NOT_READY_SECONDS
        if not inst.synth_paused_since:
            inst.synth_paused_since = now
            self.log('[%d] %s；%d 分钟后自动重试。' % (inst.pid, '合成已暂停：%s' % reason if reason else
                                              '魔方还没加载好，合成和腐蚀先停着', wait // 60))
            return
        if now - inst.synth_paused_since >= wait and not snap.get('queue'):
            inst.synth_paused_since = 0
            if not reason:
                inst.cube_retries += 1
            self.log('[%d] 重新启动自动任务以恢复合成。' % inst.pid)
            inst.start(self.cfg)

    def refresh_status(self):
        snap = {}
        for pid, inst in self.instances.items():
            try:
                snap[pid] = json.loads(inst.api.litestatus())
            except Exception as e:
                snap[pid] = {'error': str(e)}
        self.status_snapshot = snap
        self.status_at = time.time()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('%s v%s' % (APP_NAME, VERSION))
        self.geometry('860x880')
        ico = os.path.join(RES_DIR, 'app.ico')
        if os.path.exists(ico):
            try:
                self.iconbitmap(ico)
            except Exception:
                pass
        self.cfg = load_config()
        self.logger = Logger()
        self.history = History(self.logger)
        self.vars = {}
        self.market = MarketService(self.logger)
        self.market.start()
        self.trade_state = TradeState()
        self.updater = updater.Updater(VERSION, os.path.abspath(sys.executable) if FROZEN else '', self.logger)
        self.reopen = None   # 更新完要重开：带什么参数
        self.build()
        self.ctl = Controller(self.logger, self.cfg, self.history, self.market, self.trade_state)
        self.ctl.start()
        self.logger('掉落记录：' + self.history.path)
        if self.cfg.get('autoStart') or '--start' in sys.argv[1:]:   # --start：这一次打开就开始，不改设置
            self.on_start()
        for key, v in self.vars.items():
            if key in ('autoCorrosion', 'mainEnabled') or key.startswith(('rule_', 'cat_')):
                v.trace_add('write', lambda *a: self.update_synth_hint())
        for box in list(self.grade_boxes.values()) + list(self.synth_grade_boxes.values()) + [self.synth_level_box]:
            box.bind('<<ComboboxSelected>>', lambda e: self.update_synth_hint())
        self.update_synth_hint()
        self.protocol('WM_DELETE_WINDOW', self.on_close)
        self.tray = tray.Tray('%s v%s' % (APP_NAME, VERSION), ico)
        self.bind('<Unmap>', self.on_minimize)
        self.after(200, self.pump_tray)
        self.after(300, self.pump)

    # ---------- 界面 ----------
    def var(self, key, kind, value):
        v = {'bool': tk.BooleanVar, 'int': tk.IntVar, 'float': tk.DoubleVar}[kind](value=value)
        self.vars[key] = v
        return v

    def spin(self, parent, key, lo, hi, width=6):
        return ttk.Spinbox(parent, from_=lo, to=hi, width=width, textvariable=self.var(key, 'int', self.cfg[key]))

    def fspin(self, parent, key, lo, hi, width=7):
        return ttk.Spinbox(parent, from_=lo, to=hi, increment=0.1, format='%.2f', width=width,
                           textvariable=self.var(key, 'float', float(self.cfg[key])))

    def check(self, parent, key, text):
        return ttk.Checkbutton(parent, text=text, variable=self.var(key, 'bool', self.cfg[key]))

    def build(self):
        pad = {'padx': 6, 'pady': 3}
        top = ttk.Frame(self)
        top.pack(fill='x', **pad)
        ttk.Button(top, text='开始', command=self.on_start).pack(side='left')
        ttk.Button(top, text='停止', command=self.on_stop).pack(side='left', padx=6)
        ttk.Button(top, text='保存并应用设置', command=self.on_apply).pack(side='left')
        self.check(top, 'autoStart', '打开就自动开始').pack(side='left', padx=(12, 6))
        self.check(top, 'minimizeToTray', '最小化到托盘').pack(side='left', padx=(0, 12))
        ttk.Label(top, text='扫描额外随机等待 0～').pack(side='left')
        self.spin(top, 'scanJitterSeconds', 0, 10, 3).pack(side='left')
        ttk.Label(top, text='秒').pack(side='left')
        self.state_label = ttk.Label(top, text='未开始')
        self.state_label.pack(side='right')

        foot = ttk.Frame(self)
        foot.pack(side='bottom', fill='x', padx=8, pady=(0, 4))
        ttk.Label(foot, text='%s｜第三方工具，有封号风险' % CREDIT, foreground='#666666').pack(side='left')
        self.update_button = ttk.Button(foot, command=self.on_update)   # 有新版才放出来

        nb = ttk.Notebook(self)
        nb.pack(fill='both', expand=True, **pad)
        # 状态和日志单独一页：以前和设置放在一起，设置一多日志就被挤没了
        status = ttk.Frame(nb)
        main = ttk.Frame(nb)
        stats = ttk.Frame(nb)
        trade = ttk.Frame(nb)
        nb.add(status, text='状态与日志')
        nb.add(main, text='设置')
        nb.add(stats, text='掉落统计')
        nb.add(trade, text='交易船')
        stones = ttk.Frame(nb)
        nb.add(stones, text='灵魂石')
        guild = ttk.Frame(nb)
        nb.add(guild, text='公会祭坛')
        self.nb = nb
        nb.bind('<<NotebookTabChanged>>', self.on_tab)
        self.on_show = {str(stats): self.refresh_stats, str(trade): self.refresh_trade_view, str(stones): self.refresh_stones,
                        str(guild): self.refresh_guild}
        self.build_status(status, pad)
        self.build_main(main, pad)
        self.build_stats(stats, pad)
        self.build_trade(trade, pad)
        self.build_stones(stones, pad)
        self.build_guild(guild, pad)

    def on_tab(self, _event=None):
        self.on_show.get(self.nb.select(), lambda: None)()

    def build_main(self, root, pad):
        syn = ttk.LabelFrame(root, text='自动合成（9 件同品级合 1 件）')
        syn.pack(fill='x', **pad)
        self.check(syn, 'mainEnabled', '启用').grid(row=0, column=0, sticky='w', **pad)
        level = ttk.Frame(syn)
        level.grid(row=0, column=1, columnspan=5, sticky='w', **pad)
        ttk.Label(level, text='物品等级').pack(side='left')
        self.synth_level_box = ttk.Combobox(level, values=[m[0] for m in SYNTH_LEVEL_MODES], state='readonly', width=26)
        self.synth_level_box.current(synth_level_mode(self.cfg))
        self.synth_level_box.pack(side='left', padx=6)
        self.synth_grade_boxes = {}
        for i, (key, name) in enumerate(SYNTH_CATEGORIES):
            ttk.Checkbutton(syn, text=name + ' 最高合到', variable=self.var(
                'cat_' + key, 'bool', bool(self.cfg['categories'].get(key, True)))).grid(row=1, column=i * 2, sticky='w', **pad)
            box = ttk.Combobox(syn, values=GRADES[:9], state='readonly', width=6)
            box.current(max(0, min(8, int(self.cfg['maxGrades'].get(key, 8)))))
            box.grid(row=1, column=i * 2 + 1, sticky='w', **pad)
            self.synth_grade_boxes[key] = box
        self.check(syn, 'synthSkipInscription', '铭刻材料（各品级铭文卷轴）不参与合成').grid(
            row=2, column=0, columnspan=6, sticky='w', **pad)
        self.synth_hint = ttk.Label(syn, text='', foreground='#a05a00', wraplength=760)
        self.synth_hint.grid(row=3, column=0, columnspan=6, sticky='w', **pad)

        dep = ttk.LabelFrame(root, text='自动存仓')
        dep.pack(fill='x', **pad)
        self.check(dep, 'autoDepositUnsynthable', '启用').grid(row=0, column=0, sticky='w', **pad)
        self.check(dep, 'autoDepositAllItems', '背包全部物品都存（不勾只存不能合成的）').grid(row=0, column=1, columnspan=3, sticky='w', **pad)
        ttk.Label(dep, text='每隔（分钟）').grid(row=1, column=0, sticky='e', **pad)
        self.spin(dep, 'autoDepositIntervalMinutes', 1, 1440).grid(row=1, column=1, sticky='w', **pad)
        ttk.Label(dep, text='背包满了会立即存，不等间隔。').grid(row=1, column=2, columnspan=2, sticky='w', **pad)
        self.check(dep, 'materialStashFirst', '材料先放材料箱（同游戏里材料箱页的“仓库 < 背包”，需勾“全部物品都存”）').grid(
            row=2, column=0, columnspan=4, sticky='w', **pad)

        cor = ttk.LabelFrame(root, text='自动腐蚀')
        cor.pack(fill='x', **pad)
        self.check(cor, 'autoCorrosion', '启用').grid(row=0, column=0, sticky='w', **pad)
        self.check(cor, 'corrosionIncludeStash', '仓库里的也腐蚀（默认只腐蚀背包）').grid(row=0, column=1, columnspan=3, sticky='w', **pad)
        self.grade_boxes = {}
        rules = self.cfg['corrosionCategoryRules']
        for i, (key, name) in enumerate(CATEGORIES):
            r, c = 1 + i // 2, (i % 2) * 2
            rule = rules.get(key, {})
            ttk.Checkbutton(cor, text=name + ' 从普通腐蚀到', variable=self.var('rule_' + key, 'bool', bool(rule.get('enabled')))).grid(row=r, column=c, sticky='w', **pad)
            box = ttk.Combobox(cor, values=GRADES, state='readonly', width=6)
            box.current(max(0, min(9, int(rule.get('maxGrade', 4)))))
            box.grid(row=r, column=c + 1, sticky='w', **pad)
            self.grade_boxes[key] = box
        ttk.Label(cor, text='满足下面任意一个就开始腐蚀：').grid(row=3, column=0, columnspan=2, sticky='w', **pad)
        ttk.Label(cor, text='仓库占用达到（%）').grid(row=4, column=0, sticky='e', **pad)
        self.spin(cor, 'corrosionWarehouseThresholdPercent', 1, 100).grid(row=4, column=1, sticky='w', **pad)
        ttk.Label(cor, text='污染度低于').grid(row=4, column=2, sticky='e', **pad)
        self.spin(cor, 'corrosionPollutionThreshold', 0, 100000, 8).grid(row=4, column=3, sticky='w', **pad)
        ttk.Label(cor, text='检查间隔（分钟）').grid(row=3, column=2, sticky='e', **pad)
        self.spin(cor, 'corrosionMinimumIntervalMinutes', 1, 1440).grid(row=3, column=3, sticky='w', **pad)
        prot = ttk.Frame(cor)
        prot.grid(row=6, column=0, columnspan=4, sticky='w', **pad)
        ttk.Label(prot, text='保护（不腐蚀）：').pack(side='left')
        for key, name in [('corrosionProtectSoulstones', '灵魂石'), ('corrosionProtectOfferingMaterials', '供奉材料'),
                          ('corrosionProtectJackTickets', '杰克入场券'), ('corrosionProtectRelics', '圣物'),
                          ('corrosionExcludeOfferingCoins', '供奉硬币')]:
            self.check(prot, key, name).pack(side='left', padx=4)
        craft = ttk.Frame(cor)
        craft.grid(row=7, column=0, columnspan=4, sticky='w', **pad)
        self.check(craft, 'autoCraft', '矿石、锭先在魔方做成装备再腐蚀（这些材料不合成、不进材料箱，耗金币），品级到').pack(side='left')
        self.craft_grade_box = ttk.Combobox(craft, values=GRADES[:3], state='readonly', width=6)
        self.craft_grade_box.current(max(0, min(2, int(self.cfg.get('craftMaxGrade', 2)))))
        self.craft_grade_box.pack(side='left', padx=4)
        made = ttk.Frame(cor)
        made.grid(row=9, column=0, columnspan=4, sticky='w', **pad)
        self.check(made, 'corrosionCrafted', '自己做的低级装备也腐蚀，品级到').pack(side='left')
        self.crafted_grade_box = ttk.Combobox(made, values=GRADES[:6], state='readonly', width=6)
        self.crafted_grade_box.current(max(0, min(5, int(self.cfg.get('corrosionCraftedMaxGrade', 4)))))
        self.crafted_grade_box.pack(side='left', padx=4)
        ttk.Label(made, text='（上锁的、市场价够交易船最低价或查不到价的、\n和身上装备差不到 30 级的都留着）').pack(side='left')
        self.check(cor, 'craftFrozenOrb', '有皮革和铜块就做 Lv.10~20 副武器（每次各 1 个、500 金币），碰至宝冰冻法球').grid(
            row=8, column=0, columnspan=4, sticky='w', **pad)

        row = ttk.Frame(root)
        row.pack(fill='x')
        box = ttk.LabelFrame(row, text='自动开箱')
        box.pack(side='left', fill='both', expand=True, **pad)
        self.check(box, 'autoOpenBoxes', '启用（开出的东西记进掉落统计）').grid(row=0, column=0, columnspan=2, sticky='w', **pad)
        ttk.Label(box, text='检测间隔（秒，15–60）').grid(row=1, column=0, sticky='e', **pad)
        self.spin(box, 'boxScanIntervalSeconds', 15, 60).grid(row=1, column=1, sticky='w', **pad)
        ttk.Label(box, text='背包满时暂停，存仓腾出空位后继续。').grid(row=2, column=0, columnspan=2, sticky='w', **pad)
        self.check(box, 'autoRecoverGame', '游戏卡住自动恢复（服务器报错弹窗点不掉、\n箱子 20 分钟开不掉、或窗口 2 分钟没响应时，\n关掉游戏，等云存档传完再打开）').grid(
            row=3, column=0, columnspan=2, sticky='w', **pad)

        mp = ttk.LabelFrame(row, text='自动地图')
        mp.pack(side='left', fill='both', expand=True, **pad)
        self.check(mp, 'autoPlagueMapEnabled', '启用').grid(row=0, column=0, sticky='w', **pad)
        self.check(mp, 'mapByPollution', '按污染度切换（不勾就一直待在瘟疫）').grid(row=0, column=1, columnspan=6, sticky='w', **pad)
        ttk.Label(mp, text='污染度达到').grid(row=1, column=0, sticky='e', **pad)
        self.spin(mp, 'mapPollutionEnter', 0, 100000, 6).grid(row=1, column=1, sticky='w', **pad)
        ttk.Label(mp, text='去瘟疫').grid(row=1, column=2, sticky='w', **pad)
        self.diff_box = ttk.Combobox(mp, values=PLAGUE_DIFFICULTIES, state='readonly', width=5)
        self.diff_box.current(max(1, min(3, int(self.cfg['autoPlagueDifficulty']))) - 1)
        self.diff_box.grid(row=1, column=3, sticky='w', **pad)
        ttk.Label(mp, text='第').grid(row=1, column=4, sticky='e')
        self.spin(mp, 'autoPlagueStageNo', 1, 20, 3).grid(row=1, column=5, sticky='w')
        ttk.Label(mp, text='层').grid(row=1, column=6, sticky='w', **pad)
        ttk.Label(mp, text='降到低于').grid(row=2, column=0, sticky='e', **pad)
        self.spin(mp, 'mapPollutionLeave', 0, 100000, 6).grid(row=2, column=1, sticky='w', **pad)
        ttk.Label(mp, text='回普通图').grid(row=2, column=2, sticky='w', **pad)
        self.normal_diff_box = ttk.Combobox(mp, values=STAGE_DIFFICULTIES, state='readonly', width=5)
        self.normal_diff_box.current(max(0, min(3, int(self.cfg['normalDifficulty']))))
        self.normal_diff_box.grid(row=2, column=3, sticky='w', **pad)
        self.spin(mp, 'normalAct', 1, 3, 3).grid(row=2, column=4, sticky='e')
        ttk.Label(mp, text='-').grid(row=2, column=5, sticky='w')
        self.spin(mp, 'normalStage', 1, 9, 3).grid(row=2, column=6, sticky='w', **pad)
        ttk.Label(mp, text='两数之间保持当前去向，自己进了瘟疫就留在瘟疫；3-10 是 Boss 关不能选。', foreground='#666').grid(
            row=3, column=0, columnspan=7, sticky='w', **pad)
        ttk.Label(mp, text='瘟疫检查间隔（分钟）').grid(row=4, column=0, columnspan=2, sticky='e', **pad)
        self.spin(mp, 'autoPlagueCheckIntervalMinutes', 1, 1440, 4).grid(row=4, column=2, sticky='w', **pad)
        ttk.Label(mp, text='两次切图至少隔（秒）').grid(row=4, column=3, columnspan=3, sticky='e', **pad)
        self.spin(mp, 'mapSwitchMinimumIntervalSeconds', 2, 3600, 4).grid(row=4, column=6, sticky='w', **pad)

    def build_status(self, root, pad):
        """上面账号状态，下面日志；中间的分隔条可以上下拖。"""
        bar = ttk.Frame(root)
        bar.pack(side='bottom', fill='x', **pad)
        self.check(bar, 'autoUpdateCheck', '自动检查更新（打开时和每天一次）').pack(side='left')
        self.check_button = ttk.Button(bar, text='检查更新', command=self.updater.check)
        self.check_button.pack(side='left', padx=6)
        ttk.Button(bar, text='看更新内容', command=self.on_release_page).pack(side='left')
        self.update_note = ttk.Label(bar, text='')
        self.update_note.pack(side='left', padx=8)
        pane = ttk.PanedWindow(root, orient='vertical')
        pane.pack(fill='both', expand=True, **pad)

        def text_box(title, height, weight):
            frame = ttk.LabelFrame(pane, text=title)
            pane.add(frame, weight=weight)
            text = tk.Text(frame, wrap='char', state='disabled', height=height, width=1, relief='flat', padx=8, pady=6,
                           spacing1=2, spacing3=2, font=('Microsoft YaHei UI', 9))
            sb = ttk.Scrollbar(frame, command=text.yview)
            text.configure(yscrollcommand=sb.set)
            sb.pack(side='right', fill='y')
            text.pack(side='left', fill='both', expand=True, padx=4, pady=4)
            return text

        self.status_text = text_box('账号状态', 14, 1)
        self.log_text = text_box('日志', 18, 2)
        self.status_text.tag_configure('head', font=('Microsoft YaHei UI', 9, 'bold'), spacing1=6)
        # 太长的一行折下来时缩进，和下一条分得开
        self.status_text.tag_configure('item', lmargin1=12, lmargin2=60)
        self.log_text.tag_configure('line', lmargin2=60)

    def tree(self, parent, cols, widths, height):
        t = ttk.Treeview(parent, columns=cols, show='headings', height=height)
        for c, w in zip(cols, widths):
            t.heading(c, text=c)
            t.column(c, width=w, anchor='center')
        return t

    def build_stats(self, root, pad):
        bar = ttk.Frame(root)
        bar.pack(fill='x', **pad)
        ttk.Button(bar, text='刷新', command=self.refresh_stats).pack(side='left')
        self.stats_note = ttk.Label(bar, text='')
        self.stats_note.pack(side='left', padx=10)
        ttk.Label(root, text='品质概率：各品质件数 ÷ 装备和材料掉落总件数（灵魂石单列）。这是你自己的样本，不是官方掉率，样本越多越准。').pack(anchor='w', **pad)
        self.grade_tree = self.tree(root, ('品质', '近24小时', '占比', '全部', '占比 '), (90, 90, 90, 90, 90), 11)
        self.grade_tree.pack(fill='x', **pad)
        mid = ttk.Frame(root)
        mid.pack(fill='x')
        left, right = ttk.Frame(mid), ttk.Frame(mid)
        left.pack(side='left', fill='both', expand=True)
        right.pack(side='left', fill='both', expand=True)
        ttk.Label(left, text='助手开的宝箱数量').pack(anchor='w', **pad)
        self.box_tree = self.tree(left, ('宝箱', '近24小时', '全部'), (130, 80, 80), 5)
        self.box_tree.pack(fill='x', **pad)
        ttk.Label(right, text='灵魂石（占全部掉落件数）').pack(anchor='w', **pad)
        self.stone_tree = self.tree(right, ('灵魂石', '近24小时', '全部', '占比'), (130, 70, 60, 70), 5)
        self.stone_tree.pack(fill='x', **pad)
        ttk.Label(root, text='珍品记录（超凡及以上，同物品合并）').pack(anchor='w', **pad)
        self.rare_tree = self.tree(root, ('物品', '品质', '数量', '最近掉落', '地图'), (180, 70, 60, 150, 200), 10)
        self.rare_tree.pack(fill='both', expand=True, **pad)

    def build_trade(self, root, pad):
        f = ttk.LabelFrame(root, text='自动交易船（物品放进游戏的交易船，冷却结束后进 Steam 库存，之后自己去市场卖）')
        f.pack(fill='x', **pad)
        self.check(f, 'autoTradeShip', '启用').grid(row=0, column=0, sticky='w', **pad)
        ttk.Label(f, text='每隔（分钟）检查一次').grid(row=0, column=1, sticky='e', **pad)
        self.spin(f, 'autoTradeShipIntervalMinutes', 1, 1440, 5).grid(row=0, column=2, sticky='w', **pad)
        ttk.Label(f, text='一次放一件，价高的先放。').grid(row=0, column=3, columnspan=3, sticky='w', **pad)
        ttk.Label(f, text='价格按').grid(row=1, column=0, sticky='e', **pad)
        self.basis_box = ttk.Combobox(f, values=[n for _, n in PRICE_BASIS], state='readonly', width=10)
        self.basis_box.current(0 if self.cfg.get('tradePriceBasis') != 'buy' else 1)
        self.basis_box.grid(row=1, column=1, sticky='w', **pad)
        ttk.Label(f, text='不低于（元）').grid(row=1, column=2, sticky='e', **pad)
        self.fspin(f, 'autoTradeShipMinPriceCny', 0, 100000).grid(row=1, column=3, sticky='w', **pad)
        self.check(f, 'tradeRequireBuyOrder', '必须有人求购').grid(row=2, column=0, sticky='w', **pad)
        ttk.Label(f, text='最高求购价至少（元）').grid(row=2, column=1, sticky='e', **pad)
        self.fspin(f, 'tradeMinBuyCny', 0, 100000).grid(row=2, column=2, sticky='w', **pad)
        ttk.Label(f, text='近 24 小时成交至少（件）').grid(row=2, column=3, sticky='e', **pad)
        self.spin(f, 'tradeMinVolume', 0, 1000000, 7).grid(row=2, column=4, sticky='w', **pad)
        self.check(f, 'tradeProtectQualified', '符合条件的物品不合成、不腐蚀\n（不启用交易船也有效）').grid(row=3, column=0, columnspan=2, sticky='w', **pad)
        self.check(f, 'tradeKeepSoulstones', '灵魂石不上船（进瘟疫要用）').grid(row=3, column=2, columnspan=3, sticky='w', **pad)
        ttk.Label(f, foreground='#666', wraplength=800, text=(
            '价格来源：TBH Index 汇总的 Steam 市场数据（最低在售价、最高求购价、24 小时成交量），'
            '按网站同一套规则换成人民币，每小时刷新。“有人求购”指 Steam 上这件东西当前有买单；'
            '买单数量（几千份那种）TBH Index 不提供，Steam 自己的接口查多了会被限流，所以这里不看数量。')).grid(
            row=4, column=0, columnspan=6, sticky='w', **pad)

        bar = ttk.Frame(root)
        bar.pack(fill='x', **pad)
        ttk.Button(bar, text='刷新价格', command=lambda: self.ctl.cmds.put(('refresh_prices', None))).pack(side='left')
        ttk.Button(bar, text='刷新列表', command=self.refresh_trade_view).pack(side='left', padx=6)
        ttk.Button(bar, text='清空“游戏拒绝”名单', command=self.on_clear_locked).pack(side='left')
        self.trade_note = ttk.Label(bar, text='')
        self.trade_note.pack(side='left', padx=8)
        ttk.Label(root, text='手上可交易的物品（来自游戏最近一次扫描；“判断”是按上面的条件，点“保存并应用设置”后生效）').pack(anchor='w', **pad)
        self.trade_tree = self.tree(root, ('物品', '品级', '数量', '位置', '在售价', '求购价', '24h成交', '判断'),
                                    (210, 60, 50, 120, 70, 70, 70, 120), 18)
        self.trade_tree.column('物品', anchor='w')
        self.trade_tree.pack(fill='both', expand=True, **pad)

    def build_stones(self, root, pad):
        b = ttk.LabelFrame(root, text='自动打 Boss（用灵魂石打 3-10）')
        b.pack(fill='x', **pad)
        head = ttk.Frame(b)
        head.grid(row=0, column=0, columnspan=7, sticky='w', **pad)
        self.check(head, 'bossFight', '启用').pack(side='left')
        ttk.Label(head, text='每种留').pack(side='left', padx=(16, 4))
        self.spin(head, 'bossKeepStones', 0, 9999, 5).pack(side='left')
        ttk.Label(head, text='个不用，多出来的才打').pack(side='left', padx=4)
        for i, (key, name) in enumerate(BOSS_TARGETS):
            ttk.Checkbutton(b, text=name, variable=self.var(
                'boss_' + key, 'bool', bool(self.cfg['bossTargets'].get(key, True)))).grid(row=1, column=i, sticky='w', **pad)
        ttk.Label(b, foreground='#666', wraplength=800, text=(
            '每打一次用 1 个灵魂石，不可交易的先用。从左到右一种一种打，打完回到原来的关卡（开着自动地图就由它决定）。'
            '难度没解锁的跳过；连着 2 次没掉章节首领宝箱就当打不过，那一种先停。改完点“保存并应用设置”。')).grid(
            row=2, column=0, columnspan=7, sticky='w', **pad)
        s = ttk.LabelFrame(root, text='打 Boss 换装（3-10 和公会 Boss，自动打、自己点进去都换）')
        s.pack(fill='x', **pad)
        self.check(s, 'bossSwap', '进 Boss 前换上 Boss 套，打完换回').grid(row=0, column=0, sticky='w', **pad)
        ttk.Button(s, text='把现在穿的记成 Boss 套', command=lambda: self.on_loadout('capture')).grid(row=0, column=1, sticky='w', **pad)
        ttk.Button(s, text='穿上 Boss 套来改', command=lambda: self.on_loadout('hold')).grid(row=0, column=2, sticky='w', **pad)
        ttk.Button(s, text='换回平时的', command=lambda: self.on_loadout('release')).grid(row=0, column=3, sticky='w', **pad)
        self.loadout_note = ttk.Label(s, text=loadout_text(self.cfg['bossLoadouts']))
        self.loadout_note.grid(row=1, column=0, columnspan=4, sticky='w', **pad)
        ttk.Label(s, foreground='#666', wraplength=800, text=(
            '第一次：在游戏里给上阵的英雄换好打 Boss 的圣物、装备、饰品和技能，点按钮记下，再换回平时的。'
            '以后想改：点“穿上 Boss 套来改”，在游戏里换好要改的，再点记下，过几秒自动换回平时的。'
            '背包和仓库要留 8 个以上空格。打完放回原来那格，锁定的也能换，锁还在。记下的东西不合成、不腐蚀、不上交易船。')).grid(row=2, column=0, columnspan=5, sticky='w', **pad)
        f = ttk.LabelFrame(root, text='自动制作丰饶灵魂石（进资源圣所用）')
        f.pack(fill='x', **pad)
        self.check(f, 'craftAbundance', '材料够就做，难度').grid(row=0, column=0, sticky='w', **pad)
        self.stone_box = ttk.Combobox(f, values=STAGE_DIFFICULTIES, state='readonly', width=6)
        self.stone_box.current(max(0, min(3, int(self.cfg.get('craftAbundanceDifficulty', 3)))))
        self.stone_box.grid(row=0, column=1, sticky='w', **pad)
        ttk.Label(f, text='每个用空灵魂石 1 个、碎片 2～5 个，还要金币（折磨 5 个、20000 金币）。改完点“保存并应用设置”。').grid(
            row=0, column=2, sticky='w', **pad)
        self.stone_note = ttk.Label(f, text='')
        self.stone_note.grid(row=1, column=0, columnspan=3, sticky='w', **pad)
        bar = ttk.Frame(root)
        bar.pack(fill='x', **pad)
        ttk.Button(bar, text='刷新', command=self.refresh_stones).pack(side='left')
        ttk.Label(bar, text='手上的数量（背包、仓库、材料箱合计，来自游戏最近一次扫描；打开这页或点刷新才读）').pack(side='left', padx=10)
        self.stone_own_tree = self.tree(root, ('种类',) + tuple(STAGE_DIFFICULTIES) + ('合计',), (200, 90, 90, 90, 90, 90), 5)
        self.stone_own_tree.pack(fill='x', **pad)
        ttk.Label(root, text='灵魂石和新版新增物品的收支（掉落只算助手开的箱子，做出只算助手做的）').pack(anchor='w', **pad)
        self.stone_flow_tree = self.tree(root, ('物品', '品级', '现有', '近24小时掉落', '全部掉落', '近24小时做出', '全部做出'),
                                         (230, 70, 70, 110, 90, 110, 90), 12)
        self.stone_flow_tree.pack(fill='both', expand=True, **pad)

    def build_guild(self, root, pad):
        a = ttk.LabelFrame(root, text='自动打 Boss、领奖')
        a.pack(fill='x', **pad)
        head = ttk.Frame(a)
        head.grid(row=0, column=0, columnspan=2, sticky='w', **pad)
        self.check(head, 'guildAltar', '定时看 Boss，到领奖时间 1 分钟后自动领').pack(side='left')
        ttk.Label(head, text='每隔').pack(side='left', padx=(16, 4))
        self.spin(head, 'guildAltarIntervalMinutes', 30, 720, 5).pack(side='left')
        ttk.Label(head, text='分钟看一次（30–720）').pack(side='left', padx=4)
        self.check(a, 'guildAltarFight', '没打过的 Boss 自动去打，带公会助战').grid(row=1, column=0, columnspan=2, sticky='w', **pad)
        self.helper_list = tk.Listbox(a, height=4, width=24, exportselection=False)
        self.helper_list.grid(row=2, column=0, rowspan=3, sticky='w', **pad)
        self.helpers = [dict(p) for p in self.cfg['guildAltarHelpers']]
        line = ttk.Frame(a)
        line.grid(row=2, column=1, sticky='w', **pad)
        ttk.Label(line, text='指定助战').pack(side='left')
        self.member_box = ttk.Combobox(line, width=18)
        self.member_box.pack(side='left', padx=6)
        ttk.Button(line, text='加入', width=6, command=self.on_helper_add).pack(side='left')
        ttk.Button(line, text='去掉', width=6, command=lambda: self.on_helper_move(None)).pack(side='left', padx=6)
        ttk.Button(line, text='上移', width=6, command=lambda: self.on_helper_move(-1)).pack(side='left')
        ttk.Button(line, text='下移', width=6, command=lambda: self.on_helper_move(1)).pack(side='left', padx=6)
        self.member_note = ttk.Label(line, text='', foreground='#a05a00')
        self.member_note.pack(side='left')
        line = ttk.Frame(a)
        line.grid(row=3, column=1, sticky='w', **pad)
        ttk.Label(line, text='指定的都用不了时').pack(side='left')
        self.busy_box = ttk.Combobox(line, values=[n for _, n in HELPER_BUSY_MODES], state='readonly', width=32)
        self.busy_box.current([k for k, _ in HELPER_BUSY_MODES].index(helper_busy_mode(self.cfg)))
        self.busy_box.pack(side='left', padx=6)
        ttk.Label(a, foreground='#666', wraplength=600, text=(
            '左边排前面的先带；一个都不指定，就带等级最高的。每个人的助战对同一个 Boss 只能用一次，被别人用掉就没了。'
            '第 3 格游戏不许带助战，照样自己打。成员名单在点“开始”后约 1 分钟读到（祭坛里要有 Boss）。改完点“保存并应用设置”。')).grid(row=4, column=1, sticky='w', **pad)
        self.show_helpers()

        bar = ttk.Frame(root)
        bar.pack(fill='x', **pad)
        ttk.Button(bar, text='刷新', command=self.refresh_guild).pack(side='left')
        self.guild_note = ttk.Label(bar, text='')
        self.guild_note.pack(side='left', padx=10)
        self.guild_tree = self.tree(root, ('Boss', '打的时间', '带的助战', '领奖时间', '奖励组成', '领到了什么'),
                                    (172, 78, 72, 78, 142, 278), 12)
        for c in ('Boss', '奖励组成', '领到了什么'):
            self.guild_tree.column(c, anchor='w')
        self.guild_tree.pack(fill='both', expand=True, **pad)
        ttk.Label(root, foreground='#666', wraplength=820, text=(
            '助战奖励：别人打这个 Boss 用了你的英雄，你就多领一件，和你带谁无关。'
            '两种奖励从同一批东西里出，游戏只给总数，没标哪件是助战的，所以这里只能写各几件。')).pack(anchor='w', **pad)
        ttk.Label(root, text='领到的东西合计').pack(anchor='w', **pad)
        self.guild_item_tree = self.tree(root, ('物品', '品级', '件数', '最近一次'), (260, 90, 90, 120), 6)
        self.guild_item_tree.pack(fill='both', expand=True, **pad)

    def members(self):
        out = {}
        for rows in self.cfg['guildMembers'].values():
            out.update({p['name']: p['id'] for p in rows})
        return out

    def show_helpers(self, select=None):
        self.helper_list.delete(0, 'end')
        for i, p in enumerate(self.helpers):
            self.helper_list.insert('end', '%d. %s' % (i + 1, p['name']))
        if select is not None and self.helpers:
            self.helper_list.selection_set(max(0, min(select, len(self.helpers) - 1)))
        self.member_box.configure(values=sorted(set(self.members()) - {p['name'] for p in self.helpers}))
        self.member_note.configure(text='' if self.members() else '还没读到成员，先填名字也行')

    def on_helper_add(self):
        name = self.member_box.get().strip()
        if name and name not in [p['name'] for p in self.helpers]:
            self.helpers.append({'id': self.members().get(name, ''), 'name': name})
        self.member_box.set('')
        self.show_helpers(len(self.helpers) - 1)

    def on_helper_move(self, step):
        for i in self.helper_list.curselection():
            p = self.helpers.pop(i)
            if step is not None:
                i = max(0, min(len(self.helpers), i + step))
                self.helpers.insert(i, p)
            self.show_helpers(i)

    def save_members(self, got):
        """游戏里的公会成员：下拉框用；指定过的人改了名字也跟着改，自己填名字的补上编号。"""
        known = self.cfg['guildMembers']   # 后台线程用的是同一份
        known[got.get('account') or ''] = merge_members(known.get(got.get('account') or '') or [], got)
        name_of = {p['id']: p['name'] for p in got['rows']}
        for p in self.helpers:
            if p['id']:
                p['name'] = name_of.get(p['id'], p['name'])
            else:
                p['id'] = self.members().get(p['name'], '')
        save_config(self.cfg)
        chosen = self.helper_list.curselection()
        self.show_helpers(chosen[0] if chosen else None)

    def refresh_guild(self):
        self.ctl.cmds.put(('altarmembers', None))
        self.history.guild_changed = False
        try:
            rows = self.history.guild_rows()
        except Exception as e:
            self.guild_note.configure(text='读取记录失败：%s' % e)
            return
        for t in (self.guild_tree, self.guild_item_tree):
            t.delete(*t.get_children())
        clock = lambda ms: time.strftime('%m-%d %H:%M', time.localtime(ms / 1000.0)) if ms else '-'
        total, parts = {}, {}
        for r in rows:
            names = []
            for x in r['items'] or []:
                name, _cat, grade = self.history.info(x['itemId'])
                names.append('%s%s%s' % (name, '（%s）' % grade if grade else '', ' ×%d' % x['count'] if x['count'] > 1 else ''))
                one = total.setdefault(x['itemId'], [0, 0])
                one[0] += x['count']
                one[1] = max(one[1], r['claimed'])
            for name, n in r['parts'] or []:
                parts[name] = parts.get(name, 0) + n
            got = '、'.join(names) or ('没读到' if r['claimed'] else '还没领，%s 可领' % clock(r['readyAt']) if r['readyAt'] else '还没领')
            self.guild_tree.insert('', 'end', values=(
                altar_boss_text(r['stone']) or '你自己领的', clock(r['fought']), '-' if r['helper'] is None else r['helper'] or '没带',
                clock(r['claimed']), altar_parts_text(r['parts']) or '-', got))
        for key, (n, at) in sorted(total.items(), key=lambda kv: -kv[1][0]):
            name, _cat, grade = self.history.info(key)
            self.guild_item_tree.insert('', 'end', values=(name, grade, n, clock(at)))
        self.guild_note.configure(text='打了 %d 个，领了 %d 次%s　刷新于 %s' % (
            sum(bool(r['fought']) for r in rows), sum(bool(r['claimed']) for r in rows),
            '，分得清的：' + altar_parts_text(parts.items()) if parts else '', time.strftime('%H:%M:%S')))

    def on_loadout(self, step):
        self.ctl.cmds.put(('loadout', step))

    def save_loadout(self, pid, account, boss, back):
        self.cfg['bossLoadouts'][account] = boss   # 后台线程用的是同一份，重启游戏后也认
        save_config(self.cfg)
        self.loadout_note.configure(text=loadout_text(self.cfg['bossLoadouts']))
        self.logger('[%d] [Boss换装] 记好了：%s。%s' % (pid, loadout_text({account: boss})[4:], '过几秒自动换回平时的。' if back else '现在可以换回平时的了。'))

    def refresh_stones(self):
        self.ctl.cmds.put(('itemcounts', None))
        self.after(1200, self.render_stones)

    def render_stones(self):
        own = {}
        for counts in self.ctl.item_view.values():
            for key, n in counts.items():
                own[key] = own.get(key, 0) + n
        try:
            flow = self.history.item_counts()
        except Exception as e:
            self.stone_note.configure(text='读取记录失败：%s' % e)
            return
        for t in (self.stone_own_tree, self.stone_flow_tree):
            t.delete(*t.get_children())
        for name, base in STONE_KINDS:
            row = [own.get(base + i, 0) for i in range(4)]
            if sum(row) or '不可交易' not in name:
                self.stone_own_tree.insert('', 'end', values=[name] + row + [sum(row)])
        self.stone_own_tree.configure(height=len(self.stone_own_tree.get_children()))
        new = {int(k) for k in load_new_item_keys()}
        for key in sorted(k for k in set(own) | set(flow) if 190000 <= k < 200000 or k in new):
            name, _cat, grade = self.history.info(key)
            self.stone_flow_tree.insert('', 'end', values=[name, grade, own.get(key, 0)] + flow.get(key, [0, 0, 0, 0]))
        if self.ctl.item_view:
            self.stone_note.configure(text=stone_material_text(own, max(0, self.stone_box.current())))
        else:
            self.stone_note.configure(text='没连上游戏，或者还没点“开始”，“现有”都显示 0。')

    def on_clear_locked(self):
        """在游戏里解锁了物品后用：清掉被游戏拒绝过的记录，下一轮会重新尝试。"""
        n = self.trade_state.clear_locked()
        self.ctl.cmds.put(('apply', self.collect()))
        self.logger('[交易船] 已清空“游戏拒绝上船”名单（%d 件），下一轮会重新尝试。' % n)
        self.after(1500, self.refresh_trade_view)

    def refresh_trade_view(self):
        self.ctl.cmds.put(('tradeview', None))
        self.after(1200, self.render_trade_view)

    def render_trade_view(self):
        t = self.trade_tree
        t.delete(*t.get_children())
        items = self.history.items if hasattr(self.history, 'items') else {}
        rows, notes = [], []
        for pid, v in sorted(self.ctl.trade_view.items()):
            if 'error' in v:
                notes.append('进程 %d：%s' % (pid, v['error']))
                continue
            notes.append('进程 %d：已放 %s 件%s' % (pid, v.get('count', 0), '，' + v['last'] if v.get('last') else ''))
            for r in v.get('rows') or []:
                rows.append(r)
        def sort_key(r):
            return (0 if not r.get('reason') and r.get('ready') else 1, -float(r.get('priceCny') or 0))
        for r in sorted(rows, key=sort_key):
            info = items.get(str(r['itemKey'])) or [str(r['itemKey']), '', '']
            verdict = r.get('reason') or ('可以上船' if r.get('ready') else (r.get('note') or '暂不可用'))
            if not r.get('reason') and r.get('note') and r.get('ready'):
                verdict = '可以上船（部分%s）' % r['note']
            money = lambda x: ('¥%.2f' % x) if x else '-'
            t.insert('', 'end', values=(
                info[0], info[2] or info[1], r.get('count', 0),
                '、'.join('%s %s' % (k, n) for k, n in (r.get('sources') or {}).items()),
                money(r.get('sellCny') or 0), money(r.get('buyCny') or 0), r.get('volume', 0), verdict))
        if not self.ctl.trade_view:
            notes.append('没连上游戏，或者还没点“开始”。')
        self.trade_note.configure(text=self.market.status + '｜' + '；'.join(notes))

    def refresh_stats(self):
        try:
            grade, boxes, rare, stones, drops = self.history.stats()
        except Exception as e:
            self.stats_note.configure(text='读取失败：%s' % e)
            return
        for t in (self.grade_tree, self.box_tree, self.rare_tree, self.stone_tree):
            t.delete(*t.get_children())
        day_total = sum(grade['day'].values())
        all_total = sum(grade['all'].values())
        names = GRADES + sorted(set(grade['all']) - set(GRADES))
        for g in names:
            d, a = grade['day'].get(g, 0), grade['all'].get(g, 0)
            if not a:
                continue
            self.grade_tree.insert('', 'end', values=(
                g, d, '%.2f%%' % (d * 100.0 / day_total) if day_total else '-',
                a, '%.2f%%' % (a * 100.0 / all_total) if all_total else '-'))
        self.grade_tree.insert('', 'end', values=('合计', day_total, '', all_total, ''))
        for name in sorted(boxes['all'], key=lambda n: -boxes['all'][n]):
            self.box_tree.insert('', 'end', values=(name, boxes['day'].get(name, 0), boxes['all'][name]))
        for name in sorted(stones['all'], key=lambda n: -stones['all'][n]):
            a = stones['all'][name]
            self.stone_tree.insert('', 'end', values=(
                name, stones['day'].get(name, 0), a, '%.2f%%' % (a * 100.0 / drops['all']) if drops['all'] else '-'))
        for r in rare[:200]:
            self.rare_tree.insert('', 'end', values=(
                r['name'], r['grade'], r['count'],
                time.strftime('%m-%d %H:%M', time.localtime(r['at'] / 1000.0)), r['map']))
        self.stats_note.configure(text='记录文件：%s　刷新于 %s' % (self.history.path, time.strftime('%H:%M:%S')))

    def collect(self):
        cfg = dict(self.cfg)
        for key, v in self.vars.items():
            if key.startswith(('rule_', 'cat_', 'boss_')):
                continue
            try:
                cfg[key] = v.get()
            except tk.TclError:
                pass
        cfg['corrosionCategoryRules'] = {
            key: {'enabled': bool(self.vars['rule_' + key].get()), 'maxGrade': self.grade_boxes[key].current()}
            for key, _ in CATEGORIES}
        cfg['autoPlagueDifficulty'] = self.diff_box.current() + 1
        cfg['normalDifficulty'] = self.normal_diff_box.current()
        cfg['normalStage'] = max(1, min(9, int(cfg.get('normalStage', 9))))
        cfg['normalAct'] = max(1, min(3, int(cfg.get('normalAct', 3))))
        cfg['categories'] = {key: bool(self.vars['cat_' + key].get()) for key, _ in SYNTH_CATEGORIES}
        cfg['maxGrades'] = {key: self.synth_grade_boxes[key].current() for key, _ in SYNTH_CATEGORIES}
        _, cfg['sameLevelSynthesis'], cfg['crossLevelSynthesis'], _ = SYNTH_LEVEL_MODES[max(0, self.synth_level_box.current())]
        cfg['bossTargets'] = {key: bool(self.vars['boss_' + key].get()) for key, _ in BOSS_TARGETS}
        cfg['craftMaxGrade'] = max(0, self.craft_grade_box.current())
        cfg['corrosionCraftedMaxGrade'] = max(0, self.crafted_grade_box.current())
        cfg['craftAbundanceDifficulty'] = max(0, self.stone_box.current())
        cfg['guildAltarHelpers'] = [dict(p) for p in self.helpers]
        cfg['guildAltarHelperBusy'] = HELPER_BUSY_MODES[max(0, self.busy_box.current())][0]
        cfg['tradePriceBasis'] = PRICE_BASIS[max(0, self.basis_box.current())][0]
        for key in ('autoTradeShipMinPriceCny', 'tradeMinBuyCny'):
            cfg[key] = round(max(0.0, float(cfg.get(key) or 0)), 2)
        self.cfg = cfg
        save_config(cfg)
        return cfg

    def update_synth_hint(self):
        """腐蚀开着的类别，合成只做高于腐蚀上限的品级；在界面上写明品级分界和等级怎么凑。"""
        try:
            corrosion_on = self.vars['autoCorrosion'].get()
            synth_on = self.vars['mainEnabled'].get()
        except (KeyError, tk.TclError):
            return
        parts = []
        for key, name in SYNTH_CATEGORIES:
            cor = corrosion_on and self.vars['rule_' + key].get()
            cor_hi = self.grade_boxes[key].current() if cor else -1
            syn = synth_on and self.vars['cat_' + key].get()
            syn_hi = self.synth_grade_boxes[key].current()
            text = name + '：'
            text += ('腐蚀 %s–%s' % (GRADES[0], GRADES[cor_hi])) if cor else '不腐蚀'
            if syn and cor_hi + 1 <= syn_hi:
                text += '，合成 %s–%s' % (GRADES[cor_hi + 1], GRADES[syn_hi])
            else:
                text += '，不合成'
            parts.append(text)
        self.synth_hint.configure(text='品级（腐蚀优先，剩下的才合成）：' + '；'.join(parts) + '\n等级：' +
                                  SYNTH_LEVEL_MODES[max(0, self.synth_level_box.current())][3] +
                                  '65 级的传奇以上不合成，留着自己处理。')

    # ---------- 动作 ----------
    def on_start(self):
        cfg = self.collect()
        self.update_synth_hint()
        self.ctl.cmds.put(('start', cfg))
        on = lambda k: '开' if cfg.get(k) else '关'
        if cfg.get('autoPlagueMapEnabled') and cfg.get('mapByPollution'):
            self.logger('自动地图：污染度 ≥ %s 去瘟疫%s %s 层，< %s 回 %s %s-%s' % (
                cfg['mapPollutionEnter'], PLAGUE_DIFFICULTIES[cfg['autoPlagueDifficulty'] - 1], cfg['autoPlagueStageNo'],
                cfg['mapPollutionLeave'], STAGE_DIFFICULTIES[cfg['normalDifficulty']], cfg['normalAct'], cfg['normalStage']))
        self.logger('开始：合成=%s，存仓=%s，腐蚀=%s，开箱=%s，自动地图=%s，交易船=%s，卡住自动恢复=%s' % (
            on('mainEnabled'), on('autoDepositUnsynthable'), on('autoCorrosion'), on('autoOpenBoxes'),
            on('autoPlagueMapEnabled'), on('autoTradeShip'), on('autoRecoverGame')))
        if needs_prices(cfg):
            cond = ['%s ≥ ¥%.2f' % (dict(PRICE_BASIS)[cfg['tradePriceBasis']], cfg['autoTradeShipMinPriceCny'])]
            if cfg.get('tradeRequireBuyOrder'):
                cond.append('有人求购')
            if cfg.get('tradeMinBuyCny'):
                cond.append('求购价 ≥ ¥%.2f' % cfg['tradeMinBuyCny'])
            if cfg.get('tradeMinVolume'):
                cond.append('24 小时成交 ≥ %s 件' % cfg['tradeMinVolume'])
            if cfg.get('tradeKeepSoulstones'):
                cond.append('灵魂石不上船')
            self.logger(('交易船条件：' if cfg.get('autoTradeShip') else '交易船关着，但符合这些条件的物品照样不合成、不腐蚀：') +
                        '，'.join(cond) + ('' if cfg.get('tradeProtectQualified', True) else '（没开保护，照常合成、腐蚀）'))
        if cfg.get('craftFrozenOrb'):
            self.logger('专做：有皮革和铜块就做 Lv.10~20 副武器，碰至宝冰冻法球；这两种材料只留给它，做出的至宝冰冻法球不合成、不腐蚀')
        if cfg.get('craftAbundance'):
            self.logger('制作：材料够就做 丰饶灵魂石 - %s（空灵魂石 1 个、碎片 %d 个，耗金币）' % (
                STAGE_DIFFICULTIES[cfg['craftAbundanceDifficulty']], STONE_SHARD_NEED[cfg['craftAbundanceDifficulty']]))
        if cfg.get('autoCraft'):
            self.logger('制作：%s及以下的矿石、锭先做成装备再腐蚀（这些材料不合成、不进材料箱）' % GRADES[cfg['craftMaxGrade']])
        if corrodes_crafted(cfg):
            self.logger('腐蚀：自己做的低级装备，%s及以下的也腐蚀；上锁的、市场价 ≥ ¥%.2f 或查不到价的、和身上装备差不到 30 级的都留着' % (
                GRADES[cfg['corrosionCraftedMaxGrade']], cfg['autoTradeShipMinPriceCny']))
        if cfg.get('guildAltar'):
            self.logger('公会祭坛：每 %d 分钟看一次，%s，到领奖时间 1 分钟后自动领' % (
                runtime_config(cfg)['liteAltarIntervalMinutes'], '没打过的 Boss 自动去打，带公会助战' if cfg.get('guildAltarFight') else 'Boss 自己打'))
            if cfg.get('guildAltarFight') and cfg['guildAltarHelpers']:
                self.logger('公会祭坛：指定助战 %s；都用不了时%s' % (
                    '、'.join(p['name'] for p in cfg['guildAltarHelpers']), dict(HELPER_BUSY_MODES)[helper_busy_mode(cfg)]))
        if cfg.get('bossFight'):
            names = [name for key, name in BOSS_TARGETS if cfg['bossTargets'][key]]
            self.logger('自动打 Boss：%s，每种留 %d 个灵魂石，多出来的去打 3-10' % (
                '、'.join(names) or '一种都没选，不会打', runtime_config(cfg)['liteBossKeep']))
        if cfg.get('bossSwap') and cfg['bossLoadouts']:
            self.logger('打 Boss 换装：进 3-10 和公会 Boss 前换上记下的那套，打完换回（%s）' % loadout_text(cfg['bossLoadouts'])[4:])

    def on_stop(self):
        self.ctl.cmds.put(('stop', None))

    def on_apply(self):
        self.ctl.cmds.put(('apply', self.collect()))
        self.update_synth_hint()
        self.logger('设置已保存。')

    def on_close(self):
        try:
            self.collect()
        except Exception:
            pass
        self.tray.hide()
        self.ctl.cmds.put(('quit', None))
        self.after(800, self.destroy)

    def on_release_page(self):
        os.startfile(self.updater.release['page'] if self.updater.release else updater.PAGE_PREFIX + 'latest')

    def on_update(self):
        if self.updater.can_install():
            self.updater.install()
        else:   # 从源码运行，或者那一版没有能核对的文件
            self.on_release_page()

    def render_update(self):
        u = self.updater
        if u.state == 'ready':
            if self.reopen is None:
                self.reopen = ['--start'] if self.ctl.enabled else []
                self.on_close()
            return
        u.tick(self.vars['autoUpdateCheck'].get())
        self.update_note.configure(text=u.text)
        busy = u.state in ('checking', 'downloading')
        self.check_button.configure(state='disabled' if busy else 'normal')
        if u.state in ('found', 'downloading'):
            self.update_button.configure(state='disabled' if busy else 'normal', text=(
                '正在更新…' if busy else ('更新到 v%s' if u.can_install() else '下载 v%s') % u.release['version']))
            self.update_button.pack(side='right')
        else:
            self.update_button.pack_forget()

    def on_minimize(self, event):
        """勾了“最小化到托盘”：最小化时从任务栏拿掉，只留托盘图标。图标放不出来就照旧留在任务栏。"""
        if event.widget is self and self.state() == 'iconic' and self.vars['minimizeToTray'].get() and self.tray.show():
            self.withdraw()

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        self.tray.hide()

    def pump_tray(self):
        try:
            while True:
                name = self.tray.events.get_nowait()
                {'show': self.show_window, 'start': self.on_start, 'stop': self.on_stop, 'quit': self.on_close}[name]()
        except queue.Empty:
            pass
        self.after(200, self.pump_tray)

    def pump(self):
        lines = []
        try:
            while len(lines) < 200:
                lines.append(self.logger.q.get_nowait())
        except queue.Empty:
            pass
        if lines:
            self.log_text.configure(state='normal')
            follow = self.log_text.yview()[1] >= 0.999   # 往上翻着看时不拽回底部
            self.log_text.insert('end', '\n'.join(lines) + '\n', 'line')
            total = int(self.log_text.index('end-1c').split('.')[0])
            if total > 800:
                self.log_text.delete('1.0', '%d.0' % (total - 800))
            if follow:
                self.log_text.see('end')
            self.log_text.configure(state='disabled')
        try:
            while True:
                self.save_loadout(*self.ctl.loadouts.get_nowait())
        except queue.Empty:
            pass
        try:
            while True:
                self.save_members(self.ctl.members.get_nowait())
        except queue.Empty:
            pass
        if self.history.guild_changed and self.on_show.get(self.nb.select()) == self.refresh_guild:
            self.refresh_guild()
        self.render_status()
        self.render_update()
        self.after(500, self.pump)

    def render_status(self):
        rows = []
        for pid, s in sorted(self.ctl.status_snapshot.items()):
            if 'error' in s:
                rows.append('进程 %d：%s' % (pid, s['error']))
                continue
            acc = (s.get('account') or {}).get('displayName') or ''
            dep, cor = s.get('deposit') or {}, s.get('corrosion') or {}
            box, plague, syn = s.get('box') or {}, s.get('plague') or {}, s.get('synthesis') or {}
            trade = s.get('trade') or {}
            craft = s.get('craft') or {}
            rows.append('进程 %d %s｜%s｜背包 %s/%s，仓库 %s 格｜合成 %s 次，存仓 %s 次，腐蚀 %s 次' % (
                pid, acc, '运行中' if s.get('running') else '未运行',
                s.get('backpack', '?'), s.get('backpackCapacity', '?'), s.get('stash', '?'),
                syn.get('count', 0), dep.get('count', 0), cor.get('count', 0)) +
                ('，交易船 %s 件' % trade.get('count', 0) if trade.get('enabled') else '') +
                ('，制作 %s 件' % craft.get('count', 0) if craft.get('enabled') else ''))
            if s.get('pollution', -1) >= 0:
                rows.append('  污染度：%s%s' % (s['pollution'], {'plague': '，目标瘟疫之地', 'normal': '，目标普通图'}.get(s.get('mapWant'), '')))
            if syn.get('paused'):
                rows.append('  合成已暂停：%s' % syn['paused'])
            ms = s.get('materialStash') or {}
            for label, part in (('合成', syn), ('存仓', dep), ('材料箱', ms), ('腐蚀', cor), ('开箱', box), ('地图', plague),
                                ('交易船', trade), ('制作', craft), ('祭坛', s.get('altar') or {}), ('打 Boss', s.get('boss') or {}), ('换装', s.get('loadout') or {})):
                if part.get('last'):
                    last = str(part['last'])
                    rows.append('  %s：%s' % (label, last[len(label) + 1:] if last.startswith(label + '：') else last))
        if not rows:
            rows = ['正在自动重启游戏，进度看日志。' if self.ctl.restart_pending
                    else '没有连接到游戏。先启动游戏再点“开始”。' if self.ctl.enabled else '未开始。']
        text = '\n'.join(rows)
        if getattr(self, '_last_status', None) != text:
            self._last_status = text
            top = self.status_text.yview()[0]   # 正在往下翻时，刷新后留在原处
            self.status_text.configure(state='normal')
            self.status_text.delete('1.0', 'end')
            for i, line in enumerate(rows):
                self.status_text.insert('end', ('\n' if i else '') + line.strip(), 'item' if line.startswith('  ') else 'head')
            self.status_text.configure(state='disabled')
            self.status_text.yview_moveto(top)
        self.state_label.configure(text='运行中' if self.ctl.enabled else '已停止')


if __name__ == '__main__':
    if not tray.show_hidden_app():   # 藏在托盘里的那个还在跑就叫它出来，不开第二个抢着操作
        app = App()
        app.mainloop()
        if app.reopen is not None:   # 等自己收拾完、脚本从游戏里撤出来再开新的
            updater.launch(app.updater.exe, app.reopen)
