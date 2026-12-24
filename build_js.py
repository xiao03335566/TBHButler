# -*- coding: utf-8 -*-
"""从原版 TBH助手.exe 里取出游戏内脚本，打上防卡补丁，生成 tbh_butler.js。

用法：python build_js.py 原版TBH助手.exe的路径

原版卡游戏的根源：脚本在 EventSystem.Update 上挂了一个“每帧进 JS”的钩子。
Frida 的 JS 运行时同一时刻只能被一个线程占用，所以只要脚本线程在干活
（定时扫描、状态查询、垃圾回收……），游戏主线程每一帧都要排队等它，表现就是
游戏掉帧、越跑越卡，而电脑本身并不卡。

补丁做的事：
1. 每帧钩子换成原生 C 闸门：队列为空或未到执行时间时直接返回，完全不进 JS；
   只有真的有存仓/腐蚀动作要在主线程执行时，才调一次 JS。
2. 去掉没用的常驻定时器（状态文件转储、交易船探针、启动诊断）；开箱结果监听
   只在开了自动开箱时才装。
3. 其余逻辑保持原样，功能开关由 tbh_butler.py 控制，只开存仓、腐蚀、开箱、自动地图、合成。
4. 合成、存仓、腐蚀之间的协调写在 FOOTER_JS 里（覆盖原函数，不改原文）。
"""
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
JS_NAME = 'auto_synthesis_frida.js'


def extract_js(exe_path):
    return extract_file(exe_path, JS_NAME).decode('utf-8').replace('\r\n', '\n')


def extract_file(exe_path, wanted):
    data = open(exe_path, 'rb').read()
    magic = b'MEI\014\013\012\013\016'
    pos = data.rfind(magic)
    if pos < 0:
        raise SystemExit('不是 PyInstaller 打包的程序：' + exe_path)
    _, pkglen, tocoff, toclen, _, _ = struct.unpack('!8sIIii64s', data[pos:pos + 88])
    start = pos + 88 - pkglen
    toc = data[start + tocoff:start + tocoff + toclen]
    i = 0
    while i < len(toc):
        esz, epos, csz, _, cflag, _ = struct.unpack('!iIIIBc', toc[i:i + 18])
        name = toc[i + 18:i + esz].rstrip(b'\0').decode('utf-8', 'replace')
        i += esz
        if name == wanted:
            blob = data[start + epos:start + epos + csz]
            return zlib.decompress(blob) if cflag else blob
    raise SystemExit('exe 里没找到 ' + wanted)


def build_items(exe_path):
    """物品字典精简成 {物品ID: [中文名, 分类, 固定品级]}，给掉落记录显示名字用。"""
    import json
    src = json.loads(extract_file(exe_path, 'taskbarhero_items_i18n.json').decode('utf-8'))['items']
    out = {}
    for item_id, v in src.items():
        t = v.get('type')
        if t == 'GEAR':
            cat = '首饰' if item_id.startswith('6') else '装备'
        elif t == 'MATERIAL':
            cat = '材料'
        elif t in ('RELIC', 'RELIQUARY'):
            cat = '圣物'
        else:
            cat = '其他'
        out[item_id] = [v.get('zh') or v.get('en') or item_id, cat, v.get('gradeZh') or '']
    path = os.path.join(HERE, 'items.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print('已生成', path, len(out), '个物品')
    # Steam 市场名（TBH Index 按它给价格）：装备是“英文名 (品级) A/B/C”，A/B/C 看物品键末位；
    # 材料是英文名，个别带“ (品级)”，两种都列上，查价时取先对上的。
    market = {}
    for item_id, v in src.items():
        if not v.get('tradable') or not v.get('en'):
            continue
        en, grade = v['en'], str(v.get('grade') or '').title()
        if v.get('type') == 'GEAR':
            edition = {'1': 'A', '2': 'B', '3': 'C'}.get(item_id[-1])
            if edition and grade:
                market[item_id] = ['%s (%s) %s' % (en, grade, edition)]
        else:
            market[item_id] = [en] + (['%s (%s)' % (en, grade)] if grade else [])
    path = os.path.join(HERE, 'market.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(market, f, ensure_ascii=False, separators=(',', ':'))
    print('已生成', path, len(market), '个可交易物品')


GATE_JS = r'''
// ==== TBH Butler: 原生每帧闸门（替代每帧进 JS 的钩子）====
var g_liteGate = null;
function tbhLiteGateSync() {
    if (!g_liteGate) return;
    var head = g_queue.length ? g_queue[0] : null;
    if (!head) { g_liteGate.flag.writeS32(0); return; }
    var at = Number(head.deferUntil || 0);
    try { at = Math.max(at, Number(serverRequestWaitUntil(head) || 0)); } catch (e) {}
    g_liteGate.notBefore.writeS64(at > Date.now() ? at : 0);
    g_liteGate.flag.writeS32(1);
}
function tbhLiteAttachGate(target, callbacks) {
    var mem = Memory.alloc(16);
    var flag = mem, notBefore = mem.add(8);
    flag.writeS32(0); notBefore.writeS64(0);
    var cb = new NativeCallback(function () {
        try { callbacks.onEnter.call({}); } catch (e) {}
        tbhLiteGateSync();
    }, 'void', []);
    var cm = new CModule(
        'extern volatile int liteFlag;\n' +
        'extern volatile long long liteNotBefore;\n' +
        'extern void liteDispatch(void);\n' +
        'extern void liteNow(unsigned long long *);\n' +
        'void onEnter(void *ic) {\n' +
        '  if (!liteFlag) return;\n' +
        '  long long nb = liteNotBefore;\n' +
        '  if (nb) { unsigned long long ft; liteNow(&ft);\n' +
        '    long long ms = (long long)(ft / 10000ULL) - 11644473600000LL;\n' +
        '    if (ms < nb) return; }\n' +
        '  liteDispatch();\n' +
        '}\n', {
            liteFlag: flag,
            liteNotBefore: notBefore,
            liteDispatch: cb,
            liteNow: Process.getModuleByName('kernel32.dll').getExportByName('GetSystemTimeAsFileTime')
        });
    var listener = Interceptor.attach(target, cm);
    g_liteGate = { flag: flag, notBefore: notBefore, cb: cb, cm: cm, listener: listener };
    // 队列有新任务时打开闸门。只在脚本线程跑，闸门关着时游戏主线程不会等它。
    setInterval(tbhLiteGateSync, 100);
    tbhLiteGateSync();
    return listener;
}
'''


FOOTER_JS = r'''
// ==== TBH Butler: 精简状态接口 ====
var g_liteAccount = null;
rpc.exports.litestatus = function () {
    if (!g_liteAccount) { try { g_liteAccount = readAccountIdentity(); } catch (e) {} }
    var c = g_lastSourceCounts || {};
    return JSON.stringify({
        pid: Process.id,
        account: g_liteAccount,
        running: !!g_running,
        queue: g_queue.length,
        gate: g_liteGate ? g_liteGate.flag.readS32() : -1,
        backpack: c.backpack, backpackCapacity: c.backpackCapacity, stash: c.stash,
        scanMs: g_lastScanDurationMs,
        deposit: { count: g_depositCount, last: String(g_lastDepositResult || ''), queued: !!g_depositQueued },
        materialStash: { enabled: liteSweepActive(), moved: g_liteSweep.moved, last: g_liteSweep.last },
        corrosion: { count: g_corrosionCount, last: String(g_corrosionLastResult || ''),
            pending: !!g_corrosionPending, nextCheckAt: g_corrosionNextCheckAt },
        box: { enabled: !!g_autoOpenBoxes, boxes: g_lastBoxCount, attempts: g_boxAttemptCount,
            last: String(g_lastBoxOpenResult || '') },
        plague: { enabled: !!g_autoPlagueMapEnabled, last: String(g_autoPlagueLastResult || '') },
        trade: { enabled: !!g_autoTradeShipEnabled, count: g_tradeShipCount,
            last: g_autoTradeShipEnabled ? String(g_lastTradeShipResult || '') : '',
            prices: g_marketPriceItemCount, protectedKeys: g_liteTrade.protectedKeys },
        craft: { enabled: !!g_liteCraft.enabled, count: g_liteCraft.count, last: g_liteCraft.last,
            busy: liteCraftBusy() },
        pollution: g_liteMapPollution,
        mapWant: g_liteMapWant,
        synthesis: { enabled: !!g_synthesisEnabled, mode: g_executeMode, count: g_liteSynthesisDone,
            paused: String(g_synthesisPauseReason || ''), last: String(g_lastResult || '') }
    });
};

// ==== TBH Butler: 合成、存仓、腐蚀互不抢物品 ====
// 原版的三个问题：
// 1. 腐蚀按品级上限销毁物品时不管合成正在攒的同类物品，两边品级范围重叠就互相抢。
//    这里改成按类别分界：某类开了腐蚀，合成只做这类里高于腐蚀上限的品级。
// 2. 存仓一次只搬一件，跨很多轮；合成只在“存仓任务已入队”时让路，批次中间会插进来，
//    游戏自动填充拿到刚被搬走或正要搬走的物品，核验失败后整个合成被停掉。
//    这里改成存仓批次进行中合成不开新批次，并且存仓不碰正在合成的物品。
// 3. 有活要干（存仓批次、合成待确认、队列非空）时周期缩到 2 秒，不再一件物品等一整个周期。
var g_liteSynthesisDone = 0;
var g_liteSynthesisWaitSince = 0;

function liteSynthesisMinimumGrade(categoryKey) {
    if (!g_autoCorrosionEnabled) return 0;
    var rule = g_corrosionCategoryRules[categoryKey];
    if (!rule || rule.enabled !== true) return 0;
    return Math.max(0, Math.min(9, Number(rule.maxGrade) || 0)) + 1;
}

synthesisMinimumGrade = function () { return 0; };

synthesisGradeRejection = function (row, categoryKey, maxGrades) {
    var minimum = liteSynthesisMinimumGrade(categoryKey);
    if (minimum > 8) return '这类物品的腐蚀品级已覆盖全部可合成品级';
    if (minimum > 0 && (row.gradeValue == null || !Number.isFinite(Number(row.gradeValue)))) {
        return '无法确认物品品级高于腐蚀范围';
    }
    if (row.gradeValue != null && Number(row.gradeValue) < minimum) return '物品品级属于腐蚀范围';
    maxGrades = maxGrades || g_maxGrades;
    if (row.gradeValue != null && maxGrades[categoryKey] != null &&
            Number(row.gradeValue) > Number(maxGrades[categoryKey])) return '物品超过品级上限';
    return '';
};

function liteSynthesisBusy() {
    return !!(g_pendingSynthesisSignature || g_synthesisBatchQueued || g_synthesisCleanupQueued);
}

function liteSynthesisHeldUid(uid) {
    if (!liteSynthesisBusy()) return false;
    uid = String(uid);
    var batches = [g_pendingSynthesisBatch, g_synthesisBatchQueued ? g_lastBatch : null];
    for (var b = 0; b < batches.length; b++) {
        var list = batches[b] && batches[b].candidates || [];
        for (var i = 0; i < list.length; i++) if (String(list[i].uid) === uid) return true;
    }
    return false;
}

var liteOrigAutoDepositCandidate = autoDepositCandidate;
autoDepositCandidate = function (row) {
    return liteOrigAutoDepositCandidate(row) && !liteSynthesisHeldUid(row.uid);
};
var liteOrigFullBagCandidate = currentFullBackpackDepositCandidate;
currentFullBackpackDepositCandidate = function (row) {
    return liteOrigFullBagCandidate(row) && !liteSynthesisHeldUid(row.uid);
};

var liteOrigRunAutoPass = runAutoPass;
runAutoPass = function (reason, scannedRows) {
    // 合成自己的确认、清栏流程照常走；只是不在存仓批次中间开新批次
    // 存仓卡住（比如一直重试）超过 5 分钟就不再等，免得合成被饿死
    if (g_synthesisEnabled && !liteSynthesisBusy() &&
            (g_depositBatchActive || g_depositQueued || g_depositPending)) {
        if (!g_liteSynthesisWaitSince) g_liteSynthesisWaitSince = Date.now();
        if (Date.now() - g_liteSynthesisWaitSince < 300000) {
            g_lastResult = '存仓批次进行中，完成后再合成';
            return g_lastResult;
        }
    } else {
        g_liteSynthesisWaitSince = 0;
    }
    return liteOrigRunAutoPass(reason, scannedRows);
};

var liteOrigRememberConsumed = rememberConsumedSynthesisBatch;
rememberConsumedSynthesisBatch = function (batch) {
    g_liteSynthesisDone++;
    return liteOrigRememberConsumed(batch);
};

var g_liteScanJitterMs = 0;
function liteScanJitter() {
    return Math.floor(Math.random() * (g_liteScanJitterMs + 1));
}

var liteOrigCyclePass = runAutomationCyclePass;
runAutomationCyclePass = function () {
    var next = liteOrigCyclePass();
    var busy = g_depositBatchActive || g_depositQueued || g_queue.length || liteSynthesisBusy() ||
        (g_synthesisEnabled && g_executeMode === 'native' && !g_lastSynthesisNoBatch);
    return busy ? Math.min(next, 2000) : next;
};

// 开箱产物里装备的品级：游戏回包只带物品 ID，品级从开箱日志或运行时物品缓存补上
function liteEnrichProduced(rows, logRows) {
    rows = (rows || []).map(function (r) { return Object.assign({}, r); });
    var pool = (logRows || []).map(function (r) { return Object.assign({}, r); });
    var cache = null;
    rows.forEach(function (row) {
        if (row.grade) return;
        for (var i = 0; i < pool.length; i++) {
            var log = pool[i];
            if (log.itemId === row.itemId && log.count > 0 && log.grade) {
                row.grade = log.grade; row.gradeValue = log.gradeValue; log.count -= row.count || 1;
                return;
            }
        }
        try {
            if (!cache) cache = getLocalItemInfoCache();
            var c = cache[String(row.itemKey)];
            if (c && c.grade != null && c.grade >= 0) { row.gradeValue = c.grade; row.grade = gradeZh(c.grade); }
        } catch (e) {}
    });
    return rows;
}

// ==== TBH Butler: 只存进已解锁的仓库 ====
// 原版在当前游戏构建里自己从 7 页共 343 格挑第一个空格，没看这一页解没解锁，前面的页满了就会存进
// 没解锁的仓库，玩家拿不出来。存档里每格的 IsUnLock 不能用，游戏加载时一律写成 1。
// 这里用游戏自己算已解锁页数的 Stash.lau()：基础页 + 符文给的 UnlockStashPageCount + DLC 页。
// 它要查符文和 DLC，只在游戏主线程（存仓任务里）调用；读不到就报错不存，不退回 7 页。
var LITE_STASH_PAGES = { rva: 0xa7ada0, className: 'Stash', methodName: 'lau', argCount: 0 };
var g_liteStashPages = { method: null, count: 0 };

function liteReadStashPages() {
    var s = g_liteStashPages;
    if (!s.method) {
        var method = resolveCubeBridgeMethod(LITE_STASH_PAGES);
        verifyManagedMethodShape('Stash.lau', method, 'System.Int32', []);
        method.fn = new NativeFunction(method.ptr, 'int', ['pointer']);
        s.method = method;
    }
    var count = s.method.fn(s.method.mi) | 0;
    if (count < 1) throw new Error('读不到已解锁的仓库页数（' + count + '），先不存仓');
    count = Math.min(count, STASH_PAGE_COUNT);
    if (count !== s.count) depositLog('自动存仓：已解锁 ' + count + ' 个仓库，只往这些仓库里存。');
    s.count = count;
    return count;
}

var liteOrigOrderedStashTarget = orderedStashTarget;
orderedStashTarget = function (bridge) {
    if (!bridge.current) return liteOrigOrderedStashTarget.apply(this, arguments);
    scanInventory();
    var limit = liteReadStashPages() * STASH_PAGE_SIZE;
    var index = Number((g_lastSourceCounts || {}).firstEmptyStashIndex);
    // 满了只返回空，不设 g_depositRetryAt：那段时间会被当成“忙”，合成、腐蚀跟着停，就永远腾不出空位
    return Number.isInteger(index) && index >= 0 && index < limit ? stashTargetFromFlatIndex(index) : null;
};

function liteStashFullText() { return '已解锁的 ' + g_liteStashPages.count + ' 个仓库都满了'; }

// 仓库占用按已解锁的格子算；还没读到页数时按 343 格算，占用率偏低，只会少腐蚀
function liteStashUsage(counts) {
    counts = counts || {};
    var pages = g_liteStashPages.count;
    if (!pages) return { used: Math.max(0, Number(counts.stash) || 0), capacity: STASH_SLOT_COUNT };
    var used = (counts.stashByPage || []).slice(0, pages).reduce(function (sum, n) { return sum + n; }, 0);
    return { used: used, capacity: pages * STASH_PAGE_SIZE };
}

// ==== TBH Butler: 按污染度切图 ====
// 污染度 >= 进入值：去设定的瘟疫层（沿用原版瘟疫切图流程）；
// 污染度 <  离开值：回到用户记下的普通图。中间区间保持当前去向，避免来回切；
// 但中间区间里玩家自己从普通图进了瘟疫，就改成留在瘟疫，不拉回来。
var g_liteMapRule = { enabled: false, enter: 300, leave: 100, normalStageKey: 0 };
var g_liteMapWant = '';
var g_liteMapLeftPlague = false;   // 去向是普通图之后，确实看到过人不在瘟疫
var g_liteMapPollution = -1;
var g_liteMapPollutionAt = 0;
var g_liteNormalAwait = null;
var g_liteNormalQueued = false;
var g_liteNormalNextCheckAt = 0;
var g_liteMapLast = '';
var LITE_DIFF_NAMES = {0: '普通', 1: '噩梦', 2: '地狱', 3: '折磨'};

function liteStageName(stage) {
    if (!stage) return '未知';
    if (stage.stageType === 0) return (LITE_DIFF_NAMES[stage.difficulty] || '') + ' ' + stage.act + '-' + stage.stageNo;
    return fridaStageName(stage);
}

var liteOrigStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {};
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    g_liteScanJitterMs = cfg.scanJitterMs || 0;
    g_liteMapRule = {
        enabled: cfg.mapByPollution === true && (parseInt(cfg.normalStageKey, 10) || 0) > 0,
        enter: Math.max(0, Number(cfg.mapPollutionEnter) || 300),
        leave: Math.max(0, Number(cfg.mapPollutionLeave) || 0),
        normalStageKey: parseInt(cfg.normalStageKey, 10) || 0
    };
    if (g_liteMapRule.leave > g_liteMapRule.enter) g_liteMapRule.leave = g_liteMapRule.enter;
    g_liteMapWant = '';
    g_liteMapLeftPlague = false;
    g_liteMaterialFirst = cfg.materialStashFirst !== false;
    g_liteSweep.queued = false;
    g_liteSweep.await = null;
    g_liteNormalAwait = null;
    g_liteNormalQueued = false;
    g_liteNormalNextCheckAt = 0;
    return liteOrigStartLoop.apply(this, arguments);
};

function liteReadPollution() {
    var now = Date.now();
    if (now - g_liteMapPollutionAt < 5000) return g_liteMapPollution;
    g_liteMapPollutionAt = now;
    try { g_liteMapPollution = readCorrosionPollution(resolveCorrosionBridge()); }
    catch (e) { g_liteMapPollution = -1; }
    return g_liteMapPollution;
}

function liteNormalTarget() {
    var bridge = resolveAutoBossStageBridge();
    var cache = bridge.cacheByKey.fn(g_liteMapRule.normalStageKey, bridge.cacheByKey.mi);
    var stage = readAutoBossStageInfo(cache);
    if (!stage || stage.stageKey !== g_liteMapRule.normalStageKey)
        throw new Error('记下的普通图在游戏关卡缓存里找不到（key=' + g_liteMapRule.normalStageKey + '）');
    if (stage.stageType !== 0 || currentStageIsBossOrPumpkin(stage))
        throw new Error('记下的地图不是普通关卡：' + liteStageName(stage));
    return { bridge: bridge, cache: cache, stage: stage };
}

function liteMapSafeAt() {
    return Math.max(g_lastServerRequestAt + g_serverRequestSpacingMs,
        g_lastMapSwitchAt + g_mapSwitchMinimumIntervalMs);
}

function liteSetMapResult(text) {
    g_autoPlagueLastResult = text;
    if (text !== g_liteMapLast) {
        g_liteMapLast = text;
        channelLog('自动地图', text + '。');
    }
}

function liteRunNormalMapPass() {
    var now = Date.now();
    var current = null;
    try { current = currentAutoBossStage(); } catch (e) {}
    if (!current) return false;
    if (g_liteNormalAwait) {
        if (current.stageKey === g_liteNormalAwait.stageKey) {
            g_liteNormalAwait = null;
            liteSetMapResult('已回到普通图 ' + liteStageName(current) + '（污染度 ' + g_liteMapPollution + '）');
            return true;
        }
        if (now < g_liteNormalAwait.deadlineAt) return false;
        g_liteNormalAwait = null;
        g_liteNormalNextCheckAt = now + 5 * 60000;
        liteSetMapResult('回普通图未获游戏确认，仍在 ' + liteStageName(current) + '；5 分钟后再试（这个关卡可能还没解锁）');
        return false;
    }
    if (g_liteNormalQueued || g_liteNormalRoute || now < g_liteNormalNextCheckAt) return false;
    if (current.stageKey === g_liteMapRule.normalStageKey) {
        liteSetMapResult('污染度 ' + g_liteMapPollution + '，已在普通图 ' + liteStageName(current));
        g_liteNormalNextCheckAt = now + 10000;
        return false;
    }
    if (currentStageIsBossOrPumpkin(current) || g_bossReturnContext || g_eventDungeonContext) {
        liteSetMapResult('当前在 Boss 或活动关卡，等结束后再回普通图');
        return false;
    }
    if (now < liteMapSafeAt() || mapSwitchMutationBusy()) return false;
    var target;
    try { target = liteNormalTarget(); }
    catch (e) {
        liteSetMapResult('不能回普通图：' + chineseError(e));
        g_liteNormalNextCheckAt = now + 60000;
        return false;
    }
    if (!ensureUpdateHook()) return false;
    g_liteNormalQueued = true;
    g_queue.push({action: 'liteNormalStageSwitch', stageKey: target.stage.stageKey,
        expectedStageKey: current.stageKey, at: now});
    // 两个数之间也会走到这里（去向还是普通图，人却不在），别写成“低于下限”
    liteSetMapResult('污染度 ' + g_liteMapPollution + (g_liteMapPollution < g_liteMapRule.leave ?
        ' 低于 ' + g_liteMapRule.leave : ' 还没到 ' + g_liteMapRule.enter + '，去向仍是普通图') +
        '，准备从 ' + liteStageName(current) + ' 回到 ' + liteStageName(target.stage));
    return false;
}

// 在游戏主线程上执行；错误自己吞掉，不能落进原版的通用错误分支（那里会把合成停掉）
function liteProcessNormalStageSwitch(item) {
    g_liteNormalQueued = false;
    try {
        if (!g_running || !g_liteMapRule.enabled || g_liteMapWant !== 'normal') return;
        var current = currentAutoBossStage();
        if (!current || current.stageKey !== item.expectedStageKey) return;
        if (currentStageIsBossOrPumpkin(current) || g_bossReturnContext || g_eventDungeonContext) return;
        if (mapSwitchMutationBusy() || Date.now() < liteMapSafeAt()) {
            g_liteNormalQueued = true;
            item.deferUntil = Date.now() + 1000;
            g_queue.push(item);
            return;
        }
        if (fridaCurrentCombatState() === true) {
            item.combatWaitUntil = item.combatWaitUntil || Date.now() + 60000;
            if (Date.now() <= item.combatWaitUntil) {
                g_liteNormalQueued = true;
                item.deferUntil = Date.now() + 500;
                g_queue.push(item);
                g_autoPlagueLastResult = '等当前战斗结束后回普通图';
                return;
            }
        }
        var target = liteNormalTarget();
        // 直接调 xi.kxu 回普通图游戏不认（瘟疫里调用后原地不动）。改成和手动一样：
        // 打开传送门 → 选难度 → 选章 → 点关卡节点的“进入”按钮，全程走游戏自己的界面事件。
        var context = { stageKey: target.stage.stageKey, stage: target.stage,
            difficulty: target.stage.difficulty, act: target.stage.act,
            expectedStageKey: current.stageKey, startedAt: Date.now(), deadlineAt: Date.now() + 90000,
            difficultyAttempts: 0, tabAttempts: 0, closeAttempts: 0 };
        g_liteNormalRoute = context;
        g_autoPlagueLastResult = '正在通过传送门回到普通图 ' + liteStageName(target.stage);
        liteQueueNormalRoute(context, 'open', 0);
    } catch (e) {
        g_liteNormalNextCheckAt = Date.now() + 60000;
        liteSetMapResult('回普通图失败：' + chineseError(e) + '；1 分钟后再试');
    }
}

// ---- 传送门界面路线（照原版瘟疫切图的界面路线写，目标换成普通关卡节点）----
var g_liteNormalRoute = null;
function liteQueueNormalRoute(context, phase, delayMs) {
    context.phase = phase;
    g_queue.push({action: 'liteNormalUiRoute', context: context, phase: phase,
        at: Date.now(), deferUntil: Date.now() + Math.max(0, delayMs || 0)});
}
function liteNormalRouteNodes(view, stageKey) {
    var info = classInfo('TaskbarHero.UI', 'UI_Portal');
    var found = null;
    Object.keys(info.fieldTypes).forEach(function (name) {
        if (found || info.fieldTypes[name] !== 'System.Collections.Generic.List<TaskbarHero.StageNode>') return;
        var list = view.portal.add(info.fields[name]).readPointer();
        if (isBadPtr(list)) return;
        var items = list.add(16).readPointer(), size = Math.min(64, list.add(24).readS32());
        for (var i = 0; i < size && !found; i++) {
            var node = items.add(32 + i * 8).readPointer();
            if (isBadPtr(node)) continue;
            var stage = null;
            try { stage = readAutoBossStageInfo(plagueUiObjectField(node, 'bgoq', false)); } catch (e) {}
            if (stage && stage.stageKey === stageKey && plagueUiActive(plagueUiGameObject(node)))
                found = node;
        }
    });
    return found;
}
function liteCloseNormalRoute(context) {
    context.closeAttempts++;
    try {
        var view = plagueUiView();
        if (context.openedByHelper && plagueUiActive(view.portalObject))
            plagueUiClick(plagueUiObjectField(view.portal, 'button_Close', true), '传送门关闭');
    } catch (e) {
        context.failureReason = (context.failureReason ? context.failureReason + '；' : '') + '传送门收尾失败：' + chineseError(e);
    }
    liteQueueNormalRoute(context, 'finalize', 500);
}
function liteFinishNormalRoute(context) {
    if (context.openedByHelper && context.closeAttempts < 2) {
        try { if (plagueUiActive(plagueUiView().portalObject)) { liteCloseNormalRoute(context); return; } } catch (e) {}
    }
    try { restorePlagueUiMask(context); } catch (e) { channelLog('自动地图', '传送门显示状态恢复失败：' + chineseError(e)); }
    if (g_liteNormalRoute === context) g_liteNormalRoute = null;
    g_lastServerRequestAt = Math.max(g_lastServerRequestAt, Date.now());
    if (context.failureReason) {
        g_liteNormalNextCheckAt = Date.now() + 5 * 60000;
        liteSetMapResult('回普通图失败：' + context.failureReason + '；5 分钟后再试');
    } else {
        g_liteNormalNextCheckAt = Date.now() + 10000;
        liteSetMapResult('已回到普通图 ' + liteStageName(context.stage) + (g_liteMapPollution >= 0 ? '（污染度 ' + g_liteMapPollution + '）' : ''));
    }
}
function liteFailNormalRoute(context, error) {
    if (!context.failureReason) context.failureReason = (typeof error === 'string') ? error : chineseError(error);
    liteCloseNormalRoute(context);
}
function liteProcessNormalUiRoute(item) {
    var context = item && item.context;
    if (!context || (g_liteNormalRoute !== context && item.phase !== 'finalize')) return;
    try {
        if (item.phase === 'finalize') { liteFinishNormalRoute(context); return; }
        if (!g_running) { liteFailNormalRoute(context, '助手已停止'); return; }
        if (Date.now() > context.deadlineAt) { liteFailNormalRoute(context, '游戏界面等待超时（' + item.phase + '）'); return; }
        var bridge = resolvePlagueUiBridge(), view = plagueUiView();
        var portalInfo = classInfo('TaskbarHero.UI', 'UI_Portal');
        if (item.phase === 'open') {
            context.openedByHelper = !plagueUiActive(view.portalObject);
            maskPlagueUi(context, view);
            if (context.openedByHelper) {
                var main = plagueUiObjectField(view.manager, 'ui_main', true);
                plagueUiClick(plagueUiObjectField(main, 'button_Portal', true), '传送门');
            }
            liteQueueNormalRoute(context, 'prepare', 500);
            return;
        }
        var guard = plagueUiObjectField(view.portal, 'm_abuseGuardPopup', false);
        if (plagueUiActive(guard)) { liteFailNormalRoute(context, '游戏传送频率限制正在生效'); return; }
        if (!plagueUiActive(view.portalObject)) { liteFailNormalRoute(context, '游戏传送门没有打开'); return; }
        if (item.phase === 'prepare') {
            var diff = view.portal.add(portalInfo.fields.m_currentStageDifficulty).readS32();
            if (diff !== context.difficulty) {
                var choices = readIntListOrArray(view.portal.add(portalInfo.fields.bktk).readPointer(), 16);
                var index = choices.indexOf(context.difficulty);
                if (index < 0) { liteFailNormalRoute(context, '目标难度还没解锁'); return; }
                if (context.difficultyAttempts++ >= 3) { liteFailNormalRoute(context, '游戏难度下拉框没有切过去'); return; }
                plagueUiInvoke(bridge.dropdownValue, plagueUiObjectField(view.portal, 'stagetDiff_dropDown', true), [index]);
                liteQueueNormalRoute(context, 'prepare', 400);
                return;
            }
            var elements = plagueUiObjectField(view.portal, 'plaguelandsElements', false);
            var act = view.portal.add(portalInfo.fields.currentAct).readS32();
            if (act !== context.act || plagueUiActive(elements) || !liteNormalRouteNodes(view, context.stageKey)) {
                var tabsField = Object.keys(portalInfo.fieldTypes).filter(function (name) {
                    return portalInfo.fieldTypes[name] === 'System.Collections.Generic.Dictionary<System.Int32,ActSlot>'; })[0];
                if (!tabsField) { liteFailNormalRoute(context, '传送门章节页签缺失'); return; }
                var tab = intPointerDictionaryRows(view.portal.add(portalInfo.fields[tabsField]).readPointer(), 100)
                    .filter(function (row) { return row.key === context.act; })[0];
                if (!tab || isBadPtr(tab.value)) { liteFailNormalRoute(context, '第 ' + context.act + ' 章页签还没解锁'); return; }
                if (context.tabAttempts++ >= 3) { liteFailNormalRoute(context, '传送门里找不到 ' + liteStageName(context.stage)); return; }
                var tabButton = plagueUiObjectField(tab.value, 'btn', false);
                if (isBadPtr(tabButton)) tabButton = plagueUiObjectField(tab.value, 'button_toggle', true);
                plagueUiClick(tabButton, '章节页签');
                liteQueueNormalRoute(context, 'prepare', 400);
                return;
            }
            liteQueueNormalRoute(context, 'enter', 200);
            return;
        }
        if (item.phase === 'enter') {
            var current = currentAutoBossStage();
            if (!current || current.stageKey !== context.expectedStageKey) { liteFailNormalRoute(context, '当前地图已经变了，取消本次'); return; }
            if (currentStageIsBossOrPumpkin(current) || g_bossReturnContext || g_eventDungeonContext) { liteFailNormalRoute(context, '进入了 Boss 或活动关卡'); return; }
            if (fridaCurrentCombatState() === true) { liteQueueNormalRoute(context, 'enter', 500); return; }
            var node = liteNormalRouteNodes(view, context.stageKey);
            if (!node) { liteFailNormalRoute(context, '传送门里找不到 ' + liteStageName(context.stage)); return; }
            var button = plagueUiObjectField(node, 'button_Enter', true);
            if (!plagueUiInvoke(bridge.interactable, button)) { liteFailNormalRoute(context, liteStageName(context.stage) + ' 现在点不了（可能还没解锁）'); return; }
            recordMapSwitchDispatch();
            plagueUiClick(button, '关卡进入');
            context.deadlineAt = Date.now() + 45000;
            g_autoPlagueLastResult = '已点传送门里的 ' + liteStageName(context.stage) + '，等游戏切过去';
            liteQueueNormalRoute(context, 'verify', 500);
            return;
        }
        if (item.phase === 'verify') {
            var observed = null;
            try { observed = activeStageManagerStageInfo(); } catch (e) {}
            if (!observed) try { observed = currentAutoBossStage(); } catch (e) {}
            if (observed && observed.stageKey === context.stageKey) { liteCloseNormalRoute(context); return; }
            liteQueueNormalRoute(context, 'verify', 500);
            return;
        }
        liteFailNormalRoute(context, '未知步骤 ' + item.phase);
    } catch (e) {
        try { liteFailNormalRoute(context, e); }
        catch (e2) {
            if (g_liteNormalRoute === context) g_liteNormalRoute = null;
            g_liteNormalNextCheckAt = Date.now() + 5 * 60000;
            liteSetMapResult('回普通图失败：' + chineseError(e));
        }
    }
}
var liteOrigMapSwitchBusy = mapSwitchMutationBusy;
mapSwitchMutationBusy = function () { return !!g_liteNormalRoute || liteOrigMapSwitchBusy.apply(this, arguments); };

var liteOrigPlaguePass = runAutoPlagueMapPass;
runAutoPlagueMapPass = function () {
    if (!g_liteMapRule.enabled || !g_autoPlagueMapEnabled || !g_running) return liteOrigPlaguePass.apply(this, arguments);
    if (g_liteNormalRoute) return false;   // 回普通图的传送门操作还没走完
    // 原版瘟疫切图做到一半时让它做完
    if (g_autoPlagueUiRoute || g_autoPlagueSwitchQueued || g_autoPlagueAwaitingStage || g_autoPlaguePortalCloseQueued)
        return liteOrigPlaguePass.apply(this, arguments);
    var pollution = liteReadPollution();
    if (pollution < 0) {
        liteSetMapResult('读不到污染度，暂不切图');
        return false;
    }
    var before = g_liteMapWant, entered = false;
    if (pollution >= g_liteMapRule.enter) g_liteMapWant = 'plague';
    else if (pollution < g_liteMapRule.leave) g_liteMapWant = 'normal';
    else if (!g_liteMapWant) {
        var cur = null;
        try { cur = currentAutoBossStage(); } catch (e) {}
        g_liteMapWant = cur && cur.stageType === 2 ? 'plague' : 'normal';
    } else if (g_liteMapWant === 'normal' && g_liteMapLeftPlague && !g_liteNormalAwait) {
        // 看到过人在别处、现在又在瘟疫，而小管家没切过：是玩家自己进去的。
        // 没看到过人离开，说明是还没来得及回普通图，不能算
        var here = null;
        try { here = currentAutoBossStage(); } catch (e) {}
        if (here && here.stageType === 2) { g_liteMapWant = 'plague'; entered = true; }
    }
    if (g_liteMapWant !== 'normal') g_liteMapLeftPlague = false;
    else if (!g_liteMapLeftPlague) {
        var seen = null;
        try { seen = currentAutoBossStage(); } catch (e) {}
        g_liteMapLeftPlague = !!seen && seen.stageType !== 2;
    }
    if (before !== g_liteMapWant) {
        g_autoPlagueNextCheckAt = 0;   // 去向变了马上检查，不等 7 分钟
        g_liteNormalNextCheckAt = 0;
        channelLog('自动地图', entered ? '污染度 ' + pollution + '，你自己进了瘟疫之地，就留在瘟疫，降到 ' +
            g_liteMapRule.leave + ' 以下再回普通图。' :
            '污染度 ' + pollution + '，目标改为' + (g_liteMapWant === 'plague' ? '瘟疫之地' : '普通图') + '。');
    }
    if (g_liteMapWant === 'plague') return liteOrigPlaguePass.apply(this, arguments);
    return liteRunNormalMapPass();
};

// 普通关卡 key = (难度+1)*1000 + 章*100 + 关；用游戏缓存核对，对不上就不认
rpc.exports.litefindstage = function (difficulty, act, stageNo) {
    var key = (Number(difficulty) + 1) * 1000 + Number(act) * 100 + Number(stageNo);
    try {
        var bridge = resolveAutoBossStageBridge();
        var stage = readAutoBossStageInfo(bridge.cacheByKey.fn(key, bridge.cacheByKey.mi));
        if (!stage || stage.stageKey !== key || stage.difficulty !== Number(difficulty) ||
                stage.act !== Number(act) || stage.stageNo !== Number(stageNo))
            return JSON.stringify({ ok: false, reason: '游戏里没有这个关卡' });
        if (stage.stageType !== 0 || currentStageIsBossOrPumpkin(stage))
            return JSON.stringify({ ok: false, reason: '这是 Boss 关，不能当普通图', stage: stage });
        return JSON.stringify({ ok: true, stage: stage, name: liteStageName(stage) });
    } catch (e) {
        return JSON.stringify({ ok: false, reason: chineseError(e) });
    }
};

rpc.exports.litecurrentstage = function () {
    var stage = currentAutoBossStage();
    if (!stage) return JSON.stringify({ ok: false, reason: '当前地图还没就绪' });
    return JSON.stringify({ ok: true, stage: stage, name: liteStageName(stage),
        usable: stage.stageType === 0 && !currentStageIsBossOrPumpkin(stage) });
};

// ==== TBH Butler: 材料先放材料箱 ====
// 用游戏自己“仓库 < 背包”按钮在材料箱页里调用的同一个函数 sj.itw(INVENTORY=1, MATERIALSTASH=6)：
// 游戏会把背包里能进材料箱的材料全部放进去，其他东西不动。
// 只在“存放全部物品”模式下用（这个函数没法只挑一部分材料）；合成正占着材料时先等。
// 材料箱不收的材料（按物品键记住）和失败后的 30 分钟内，照旧逐件存普通仓库。
var g_liteMaterialFirst = true;
var g_liteSweep = { queued: false, await: null, backoffUntil: 0, ineligible: {}, moved: 0, last: '' };

function liteSweepActive() {
    return g_liteMaterialFirst && g_autoDepositAllItems && Date.now() >= g_liteSweep.backoffUntil;
}
// 灵魂石、被污染的圣物这类不能合成的材料，扫描结果里类别是空的，但物品键同样在 1xxxxx 段，
// 材料箱也收（游戏里材料箱本来就有灵魂石）。按物品键认材料，别只看合成类别。
function liteIsMaterialKey(row) {
    var key = Number(row && row.itemKey) || 0;
    return key >= 100000 && key < 200000;
}
function liteSweepMaterial(row) {
    return !!row && (String(row.category || '') === '材料' || liteIsMaterialKey(row)) &&
        !g_liteSweep.ineligible[String(row.itemKey)] && backpackSourceForDeposit(row) != null;
}
function liteSweepRow(row) {
    return liteSweepMaterial(row) && !liteHoldRow(row);
}
// 交易船要卖的、制作要用的材料都不能进材料箱（进去之后交易船和魔方都拿不出来）
function liteHoldRow(row) {
    return liteTradeHoldRow(row) || (!!row && typeof liteCraftKey === 'function' && liteCraftKey(row.itemKey));
}
var liteCandBeforeMaterial = autoDepositCandidate;
autoDepositCandidate = function (row) {
    if (liteSweepActive() && liteSweepRow(row)) return false;
    return liteCandBeforeMaterial.apply(this, arguments);
};
var liteFullCandBeforeMaterial = currentFullBackpackDepositCandidate;
currentFullBackpackDepositCandidate = function (row) {
    if (liteSweepActive() && liteSweepRow(row)) return false;
    return liteFullCandBeforeMaterial.apply(this, arguments);
};

function liteSweepLog(text) {
    g_liteSweep.last = text;
    depositLog(text);
}

function liteMaterialStashUnlocked() {
    var wb = findClassByEnumeratedName('', 'wb');
    if (isBadPtr(wb)) throw new Error('材料箱管理类未找到');
    var mi = il2cpp.classGetMethod(wb, Memory.allocUtf8String('kbz'), 0);
    if (isBadPtr(mi)) throw new Error('材料箱开关接口未找到');
    if (cstr(il2cpp.typeGetName(il2cpp.methodGetReturnType(mi))) !== 'System.Boolean')
        throw new Error('材料箱开关接口形状不对');
    return !!new NativeFunction(methodPtr(mi), 'uint8', ['pointer'])(mi);
}

function liteMaterialSweepPass(scannedRows) {
    if (!g_autoDepositUnsynthable || !liteSweepActive()) return '';
    var now = Date.now();
    if (g_liteSweep.queued) return '材料箱存放任务正在执行';
    if (!scannedRows) scanInventory();
    var mats = (g_lastPlacedRows || []).filter(liteSweepRow);
    var pending = g_liteSweep.await;
    if (pending) {
        var left = mats.filter(function (row) { return pending.uids[String(row.uid)]; });
        if (left.length && now < pending.deadlineAt) return '等待材料箱确认';
        g_liteSweep.await = null;
        var moved = pending.count - left.length;
        if (moved > 0) {
            g_liteSweep.moved += moved;
            g_depositCount += moved;
            g_lastDepositAt = now;
            g_lastDepositResult = '已把 ' + moved + ' 格材料放进材料箱';
            liteSweepLog('材料箱：放入 ' + moved + ' 格材料。');
            if (left.length) {
                var names = {};
                left.forEach(function (row) { g_liteSweep.ineligible[String(row.itemKey)] = true; names[row.itemKey] = 1; });
                liteSweepLog('材料箱：有 ' + Object.keys(names).length + ' 种材料它不收，这些照旧存普通仓库。');
            }
        } else if (left.length && left.every(function (row) { return String(row.category || '') !== '材料'; })) {
            // 这一锅只有不能合成的材料（灵魂石之类）且一件都没进：只记住这几种，不连累普通材料
            left.forEach(function (row) { g_liteSweep.ineligible[String(row.itemKey)] = true; });
            liteSweepLog('材料箱：不收 ' + left.map(function (row) { return row.itemKey; }).join('、') + '，这些照旧存普通仓库。');
        } else {
            g_liteSweep.backoffUntil = now + 30 * 60000;
            liteSweepLog('材料箱：游戏没收下任何材料，30 分钟内材料照旧存普通仓库。');
        }
        return '';
    }
    if (!mats.length) return '';
    // 背包里有要留给交易船的材料：这一锅会把它们也带进材料箱，等普通存仓先把它们放进普通仓库
    if ((g_lastPlacedRows || []).some(function (row) { return liteSweepMaterial(row) && liteHoldRow(row); })) return '';
    if (now < g_depositRetryAt || g_depositQueued || g_tradeShipPending || g_tradeShipQueued) return '';
    if (g_queue.length || g_synthesisBatchQueued || g_synthesisCleanupQueued ||
            g_pendingSynthesisSignature || g_boxOpenInFlight || liteSynthesisBusy()) return '';
    var emergency = g_currentFullBagClearing || (g_lastSourceCounts || {}).backpackFull === true;
    if (!g_depositBatchActive && !emergency && g_lastDepositAt > 0 && now - g_lastDepositAt < g_depositCooldownMs) return '';
    // 合成正占着的、刚消耗的、服务器还没确认的材料都不能被一锅端走：有就先等
    var blocked = mats.some(function (row) { return !liteCandBeforeMaterial(row) && !liteFullCandBeforeMaterial(row); }) ||
        mats.some(function (row) { return liteSynthesisHeldUid(row.uid); });
    if (blocked) return '';
    if (!ensureUpdateHook()) return '';
    var uids = {};
    mats.forEach(function (row) { uids[String(row.uid)] = true; });
    g_depositBatchActive = true;
    g_liteSweep.queued = true;
    g_queue.push({ action: 'liteMaterialSweep', uids: uids, count: mats.length, at: now });
    g_lastDepositResult = '准备把 ' + mats.length + ' 格材料放进材料箱';
    return g_lastDepositResult;
}

// 游戏主线程执行；错误自己处理，不能落进原版通用错误分支
function liteProcessMaterialSweep(item) {
    g_liteSweep.queued = false;
    try {
        if (!g_running || !liteSweepActive()) return;
        if (!liteMaterialStashUnlocked()) throw new Error('游戏显示材料箱不可用');
        var bridge = resolveFullBackpackDepositBridge();
        if (!bridge.current) throw new Error('当前游戏版本不支持');
        var info = classInfo('', 'sj');
        var manager = info.klass && !info.klass.isNull() ? findStaticSingleton(info.klass, 'sj') : ptr(0);
        if (isObviouslyInvalidPtr(manager)) throw new Error('物品移动管理器尚未初始化');
        bridge.depositAll.fn(manager, 1, MATERIAL_STASH_SLOT_TYPE, bridge.depositAll.mi);
        g_liteSweep.await = { uids: item.uids, count: item.count, deadlineAt: Date.now() + 10000 };
        g_lastDepositResult = '已把背包材料交给材料箱，等待确认';
    } catch (e) {
        g_liteSweep.backoffUntil = Date.now() + 30 * 60000;
        liteSweepLog('材料箱存放失败：' + chineseError(e) + '；30 分钟内材料照旧存普通仓库。');
    }
}

var liteOrigDepositPass = runAutoDepositPass;
runAutoDepositPass = function (reason, scannedRows) {
    var r = '';
    try { r = liteMaterialSweepPass(scannedRows); }
    catch (e) {
        g_liteSweep.queued = false;
        g_liteSweep.await = null;
        g_liteSweep.backoffUntil = Date.now() + 30 * 60000;
        liteSweepLog('材料箱检查出错：' + chineseError(e) + '；30 分钟内材料照旧存普通仓库。');
    }
    if (r) return r;
    return liteOrigDepositPass.apply(this, arguments);
};

rpc.exports.litematerialprobe = function () {
    scanInventory();
    var mats = (g_lastPlacedRows || []).filter(liteSweepRow);
    var info = classInfo('', 'sj');
    var manager = info.klass && !info.klass.isNull() ? findStaticSingleton(info.klass, 'sj') : ptr(0);
    var bridge = resolveFullBackpackDepositBridge();
    return JSON.stringify({ unlocked: liteMaterialStashUnlocked(), bridgeCurrent: bridge.current,
        itw: '0x' + bridge.depositAll.ptr.sub(B).toString(16), manager: String(manager),
        backpackMaterials: mats.length, held: mats.filter(function (r) { return liteSynthesisHeldUid(r.uid); }).length,
        blocked: mats.filter(function (r) { return !liteCandBeforeMaterial(r) && !liteFullCandBeforeMaterial(r); }).length,
        sample: mats.slice(0, 5).map(function (r) { return [r.itemKey, r.grade, r.quantity || 1]; }) });
};

// ==== TBH Butler: 交易船按“有没有人要”过滤 ====
// 价格和求购数据由助手程序从 TBH Index 批量取来（它汇总的就是 Steam 市场的最低在售价、
// 最高求购价、24 小时成交量），通过 litesetmarket 推进来。原版只看价格，这里再加三条：
// 必须有求购单、最高求购价下限、24 小时成交量下限；灵魂石默认不上船（进瘟疫要用）。
// 符合上船条件的物品，合成和腐蚀都不碰（并进原版的“合成忽略列表”，腐蚀也认这份名单）。
var g_liteTrade = { requireBuy: true, minBuyCny: 0, minVolume: 0, protect: true, keepSoulstones: true,
    demand: {}, baseIgnore: {}, protectedKeys: 0, pushedAt: 0 };

function liteIsSoulstoneKey(key) {
    key = Number(key) || 0;
    return key >= 190000 && key < 200000;   // 1.1.5 起还有空的、丰饶、镀金、碎片、不可交易的
}

function liteTradeDemandReason(key) {
    key = String(key || '');
    if (g_liteTrade.keepSoulstones && liteIsSoulstoneKey(key)) return '灵魂石保留';
    var d = g_liteTrade.demand[key];
    var needDemand = g_liteTrade.requireBuy || g_liteTrade.minBuyCny > 0 || g_liteTrade.minVolume > 0;
    if (!d) return needDemand ? '没有求购数据' : '';
    if (g_liteTrade.requireBuy && !(d.buyCny > 0)) return '没人求购';
    if (g_liteTrade.minBuyCny > 0 && !(d.buyCny + 0.000000001 >= g_liteTrade.minBuyCny)) return '求购价太低';
    if (g_liteTrade.minVolume > 0 && !(d.volume >= g_liteTrade.minVolume)) return '成交太少';
    return '';
}

marketPriceIsFresh = function () {
    // 求购单变化快，超过 24 小时没刷新的数据不再用来决定上船
    return g_marketPriceUpdatedAt > 0 && Date.now() / 1000 - g_marketPriceUpdatedAt <= 24 * 60 * 60;
};

var liteOrigTradeFloor = autoTradeShipMeetsPriceFloor;
autoTradeShipMeetsPriceFloor = function (row) {
    return liteOrigTradeFloor.apply(this, arguments) && !liteTradeDemandReason(row && row.itemKey);
};

// 物品种类层面的判断（不看单件的锁定、冷却），用来保护它不被合成、腐蚀
function liteTradeKeyReason(key) {
    key = String(key || '');
    if (!marketPriceIsFresh()) return '价格数据过期';
    var p = g_marketPriceItems[key];
    if (!p || !(Number(p.priceCny) > 0)) return '没有价格';
    if (Number(p.priceCny) + 0.000000001 < g_tradeShipMinPriceCny) return '价格低于下限';
    return liteTradeDemandReason(key);
}

function liteTradeApplyProtect() {
    var set = Object.assign({}, g_liteTrade.baseIgnore);
    var added = 0;
    if (g_liteTrade.protect) {   // 交易船关着也保护，免得能卖的东西被合成、腐蚀掉
        Object.keys(g_marketPriceItems).forEach(function (key) {
            if (liteTradeKeyReason(key)) return;
            if (!set[key]) added++;
            set[key] = true;
        });
    }
    g_synthesisIgnoreItemIdSet = set;
    g_liteTrade.protectedKeys = added;
}

// 游戏的物品移动管理器 sj 不认材料箱这个来源：按 (MATERIALSTASH, 索引) 取物品、校验移动都会抛异常
// （2026-12-13 实测，原版这条路径从来走不通）。交易船只从背包和普通仓库拿。
var liteOrigTradeShipSource = tradeShipSource;
tradeShipSource = function (row) {
    var source = liteOrigTradeShipSource.apply(this, arguments);
    return source && source.slotType === 6 ? null : source;
};

// 交易船格子冷却结束后显示的 X 是这一格的“下载”按钮：把已上传的物品从 Steam 拿回游戏。
// 2026-12-13 实测：迅捷弩箭上传 8 小时后被点了 X，直接回到了背包，随后又被重新上传。
// 原版拿它“腾格子”，等于把要卖的东西撤回来。小管家不点 X：四格占满就等，
// 物品在 Steam 上卖掉或你自己在游戏里处理后格子空出来，再接着放。
processCurrentTradeSlotProbe = function () {
    g_tradeShipProbeQueued = false;
    g_tradeShipQueued = false;
    g_tradeShipSlotProbeFreshUntil = Date.now() + g_tradeShipSlotCheckIntervalMs;
    g_autoTradeShipNextCheckAt = 0;
};

// 交易船或保护开着时，符合上船条件的材料先别一锅端进材料箱（进去就拿不出来了），
// 让它走普通逐件存仓进普通仓库；背包里还有这种材料时，材料箱这一锅先等它们存完。
function liteTradeHoldRow(row) {
    return !!row && (g_autoTradeShipEnabled || g_liteTrade.protect) && !liteTradeKeyReason(row.itemKey);
}

// 腐蚀原本只看忽略列表的数组，这里让它也认上面合并后的名单
var liteOrigCorrosionCandidate = corrosionCandidate;
corrosionCandidate = function (row) {
    if (row && g_synthesisIgnoreItemIdSet[String(row.itemKey)] === true) return false;
    return liteOrigCorrosionCandidate.apply(this, arguments);
};

var liteTradeStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {};
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    g_liteTrade.requireBuy = cfg.tradeRequireBuyOrder !== false;
    g_liteTrade.minBuyCny = Math.max(0, Number(cfg.tradeMinBuyCny) || 0);
    g_liteTrade.minVolume = Math.max(0, parseInt(cfg.tradeMinVolume, 10) || 0);
    g_liteTrade.protect = cfg.tradeProtectQualified !== false;
    g_liteTrade.keepSoulstones = cfg.tradeKeepSoulstones !== false;
    try {
        return liteTradeStartLoop.apply(this, arguments);
    } finally {
        g_liteTrade.baseIgnore = Object.assign({}, g_synthesisIgnoreItemIdSet);
        liteTradeApplyProtect();
    }
};

rpc.exports.litesetmarket = function (payloadJson) {
    var payload = {};
    try { payload = JSON.parse(payloadJson || '{}') || {}; } catch (e) { payload = {}; }
    var result = setMarketPrices(payloadJson || '{}');
    var demand = {};
    var items = payload.items || {};
    Object.keys(items).forEach(function (key) {
        var row = items[key] || {};
        demand[String(key)] = { buyCny: Number(row.buyCny) || 0, volume: Number(row.volume) || 0,
            sellCny: Number(row.sellCny) || 0 };
    });
    var parsed = {};
    try { parsed = JSON.parse(result); } catch (e) {}
    if (parsed.success) {
        g_liteTrade.demand = demand;
        g_liteTrade.pushedAt = Date.now();
    }
    liteTradeApplyProtect();
    parsed.protectedKeys = g_liteTrade.protectedKeys;
    return JSON.stringify(parsed);
};

// 只读：用上一次扫描的结果列出手上可交易的物品和判断结果，不扫描、不动东西
rpc.exports.litetradeview = function () {
    var groups = {};
    (g_lastPlacedRows || []).forEach(function (row) {
        var key = String(row && row.itemKey || '');
        var price = g_marketPriceItems[key];
        var demand = g_liteTrade.demand[key];
        if (!price && !demand) return;
        var g = groups[key];
        if (!g) {
            g = groups[key] = { itemKey: Number(key), count: 0, ready: 0, sources: {},
                priceCny: price ? Number(price.priceCny) || 0 : 0,
                buyCny: demand ? demand.buyCny : 0, sellCny: demand ? demand.sellCny : 0,
                volume: demand ? demand.volume : 0, reason: liteTradeKeyReason(key) };
        }
        var qty = 0;
        (row.sources || []).forEach(function (s) {
            var n = Math.max(1, parseInt(s.quantity, 10) || 1);
            qty += n;
            g.sources[s.source || '?'] = (g.sources[s.source || '?'] || 0) + n;
        });
        g.count += qty || 1;
        var single = '';
        if (!g.reason) {
            var onlyMaterialBox = (row.sources || []).length > 0 && (row.sources || []).every(function (s) {
                return s.source === '材料仓库';
            });
            if (onlyMaterialBox) single = '在材料箱（交易船拿不到）';
            else if (row.locked) single = '已锁定';
            else if (row.equipped) single = '穿戴中';
            else if (g_tradeShipLockedUids[String(row.uid || '')]) single = '游戏拒绝上船';
            else if (tradeShipDeferredUntil(row.uid) > Date.now()) single = '限时禁售';
            if (!single) g.ready += qty || 1;
            else g.note = single;
        }
    });
    return JSON.stringify({
        enabled: !!g_autoTradeShipEnabled, minPriceCny: g_tradeShipMinPriceCny,
        priceItems: g_marketPriceItemCount, priceUpdatedAt: g_marketPriceUpdatedAt,
        fresh: marketPriceIsFresh(), protectedKeys: g_liteTrade.protectedKeys,
        count: g_tradeShipCount, last: String(g_lastTradeShipResult || ''),
        rows: Object.keys(groups).map(function (k) { return groups[k]; })
    });
};

// ==== TBH Butler: 蓝色及以下制作材料先制作成装备，成品交给腐蚀 ====
// 魔方“制作”配方（ERecipeType.CRAFTING=2）按档位用矿石/锭做一件随机装备：
// 1 档木材/皮革，2 档石头/铜块，3-4 档青铜锭/铁锭，5 档银锭/金锭……每档还要金币和等级。
// 2026-12-13 实测：Cube.jkj(档位配方) 选档，Cube.jjt(EItemCraftingType) 选部位，
// Cube.jmg(来源, 索引, 数量, false) 放材料；材料箱里的东西当时返回“物品无效”
// （很可能是位置给错了：材料箱要给物品编号，当时给的是第几格，见“自己挑材料合成”）。制作仍只用背包/仓库里的，
// 所以开着制作时这些材料不进材料箱、不参与合成，留在背包/仓库里给制作用。
// 饰品（部位 6）要用宝石，不做。做出来的装备按现有腐蚀规则处理。
var CRAFT_TYPE_NAMES = ['主武器', '副武器', '头盔', '护甲', '手套', '鞋子', '饰品'];
// 专做：Lv.10~20 副武器（2 档，皮革×1 + 铜块×1，500 金币）有机会出至宝冰冻法球，能卖钱。
// 开着时这两种材料只留给它，不拿去做主武器或 1 档副武器；材料箱里的也用。
var LITE_ORB = { tier: 2, type: 1, name: 'Lv.10~20 副武器', keys: { 140003: '皮革', 140004: '铜块' } };
// 丰饶灵魂石（制作类型 8 = MaterialDungeonSoulstone，进资源圣所用）：空灵魂石×1 + 灵魂石碎片×2~5。
// 下标是难度：普通、噩梦、地狱、折磨。2026-12-20 从游戏配方表读到，材料用量以游戏当时的表为准。
var LITE_STONE = { type: 8, shard: 191101, empty: 191001, made: [191201, 195201], tiers: [2, 4, 6, 7],
    names: ['普通', '噩梦', '地狱', '折磨'] };
var g_liteCraft = { enabled: false, general: false, orb: false, stone: -1, noStash: false, maxGrade: 2, queued: false, pending: null, count: 0, last: '',
    tierBackoff: {}, nextAt: 0, failStreak: 0, recipes: null };

function liteCraftLog(text) { g_liteCraft.last = text; channelLog('自动制作', text); }

function liteCraftKey(key) {
    key = Number(key) || 0;
    if (g_liteCraft.orb && LITE_ORB.keys[key]) return true;
    return g_liteCraft.general && key >= 140000 && key < 150000 &&
        Math.floor(key / 1000) % 10 <= g_liteCraft.maxGrade;
}

function liteStoneKey(key) {
    key = Number(key) || 0;
    return g_liteCraft.stone >= 0 && (key === LITE_STONE.shard || key === LITE_STONE.empty + g_liteCraft.stone);
}

// 扫描一次，返回全部物品。scanInventory 自己只返回能合成的，灵魂石不在里面
function liteCraftScan() {
    var rows = scanInventory();
    return g_lastPlacedRows && g_lastPlacedRows.length ? g_lastPlacedRows : (rows || []);
}

function liteCraftCube() {
    if (g_liteCraft.cube) return g_liteCraft.cube;
    var cube = findClassByEnumeratedName('', 'Cube');
    if (isBadPtr(cube)) throw new Error('魔方类未找到');
    var info = runtimeClassFields(cube);
    ['bike', 'bikk'].forEach(function (n) { if (!info.fieldInfos[n]) throw new Error('魔方配方字段 ' + n + ' 未找到'); });
    function m(name, args, ret, argTypes, params) {
        var mi = il2cpp.classGetMethod(cube, Memory.allocUtf8String(name), args);
        if (isBadPtr(mi)) throw new Error('魔方接口 ' + name + ' 未找到');
        var ps = [];
        for (var i = 0; i < args; i++) ps.push(cstr(il2cpp.typeGetName(il2cpp.methodGetParam(mi, i))));
        if (ps.join(',') !== params) throw new Error('魔方接口 ' + name + ' 形状不对：' + ps.join(','));
        return { mi: mi, fn: new NativeFunction(methodPtr(mi), ret, argTypes) };
    }
    g_liteCraft.cube = {
        info: info,
        setType: m('jjt', 1, 'void', ['int', 'pointer'], 'TaskbarHero.Data.EItemCraftingType'),
        getType: m('jjk', 0, 'int', ['pointer'], ''),
        addQty: m('jmg', 4, 'int', ['int', 'int', 'int', 'bool', 'pointer'],
            'TaskbarHero.ESlotType,System.Int32,System.Int32,System.Boolean'),
        slotUids: m('jiw', 0, 'pointer', ['pointer'], '')
    };
    return g_liteCraft.cube;
}

function liteCraftStatic(name) {
    var c = liteCraftCube();
    var st = Memory.alloc(PTR); st.writePointer(ptr(0));
    il2cpp.fieldStaticGetValue(c.info.fieldInfos[name], st);
    return st.readPointer();
}

function liteIntIntRows(d, limit) {
    if (isBadPtr(d)) return [];
    var e = d.add(0x18).readPointer(), c = d.add(0x20).readS32();
    if (isBadPtr(e) || c < 0 || c > limit) return [];
    var rows = [];
    for (var i = 0; i < c; i++) {
        var x = e.add(0x20 + i * 0x10);
        if (x.readS32() < 0) continue;
        rows.push([x.add(8).readS32(), x.add(12).readS32()]);
    }
    return rows;
}

// 游戏里的制作档位表：[{tier, xp, level, gold, types:{部位: {物品键: 数量}}}]
function liteCraftRecipes() {
    var row = intPointerDictionaryRows(liteCraftStatic('bike'), 64).filter(function (r) { return r.key === 2; })[0];
    if (!row || isBadPtr(row.value)) throw new Error('游戏配方表里没有制作配方');
    var out = [];
    readListObjects(row.value).forEach(function (xp) {
        if (isBadPtr(xp) || managedType(xp) !== 'xp') return;
        var sub = xp.add(32).readPointer();
        if (isBadPtr(sub) || sub.add(48).readS32() !== 2) return;
        var types = {};
        intPointerDictionaryRows(xp.add(80).readPointer(), 16).forEach(function (t) {
            var need = {};
            liteIntIntRows(t.value, 16).forEach(function (m) { need[m[0]] = m[1]; });
            types[t.key] = need;
        });
        out.push({ tier: sub.add(56).readS32(), xp: xp, level: sub.add(64).readS32(), gold: sub.add(68).readS32(), types: types });
    });
    out.sort(function (a, b) { return b.tier - a.tier; });
    return out;
}

// 可用的制作材料：背包、普通仓库里没锁、没穿、不在等服务器的
function liteCraftStock(rows) {
    var stock = {};
    (rows || []).forEach(function (row) {
        if (!row || !(liteCraftKey(row.itemKey) || liteStoneKey(row.itemKey)) || row.locked || row.equipped || row.serverPending ||
                row.deletedInServer || row.temporaryBlocked) return;
        (row.sources || []).forEach(function (s) {
            var key = String(row.itemKey);
            var slotType = s.source === '背包' ? 1 : s.source === '仓库' ? 2 :
                s.source === '材料仓库' && (liteStoneKey(key) ||
                    g_liteCraft.orb && !g_liteCraft.noStash && LITE_ORB.keys[key]) ? 6 : 0;
            if (!slotType) return;
            (stock[key] = stock[key] || []).push({ uid: String(row.uid), slotType: slotType, index: s.index | 0,
                quantity: Math.max(1, parseInt(s.quantity, 10) || 1) });
        });
    });
    // 先用背包和仓库里的，材料箱放最后
    Object.keys(stock).forEach(function (key) {
        stock[key].sort(function (a, b) { return (a.slotType === 6) - (b.slotType === 6); });
    });
    return stock;
}

// 按用量从库存里挑；不够返回 null
function liteCraftPicks(stock, need) {
    var picks = [];
    var ok = Object.keys(need).every(function (key) {
        var left = need[key];
        (stock[key] || []).forEach(function (s) {
            if (left <= 0) return;
            var take = Math.min(left, s.quantity);
            picks.push({ key: Number(key), uid: s.uid, slotType: s.slotType, quantity: take, before: s.quantity });
            left -= take;
        });
        return left <= 0;
    });
    return ok ? picks : null;
}

function liteStonePlan(stock) {
    if (g_liteCraft.stone < 0 || (g_liteCraft.tierBackoff.stone || 0) > Date.now()) return null;
    var recipe = g_liteCraft.recipes.filter(function (r) { return r.tier === LITE_STONE.tiers[g_liteCraft.stone]; })[0];
    var need = recipe && recipe.types[LITE_STONE.type];
    // 配方里必须正好是这两样，游戏改了配方就不做
    if (!need || Object.keys(need).length !== 2 || !Object.keys(need).every(liteStoneKey)) return null;
    var picks = liteCraftPicks(stock, need);
    return picks && { tier: recipe.tier, type: LITE_STONE.type, stone: true, backoff: 'stone', gold: recipe.gold,
        level: recipe.level, picks: picks };
}

function liteCraftPlan(rows) {
    if (!g_liteCraft.recipes) g_liteCraft.recipes = liteCraftRecipes();
    var stock = liteCraftStock(rows);
    if (!Object.keys(stock).length) return null;
    var stone = liteStonePlan(stock);
    if (stone) return stone;
    var now = Date.now();
    var isOrb = function (recipe, type) { return g_liteCraft.orb && recipe.tier === LITE_ORB.tier && type === LITE_ORB.type; };
    // 专做的那一种排最前
    var order = g_liteCraft.orb ? g_liteCraft.recipes.filter(function (x) { return x.tier === LITE_ORB.tier; })
        .concat(g_liteCraft.recipes) : g_liteCraft.recipes;
    for (var r = 0; r < order.length; r++) {
        var recipe = order[r], orbTurn = order !== g_liteCraft.recipes && r === 0;
        if ((g_liteCraft.tierBackoff[recipe.tier] || 0) > now) continue;
        for (var type = 0; type <= 5; type++) {
            if (orbTurn && type !== LITE_ORB.type) continue;
            var need = recipe.types[type];
            if (!need || !Object.keys(need).length) continue;
            if (g_liteCraft.orb && !isOrb(recipe, type) &&
                    Object.keys(need).some(function (key) { return LITE_ORB.keys[key]; })) continue;
            var picks = Object.keys(need).every(liteCraftKey) && liteCraftPicks(stock, need);
            if (!picks) continue;
            return { tier: recipe.tier, type: type, gold: recipe.gold, level: recipe.level, picks: picks };
        }
    }
    return null;
}

function liteCraftUidQuantities(rows) {
    var q = {};
    (rows || []).forEach(function (row) {
        q[String(row.uid)] = (row.sources || []).reduce(function (n, s) { return n + Math.max(1, parseInt(s.quantity, 10) || 1); }, 0);
    });
    return q;
}

function liteCraftName(item) {
    return item.stone ? '丰饶灵魂石 - ' + LITE_STONE.names[LITE_STONE.tiers.indexOf(item.tier)] :
        item.tier + ' 档' + CRAFT_TYPE_NAMES[item.type];
}

function liteCraftBusy() { return !!(g_liteCraft.queued || g_liteCraft.pending); }

function liteCraftFail(tier, text, backoffMs) {
    g_liteCraft.tierBackoff[tier] = Date.now() + backoffMs;
    g_liteCraft.failStreak++;
    if (g_liteCraft.failStreak >= 5) {
        g_liteCraft.nextAt = Date.now() + 30 * 60000;
        liteCraftLog(text + '；连续失败 ' + g_liteCraft.failStreak + ' 次，暂停制作 30 分钟。');
        g_liteCraft.failStreak = 0;
    } else {
        liteCraftLog(text + '；这一档 ' + Math.round(backoffMs / 60000) + ' 分钟内不再试。');
    }
}

// 定时检查（脚本线程）：先收上一次制作的结果，再决定要不要排下一次
function liteCraftPass() {
    if (!g_liteCraft.enabled || !g_running) return;
    var now = Date.now();
    var p = g_liteCraft.pending;
    if (p) {
        if (now - p.at < 1500) return;
        var cube = resolveSynthesisBridge();
        if (cube.busy.fn(cube.busy.mi) && now - p.at < 60000) return;
        var rows = liteCraftScan();
        var q = liteCraftUidQuantities(rows);
        var consumed = p.picks.some(function (pick) { return (q[pick.uid] || 0) < pick.before; });
        if (!consumed && now - p.at < (cube.busy.fn(cube.busy.mi) ? 60000 : 8000)) return;
        g_liteCraft.pending = null;
        g_queue.push({ action: 'liteCraftReset', at: now });
        var recipeText = liteCraftName(p);
        if (!consumed) {
            liteCraftFail(p.backoff || p.tier, '制作' + recipeText + '没有执行（游戏没扣材料，可能金币或等级不够）', 30 * 60000);
            return;
        }
        g_liteCraft.count++;
        g_liteCraft.failStreak = 0;
        // 灵魂石会叠进已有的那一堆，所以看数量多了多少，不看有没有新编号
        var made = rows.map(function (row) {
            var key = Number(row.itemKey), uid = String(row.uid);
            var right = p.stone ? LITE_STONE.made.some(function (base) { return key === base + LITE_STONE.tiers.indexOf(p.tier); }) : key >= 300000;
            return { uid: uid, itemKey: row.itemKey, grade: row.grade || '', count: right ? q[uid] - (p.beforeQuantities[uid] || 0) : 0 };
        }).filter(function (m) { return m.count > 0; });
        g_liteCraft.last = '制作' + recipeText + '完成';
        emit('lite_craft_done', { tier: p.tier, type: p.type, made: made });
        return;
    }
    if (g_liteCraft.queued || now < g_liteCraft.nextAt) return;
    if (automationCycleBusy() || liteSynthesisBusy() || g_liteSweep.queued || sharedGameActionWaiting()) return;
    var plan = liteCraftPlan(g_lastPlacedRows || []);
    if (!plan) return;
    if (!ensureUpdateHook()) return;
    g_liteCraft.queued = true;
    plan.action = 'liteCraft';
    plan.at = now;
    g_queue.push(plan);
}

// 游戏主线程执行；错误自己处理，不落进原版通用错误分支
function liteProcessCraft(item) {
    g_liteCraft.queued = false;
    var bridge = null;
    try {
        if (!g_running || !g_liteCraft.enabled) return;
        bridge = resolveSynthesisBridge();
        if (!bridge.current || !bridge.triggerRecipe || !bridge.selectSpecificRecipe) throw new Error('当前游戏版本不支持后台制作');
        if (bridge.busy.fn(bridge.busy.mi) || g_corrosionPending || liteSynthesisBusy()) return;
        var c = liteCraftCube();
        var recipe = (g_liteCraft.recipes || []).filter(function (r) { return r.tier === item.tier; })[0];
        if (!recipe) throw new Error('找不到第 ' + item.tier + ' 档制作配方');
        var rows = liteCraftScan();
        var byUid = {};
        rows.forEach(function (row) { byUid[String(row.uid)] = row; });
        bridge.reset.fn(bridge.reset.mi);
        if (!bridge.selectSpecificRecipe.fn(recipe.xp, bridge.selectSpecificRecipe.mi) ||
                !sameNativePointer(liteCraftStatic('bikk'), recipe.xp)) throw new Error('切换到制作配方失败');
        c.setType.fn(item.type, c.setType.mi);
        if (c.getType.fn(c.getType.mi) !== item.type) throw new Error('选择制作部位失败');
        var picks = [];
        for (var i = 0; i < item.picks.length; i++) {
            var pick = item.picks[i], row = byUid[pick.uid];
            var source = row && (row.sources || []).filter(function (s) {
                return (pick.slotType === 1 && s.source === '背包') || (pick.slotType === 2 && s.source === '仓库') ||
                    (pick.slotType === 6 && s.source === '材料仓库');
            })[0];
            if (!source) { bridge.reset.fn(bridge.reset.mi); return; }   // 材料刚被挪走，下一轮重算
            // 材料箱的“位置”是物品编号，不是第几格
            var r = c.addQty.fn(pick.slotType, pick.slotType === 6 ? pick.key : source.index | 0, pick.quantity, 0, c.addQty.mi);
            if (r !== 0) {
                bridge.reset.fn(bridge.reset.mi);
                if (pick.slotType === 6 && !item.stone) {
                    g_liteCraft.noStash = true;
                    liteCraftLog('材料箱里的' + LITE_ORB.keys[pick.key] + '放不进魔方（' + (E_ADD_CUBE_RESULT_NAMES[r] || ('结果 ' + r)) +
                        '），以后只用背包和仓库里的。');
                    return;
                }
                liteCraftFail(item.backoff || item.tier, '制作材料放不进魔方：' + (E_ADD_CUBE_RESULT_NAMES[r] || ('结果 ' + r)), 30 * 60000);
                return;
            }
            picks.push({ uid: pick.uid, before: (row.sources || []).reduce(function (n, s) {
                return n + Math.max(1, parseInt(s.quantity, 10) || 1); }, 0) });
        }
        if (bridge.refreshRecipe) bridge.refreshRecipe.fn(0, bridge.refreshRecipe.mi);
        bridge.triggerRecipe.fn(bridge.triggerRecipe.mi);
        g_liteCraft.pending = { at: Date.now(), tier: item.tier, type: item.type, stone: !!item.stone, backoff: item.backoff,
            picks: picks, beforeQuantities: liteCraftUidQuantities(rows) };
        var special = g_liteCraft.orb && item.tier === LITE_ORB.tier && item.type === LITE_ORB.type;
        liteCraftLog('开始制作 ' + (special ? LITE_ORB.name : liteCraftName(item)) + '（' +
            item.picks.map(function (p) { return (special && LITE_ORB.keys[p.key] ||
                item.stone && (p.key === LITE_STONE.shard ? '灵魂石碎片' : '空灵魂石') || p.key) + '×' + p.quantity; }).join('、') + '，' + item.gold + ' 金币）。');
    } catch (e) {
        try { if (bridge) bridge.reset.fn(bridge.reset.mi); } catch (resetError) {}
        liteCraftFail(item.backoff || item.tier, '制作出错：' + chineseError(e), 30 * 60000);
    }
}

function liteProcessCraftReset() {
    try {
        var bridge = resolveSynthesisBridge();
        if (!bridge.busy.fn(bridge.busy.mi)) bridge.reset.fn(bridge.reset.mi);
    } catch (e) {}
}

var liteCraftOrigCycleBusy = automationCycleBusy;
automationCycleBusy = function () { return liteCraftBusy() || liteCraftOrigCycleBusy.apply(this, arguments); };

var liteCraftOrigRunAutoPass = runAutoPass;
runAutoPass = function () {
    if (liteCraftBusy()) { g_lastResult = '制作进行中，完成后再合成'; return g_lastResult; }
    return liteCraftOrigRunAutoPass.apply(this, arguments);
};

var liteCraftOrigCyclePass = runAutomationCyclePass;
runAutomationCyclePass = function () {
    var next = liteCraftOrigCyclePass.apply(this, arguments);
    try { liteCraftPass(); }
    catch (e) {
        g_liteCraft.queued = false;
        g_liteCraft.pending = null;
        g_liteCraft.nextAt = Date.now() + 10 * 60000;
        liteCraftLog('制作检查出错：' + chineseError(e) + '；10 分钟后再试。');
    }
    return liteCraftBusy() ? Math.min(next, 2000) : next;
};

var liteCraftStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {};
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    g_liteCraft.general = cfg.liteCraft === true;
    g_liteCraft.orb = cfg.liteCraftOrb === true;
    var stone = parseInt(cfg.liteCraftStone, 10);
    g_liteCraft.stone = stone >= 0 && stone <= 3 ? stone : -1;
    g_liteCraft.enabled = g_liteCraft.general || g_liteCraft.orb || g_liteCraft.stone >= 0;
    g_liteCraft.noStash = false;
    g_liteCraft.maxGrade = Math.max(0, Math.min(2, parseInt(cfg.liteCraftMaxGrade, 10) || 0));
    if (cfg.liteCraftMaxGrade == null) g_liteCraft.maxGrade = 2;
    g_liteCraft.queued = false;
    g_liteCraft.pending = null;
    g_liteCraft.nextAt = 0;
    g_liteCraft.tierBackoff = {};
    g_liteCraft.failStreak = 0;
    return liteCraftStartLoop.apply(this, arguments);
};

// 手上各种物品的数量。只在打开“灵魂石”页时调，用最近一次扫描的结果，不碰游戏
rpc.exports.liteitemcounts = function () {
    var counts = {};
    (g_lastPlacedRows || []).forEach(function (row) {
        counts[row.itemKey] = (counts[row.itemKey] || 0) + (row.sources || []).reduce(function (n, s) {
            return n + Math.max(1, parseInt(s.quantity, 10) || 1); }, 0);
    });
    return JSON.stringify(counts);
};

// ==== TBH Butler: 服务器错误提示 ====
// 游戏遇到服务器报错（5001 物品对不上、9005 Steam 暂不可用等）时调 bex.olf 弹出
// ServerPopUpObject。有两种：带确认按钮的，点掉就能继续；不带按钮的，游戏同时把
// Time.timeScale 设成 0 停住，只能重开游戏。这里只负责看见它、能点就点确认，
// 要不要重启游戏由外面的助手决定。
// 新版（1.1.5）把它挪到了单独的 ServerIssuePopup，由弹窗管理器按类型存着，UIManager 上不再有
// Ui_Popup。重试用完后的那种（带“前往 Steam 公告”）算 fatal：确认按钮不是关提示，点了也接不上，直接重开。
var g_liteSrvPopup = { offsets: null, since: 0, presses: 0, lastPressAt: 0, text: '', visible: false, fatal: false };
var g_liteIssuePopup = null;

function liteFieldOffsetUp(obj, name) {
    var k = il2cpp.objectGetClass(obj);
    for (var d = 0; d < 12 && !isBadPtr(k); d++, k = il2cpp.classGetParent(k)) {
        var f = runtimeClassFields(k).fields;
        if (f[name] != null) return f[name];
    }
    return null;
}

function liteIssuePopupLayout() {
    if (g_liteIssuePopup) return g_liteIssuePopup;
    var info = classInfo('TaskbarHero', 'ServerIssuePopup');
    var f = info.fields;
    if (f._checkButton == null || f._noticeText == null || f._steamNoticeLinkButton == null)
        throw new Error('游戏报错弹窗的字段变了');
    // 管理器类名是混淆的，每版都变，按“类型 → 弹窗”的字典字段找
    var countApi = api('il2cpp_image_get_class_count', 'int', ['pointer']);
    var classApi = api('il2cpp_image_get_class', 'pointer', ['pointer', 'int']);
    var img = imageByName('Assembly-CSharp.dll'), owner = null, dict = null;
    for (var i = 0, n = countApi(img); i < n && !owner; i++) {
        var k = classApi(img, i);
        if (isBadPtr(k)) continue;
        var iter = Memory.alloc(PTR);
        iter.writePointer(ptr(0));
        for (var fi = il2cpp.classGetFields(k, iter); !fi.isNull(); fi = il2cpp.classGetFields(k, iter)) {
            if (cstr(il2cpp.typeGetName(il2cpp.fieldGetType(fi))) !==
                    'System.Collections.Generic.Dictionary<System.Type,Popup>') continue;
            owner = k;
            dict = il2cpp.fieldGetOffset(fi);
            break;
        }
    }
    if (!owner) throw new Error('找不到游戏的弹窗管理器');
    // 弹窗参数对象：Popup 里唯一一个没起名字的字段
    var known = { existCloseButton: 1, closeButton: 1, _isClosableByEscape: 1, _isDimmingWindow: 1 };
    var base = runtimeClassFields(il2cpp.classGetParent(info.klass)).fields;
    var rest = Object.keys(base).filter(function (name) { return !known[name]; });
    var press = resolveCubeBridgeMethod({ namespace: 'UnityEngine.UI', className: 'Button',
        imageName: 'UnityEngine.UI.dll', methodName: 'Press', argCount: 0 });
    press.fn = new NativeFunction(press.ptr, 'void', ['pointer', 'pointer']);
    g_liteIssuePopup = { owner: owner, ownerName: cstr(il2cpp.classGetName(owner)), dict: dict, fields: f,
        data: rest.length === 1 ? base[rest[0]] : null, press: press };
    return g_liteIssuePopup;
}

function liteComponentVisible(component) {
    if (isBadPtr(component)) return false;
    var u = tbhUnityGo();
    var go = u.componentGameObject.fn(component, u.componentGameObject.mi);
    return !isBadPtr(go) && !!u.gameObjectActiveInHierarchy.fn(go, u.gameObjectActiveInHierarchy.mi);
}

// 参数对象里的第 3 个开关：确认按钮不是“关掉提示”，而是接不上服务器后的退出处理。
// 布局对不上就返回 false，只靠“前往 Steam 公告”按钮判断。
function liteIssueQuitFlag(popup, dataOffset) {
    if (dataOffset == null) return false;
    var data = popup.add(dataOffset).readPointer();
    if (isBadPtr(data)) return false;
    var f = runtimeClassFields(il2cpp.objectGetClass(data)).fields;
    var at = Object.keys(f).map(function (name) { return f[name]; }).sort(function (a, b) { return a - b; });
    return at.join() === '16,17,18,24,32' && data.add(18).readU8() !== 0;
}

function liteIssuePopupRead(res) {
    var lay = liteIssuePopupLayout();
    var manager = findStaticSingleton(lay.owner, lay.ownerName);
    if (isBadPtr(manager)) return res;                 // 游戏还在启动
    var dict = manager.add(lay.dict).readPointer();
    if (isBadPtr(dict)) return res;
    var entries = dict.add(0x18).readPointer(), count = dict.add(0x20).readS32(), popup = ptr(0);
    if (isBadPtr(entries) || count < 0 || count > 512) return res;
    for (var i = 0; i < count; i++) {
        var value = entries.add(0x20 + i * 24 + 16).readPointer();
        if (!isBadPtr(value) && managedType(value) === 'TaskbarHero.ServerIssuePopup') { popup = value; break; }
    }
    if (!liteComponentVisible(popup)) return res;      // 没弹过，或已经关上
    res.active = true;
    try {
        var t = popup.add(lay.fields._noticeText).readPointer();
        var to = isBadPtr(t) ? null : liteFieldOffsetUp(t, 'm_text');
        if (to != null) res.text = String(il2cppString(t.add(to).readPointer()) || '').replace(/\s+/g, ' ').trim();
    } catch (e) {}
    var toggle = popup.add(lay.fields._checkButton).readPointer();
    res.visibleButton = liteComponentVisible(toggle);
    if (res.visibleButton) {
        var bo = liteFieldOffsetUp(toggle, 'button');
        if (bo != null) res.button = toggle.add(bo).readPointer();
        res.fatal = liteIssueQuitFlag(popup, lay.data) ||
            liteComponentVisible(popup.add(lay.fields._steamNoticeLinkButton).readPointer());
    }
    return res;
}

function liteServerPopupRead() {
    var res = { active: false, visibleButton: false, fatal: false, text: '', button: ptr(0) };
    var mi = classInfo('TaskbarHero', 'UIManager');
    if (mi.fields.Ui_Popup == null) return liteIssuePopupRead(res);
    var manager = findStaticSingleton(mi.klass, 'TaskbarHero.UIManager');
    if (isBadPtr(manager)) return res;
    var popup = manager.add(mi.fields.Ui_Popup).readPointer();
    if (isBadPtr(popup)) return res;
    if (!g_liteSrvPopup.offsets) {
        var f = runtimeClassFields(il2cpp.objectGetClass(popup)).fields;
        if (f.ServerPopUpObject == null || f.ServerPopUpCheckButton == null) return res;
        g_liteSrvPopup.offsets = { panel: f.ServerPopUpObject, toggle: f.ServerPopUpCheckButton,
            text: f.ServerPopUpNoticeText };
    }
    var off = g_liteSrvPopup.offsets;
    var bridge = resolveCurrentTradeBridge();
    var panel = popup.add(off.panel).readPointer();
    if (isBadPtr(panel) || !bridge.gameObjectActiveSelf.fn(panel, bridge.gameObjectActiveSelf.mi)) return res;
    res.active = true;
    try {
        var t = off.text == null ? ptr(0) : popup.add(off.text).readPointer();
        var to = isBadPtr(t) ? null : liteFieldOffsetUp(t, 'm_text');
        if (to != null) res.text = String(il2cppString(t.add(to).readPointer()) || '').replace(/\s+/g, ' ').trim();
    } catch (e) {}
    var toggle = popup.add(off.toggle).readPointer();
    if (!isBadPtr(toggle)) {
        var go = bridge.componentGameObject.fn(toggle, bridge.componentGameObject.mi);
        res.visibleButton = !isBadPtr(go) && !!bridge.gameObjectActiveInHierarchy.fn(
            go, bridge.gameObjectActiveInHierarchy.mi);
        var bo = liteFieldOffsetUp(toggle, 'button');
        if (bo != null) res.button = toggle.add(bo).readPointer();
    }
    return res;
}

rpc.exports.liteserverpopup = function (pressOk) {
    var s = g_liteSrvPopup, now = Date.now(), res;
    try { res = liteServerPopupRead(); }
    catch (e) { return JSON.stringify({ active: false, error: chineseError(e) }); }
    if (!res.active) {
        if (s.since) channelLog('自动周期', '服务器错误提示已经关掉了。');
        s.since = 0; s.presses = 0; s.text = ''; s.fatal = false;
        return JSON.stringify({ active: false });
    }
    // “正在重试”变成“接不上了”时重新计时、再记一次
    if (!s.since || (res.fatal && !s.fatal)) {
        s.since = now; s.presses = 0; s.text = res.text; s.fatal = !!res.fatal;
        channelLog('自动周期', '游戏弹出服务器错误提示：' + (res.text || '（读不到文字）') +
            (res.fatal ? '。已经接不上服务器，要重开游戏' :
                res.visibleButton ? '' : '。这种提示没有确认按钮，游戏已经停住'));
    }
    s.visible = res.visibleButton;
    if (pressOk && !res.fatal && res.visibleButton && !isBadPtr(res.button) && s.presses < 3 &&
            now - s.since >= 3000 && now - s.lastPressAt >= 10000) {
        s.presses++;
        s.lastPressAt = now;
        g_queue.unshift({ action: 'liteServerPopupOk', at: now });
        channelLog('自动周期', '点服务器错误提示的确认按钮（第 ' + s.presses + ' 次）。');
    }
    return JSON.stringify({ active: true, ageMs: now - s.since, visibleButton: res.visibleButton,
        fatal: s.fatal, presses: s.presses, text: s.text });
};

function liteProcessServerPopupOk(item) {
    var res = liteServerPopupRead();
    if (!res.active || res.fatal || !res.visibleButton || isBadPtr(res.button)) return;
    if (g_liteIssuePopup) {
        g_liteIssuePopup.press.fn(res.button, g_liteIssuePopup.press.mi);
        return;
    }
    dispatchCurrentTradeButton(resolveCurrentTradeBridge(), res.button, '服务器错误提示确认');
}

// ==== TBH Butler: 自己挑材料合成 ====
// 游戏的自动填充不知道哪些材料要留着卖，选到了就整批作废。材料填不成时，脚本从同一品级、
// 不受保护的材料里自己挑 9 个，用玩家点材料时的同一个函数 Cube.jmk(来源, 位置) 一个个放。
// 材料箱（来源 6）的“位置”是物品编号，不是第几格：游戏按物品编号查字典，点材料箱里的材料传的也是它。
// 同一叠可以重复放，但放满数量后再放一次会整叠移出（返回 22），所以先重新扫描、按实际数量放，遇到 22 就作废。
// 每放一个都由游戏校验，放完再核对 9 格和挑的一致，提交前原流程还会再核对一次。
function liteMaterialUnits(batch) {
    var wanted = {}, units = [];
    (batch.candidates || []).forEach(function (c) { wanted[String(c.uid)] = true; });
    (scanInventory() || []).forEach(function (row) {
        if (!row || !wanted[String(row.uid)] || synthesisAutoFillRowRejection(row, batch) ||
                synthesisGradeIdentity(row) !== batch.gradeIdentity) return;
        Array.prototype.push.apply(units, synthesisUnitsForRow(row));
    });
    // 先用数量多的，少动稀有的那几种
    return units.sort(function (a, b) {
        return b.totalQuantity - a.totalQuantity || Number(a.itemKey) - Number(b.itemKey) || String(a.uid).localeCompare(String(b.uid));
    });
}

function liteFillMaterials(bridge, item, batch) {
    var units = liteMaterialUnits(batch), picked = [], added = [], refused = {}, why = '';
    // 没有新价格就分不出哪些要卖；不够 9 个换哪一档也不够。这两种都不再换档空试
    if (g_liteTrade.protect && !marketPriceIsFresh()) why = '还没有新价格，分不出哪些要卖，先不自己挑';
    else if (units.length < g_threshold) why = '不卖的材料只有 ' + units.length + '/' + g_threshold + ' 个';
    if (why) {
        item.autoFillFailure = why;
        if (batch.recipeTiers) item.recipeTierIndex = batch.recipeTiers.length - 1;
        return false;
    }
    bridge.reset.fn(bridge.reset.mi);
    verifyCubeSlotUids(bridge, [], '自己挑材料前');
    for (var i = 0; i < units.length && picked.length < g_threshold; i++) {
        var unit = units[i], source = synthesisSources(unit)[0];
        if (!source || (batch.backpackSpaceRecovery && source.slotType !== 1)) continue;
        var index = source.slotType === 6 ? Number(unit.itemKey) : source.index;
        var place = source.slotType + '#' + index;
        if (refused[place]) continue;
        var runtime = bridge.getSlotItem.fn(source.slotType, index, bridge.getSlotItem.mi);
        if (isBadPtr(runtime) || nativeU64Text(bridge.getItemUid.fn(runtime, bridge.getItemUid.mi)) !== String(unit.uid)) {
            refused[place] = true; why = source.source + '里的位置对不上'; continue;
        }
        var result = bridge.addSlot.fn(source.slotType, index, bridge.addSlot.mi) | 0;
        if (result === 22) { why = '材料数量刚变过'; picked = []; break; }
        if (result !== 0) { refused[place] = true; why = E_ADD_CUBE_RESULT_NAMES[result] || ('结果 ' + result); continue; }
        picked.push(unit);
        added.push({ uid: String(unit.uid), source: source.source, index: index, tier: Number(batch.recipeTier || 0) });
    }
    if (picked.length !== g_threshold) {
        bridge.reset.fn(bridge.reset.mi);
        item.autoFillFailure = '自己挑的材料没放满' + (why ? '：' + why : '');
        return false;
    }
    verifyCubeSlotUids(bridge, picked, '自己挑材料后');
    item.selectedItems = picked;
    item.added = added;
    item.autoFillAccepted = true;
    var from = {};
    added.forEach(function (a) { from[a.source] = (from[a.source] || 0) + 1; });
    log('自己挑了 9 个不卖的' + batch.grade + '材料（' + Object.keys(from).map(function (k) {
        return (k === '材料仓库' ? '材料箱' : k) + ' ' + from[k]; }).join('、') + '）。');
    return true;
}

var liteFillOrigAutoFill = tryNativeSynthesisAutoFill;
tryNativeSynthesisAutoFill = function (bridge, item, batch) {
    if (liteFillOrigAutoFill.apply(this, arguments)) return true;
    if (!bridge.current || batch.categoryKey !== 'material' || !bridge.getSlotList || !bridge.getSlotUid) return false;
    try { return liteFillMaterials(bridge, item, batch); }
    catch (e) {
        bridge.reset.fn(bridge.reset.mi);
        item.selectedItems = [];
        item.added = [];
        item.autoFillAccepted = false;
        item.autoFillFailure = '自己挑材料出错：' + chineseError(e);
        return false;
    }
};

// ==== TBH Butler: 魔方少动手 ====
// 2026-12-15 日志：11 小时里自动填充试了六千多次，只有 14 次真的合成。要卖的材料受保护不能合，
// 游戏的自动填充却总先放它，脚本清空、换 9 档重试，一分钟后又来一遍。
// 现在同一组填不成就隔 10 分钟、再不成隔 30 分钟；合成、腐蚀、制作两次提交之间至少隔 6 秒。
var LITE_CUBE_GAP_MS = 6000;
var LITE_FILL_RETRY_MS = [10 * 60000, 30 * 60000];
var g_liteCubePace = { at: 0, fails: {} };

function liteCubeResting() {
    return Date.now() - g_liteCubePace.at < LITE_CUBE_GAP_MS;
}

var litePaceOrigAutoPass = runAutoPass;
runAutoPass = function () {
    if (g_synthesisEnabled && !liteSynthesisBusy() && liteCubeResting()) { g_lastResult = '魔方刚用过，稍等再合成'; return g_lastResult; }
    return litePaceOrigAutoPass.apply(this, arguments);
};
var litePaceOrigCorrosionPass = runAutoCorrosionPass;
runAutoCorrosionPass = function () {
    if (g_autoCorrosionEnabled && !g_corrosionPending && !g_corrosionQueued && liteCubeResting()) return false;
    return litePaceOrigCorrosionPass.apply(this, arguments);
};
var litePaceOrigCraftPass = liteCraftPass;
liteCraftPass = function () {
    if (g_liteCraft.enabled && !g_liteCraft.pending && liteCubeResting()) return;
    return litePaceOrigCraftPass.apply(this, arguments);
};

var litePaceOrigSynthesis = processNativeSynthesisQueueItem;
processNativeSynthesisQueueItem = function (item) {
    var key = item && item.batch ? item.batch.key : '';
    var sentBefore = g_pendingSynthesisSignature, blockedBefore = g_synthesisAutoFillRejectedGroups[key];
    try {
        return litePaceOrigSynthesis.apply(this, arguments);
    } finally {
        var blocked = g_synthesisAutoFillRejectedGroups[key];
        if (g_pendingSynthesisSignature && !sentBefore) {
            g_liteCubePace.at = Date.now();
            delete g_liteCubePace.fails[key];
        } else if (blocked && blocked !== blockedBefore && item.autoFillFailure) {
            var n = g_liteCubePace.fails[key] = (g_liteCubePace.fails[key] || 0) + 1;
            var wait = LITE_FILL_RETRY_MS[Math.min(n, LITE_FILL_RETRY_MS.length) - 1];
            blocked.retryAt = Date.now() + wait;
            log(item.batch.category + '/' + item.batch.grade + ' 这组填不成，' + wait / 60000 + ' 分钟后再试。');
        }
    }
};
var litePaceOrigCorrosionBatch = processCorrosionBatch;
processCorrosionBatch = function () {
    var before = g_corrosionPending;
    try { return litePaceOrigCorrosionBatch.apply(this, arguments); }
    finally { if (g_corrosionPending && g_corrosionPending !== before) g_liteCubePace.at = Date.now(); }
};
var litePaceOrigCraft = liteProcessCraft;
liteProcessCraft = function () {
    var before = g_liteCraft.pending;
    try { return litePaceOrigCraft.apply(this, arguments); }
    finally { if (g_liteCraft.pending && g_liteCraft.pending !== before) g_liteCubePace.at = Date.now(); }
};

// ==== TBH Butler: 魔方窗口开着时脚本让开 ====
// 合成、腐蚀、制作都借用游戏里唯一的那个魔方：每次动手前清空槽位、切换配方。
// 玩家开着魔方用“移除”之类的功能时，放进去的装备会被清掉、配方会被切走。
// 所以魔方窗口开着就不开新任务（存仓也停，免得把放进魔方的装备搬走），关上后继续。
// 已经发给服务器的那一次照常收尾。槽位和配方 5 分钟没变化就当人走开了，恢复干活，
// 直到窗口关上重新计时，这样开着魔方去睡觉也不会停一整夜。
var LITE_CUBE_IDLE_MS = 5 * 60000;
var LITE_CUBE_HOLD_TEXT = '魔方窗口开着，先让给你用';
var g_liteCubeYield = { open: false, idle: false, signature: '', changedAt: 0, errorLogged: false };

function liteCubeWindowOpen() {
    var ui = resolveSynthesisCubeUi();
    var bridge = resolveCurrentTradeBridge();
    var go = bridge.componentGameObject.fn(ui, bridge.componentGameObject.mi);
    return !isBadPtr(go) && !!bridge.gameObjectActiveInHierarchy.fn(go, bridge.gameObjectActiveInHierarchy.mi);
}

function liteCubeSignature() {
    return String(liteCraftStatic('bikk')) + '|' + (readCubeSlotUids(resolveSynthesisBridge()) || []).join(',');
}

function liteCubeHold() {
    var s = g_liteCubeYield, open = false, signature = '';
    try {
        open = liteCubeWindowOpen();
        if (open) signature = liteCubeSignature();
    } catch (e) {
        // 读不到就按窗口没开处理，和以前一样干活
        if (!s.errorLogged) { s.errorLogged = true; cycleLog('读不到魔方窗口状态，不会自动让开：' + chineseError(e)); }
        open = false;
    }
    if (!open) {
        if (s.open && !s.idle) cycleLog('魔方窗口已关上，继续干活。');
        s.open = false;
        s.idle = false;
        return false;
    }
    var now = Date.now();
    if (!s.open) {
        s.open = true;
        s.idle = false;
        s.signature = signature;
        s.changedAt = now;
        cycleLog('魔方窗口开着，合成、腐蚀、制作、存仓先停下，关上后继续；5 分钟没动也会继续。');
    }
    if (s.idle) return false;
    if (signature !== s.signature) {
        s.signature = signature;
        s.changedAt = now;
    } else if (now - s.changedAt >= LITE_CUBE_IDLE_MS) {
        s.idle = true;
        cycleLog('魔方窗口开着但 5 分钟没动，继续干活；要用魔方请关上再打开。');
        return false;
    }
    return true;
}

// 定时检查这一层：不再安排新任务
var liteCubeOrigAutoPass = runAutoPass;
runAutoPass = function () {
    if (g_synthesisEnabled && !liteSynthesisBusy() && liteCubeHold()) { g_lastResult = LITE_CUBE_HOLD_TEXT; return g_lastResult; }
    return liteCubeOrigAutoPass.apply(this, arguments);
};
var liteCubeOrigCorrosionPass = runAutoCorrosionPass;
runAutoCorrosionPass = function () {
    if (!g_corrosionPending && !g_corrosionQueued && liteCubeHold()) { g_corrosionLastResult = LITE_CUBE_HOLD_TEXT; return false; }
    return liteCubeOrigCorrosionPass.apply(this, arguments);
};
var liteCubeOrigDepositPass = runAutoDepositPass;
runAutoDepositPass = function () {
    if (liteCubeHold()) { g_lastDepositResult = LITE_CUBE_HOLD_TEXT; return g_lastDepositResult; }
    return liteCubeOrigDepositPass.apply(this, arguments);
};
var liteCubeOrigCraftPass = liteCraftPass;
liteCraftPass = function () {
    if (g_liteCraft.enabled && !g_liteCraft.pending && liteCubeHold()) { g_liteCraft.last = LITE_CUBE_HOLD_TEXT; return; }
    return liteCubeOrigCraftPass.apply(this, arguments);
};

// 游戏主线程这一层：已经排队、还没提交的，动魔方之前再看一眼
var liteCubeOrigSynthesis = processNativeSynthesisQueueItem;
processNativeSynthesisQueueItem = function (item) {
    if (g_pendingSynthesisSignature || !liteCubeHold()) return liteCubeOrigSynthesis.apply(this, arguments);
    if (item.initialized) {   // 槽里已经放了脚本挑的材料，清掉再让开
        finishRecoverableSynthesisBatch(resolveSynthesisBridge(), item, LITE_CUBE_HOLD_TEXT);
        return;
    }
    g_runCount = Math.max(0, g_runCount - 1);
    g_synthesisBatchQueued = false;
    clearPendingSynthesis();
    g_lastResult = LITE_CUBE_HOLD_TEXT;
};
var liteCubeOrigCorrosionBatch = processCorrosionBatch;
processCorrosionBatch = function () {
    if (g_corrosionPending || !liteCubeHold()) return liteCubeOrigCorrosionBatch.apply(this, arguments);
    g_corrosionQueued = false;
    g_corrosionLastResult = LITE_CUBE_HOLD_TEXT;
};
var liteCubeOrigCraft = liteProcessCraft;
liteProcessCraft = function () {
    if (!liteCubeHold()) return liteCubeOrigCraft.apply(this, arguments);
    g_liteCraft.queued = false;
    g_liteCraft.last = LITE_CUBE_HOLD_TEXT;
};
'''


# ---------------------------------------------------------------------------
# 新版游戏兼容。混淆名每次更新都会整体换一套，还有同签名的假方法，所以名字、RVA、字段偏移都按版本写死并逐个核对。
# 2026-12-17 版（载入大小 127385600）首次适配；2026-12-21 17:33 更新（载入大小 120930304，Steam build 27565965）
# 类名基本没变，方法名、字段名整体平移了 0~45 位，下面的表按新版逐个对过签名和字段类型。
# 2026-12-24 更新（载入大小 120963072，Steam build 27620430）：名字和字段偏移都没变，只有一部分方法地址挪了。
# 交易船在新版里仍强制关闭。旧版（114753536）走原来的名字，不受影响。
NEW_BUILD_JS = r"""
var TBH_NEW_BUILD_SIZE = 120963072;
function tbhNewBuild() { try { return GA.size === TBH_NEW_BUILD_SIZE; } catch (e) { return false; } }
var TBH_NEW_NAMES = {
    sj: 'tc', '<>9__19_0': '<>9__21_0', vq: 'xl', binj: 'bwqe', zc: 'bco',
    bjkb: 'bxut', bjkf: 'bxuy', bjkg: 'bxuz', bknd: 'cdjk', bknf: 'cdjm', bkmy: 'cdjf',
    xp: 'zu', vs: 'xo', lel: 'nlt', bike: 'bwmk', bikg: 'bwmm', bikk: 'bwmq',
    bjcd: 'bxgw', blby: 'cehx', birr: 'bwue', biry: 'bwul', vu: 'xr',
    jjt: 'lgr', jjk: 'lfh', jmg: 'ljy', jiw: 'leo',
    xi: 'zn', bizd: 'bxdt', bizp: 'bxef', bizo: 'bxee', bizw: 'bxeo', bgoq: 'btlb', bksa: 'cduq',
    iko: 'jtd', iku: 'jte'
};
var TBH_NEW_TYPES = { "xo.StageCache": "zt.StageCache" };
function tbhType(t) { return tbhNewBuild() && TBH_NEW_TYPES.hasOwnProperty(t) ? TBH_NEW_TYPES[t] : t; }
var TBH_NEW_STAGE = {
    validateEnter: { rva: 0x99ad50, className: 'zn', methodName: 'nds', argCount: 1 },
    enterStage: { rva: 0x99b130, className: 'zn', methodName: 'ndu', argCount: 2 },
    validatePlague: { rva: 0x99aeb0, className: 'zn', methodName: 'ndt', argCount: 1 },
    returnScene: { rva: 0x99c8f0, className: 'zn', methodName: 'neg', argCount: 2 }
};
function tbhName(n) { return tbhNewBuild() && TBH_NEW_NAMES.hasOwnProperty(n) ? TBH_NEW_NAMES[n] : n; }
function tbhExchangeOwner() {
    return tbhNewBuild() ? classInfo('TaskbarHero', 'SteamInventoryAdapter') : classInfo('', 'zw');
}
var TBH_NEW_ANCHORS = [
    {ns:'', owner:'tc', name:'kcy', argc:2, rva:0x8a9ce0, result:'System.Void'},
    {ns:'TaskbarHero.UI', owner:'StageBox', name:'ykh', argc:1, rva:0xd0d820, result:'System.Void'},
    {ns:'', owner:'xy', name:'mbw', argc:0, rva:0x978db0, result:'System.Boolean'}
];
var TBH_NEW_MOVE_REQUEST = {rva:0x8a9ce0, className:'tc', methodName:'kcy', argCount:2};
var TBH_NEW_DEPOSIT_ALL = {rva:0x8ad580, className:'tc', methodName:'kdo', argCount:2};
// 新版魔方接口（Cube 全是静态方法），按声明顺序和签名逐个核对过
var TBH_NEW_SYNTHESIS = {
    selectRecipe: { rva: 0x8fe8d0, methodName: 'lhm', argCount: 1 },
    selectSpecificRecipe: { rva: 0x8feb60, methodName: 'lhn', argCount: 1 },
    selectSynthesisType: { rva: 0x8fcce0, methodName: 'lgt', argCount: 1 },
    reset: { rva: 0x911c50, methodName: 'lmg', argCount: 0 },
    addSlot: { rva: 0x9083e0, methodName: 'lkc', argCount: 2 },
    executeBackend: { rva: 0x90b140, methodName: 'lko', argCount: 0 },
    triggerRecipe: { rva: 0x903890, methodName: 'liw', argCount: 1 },
    refreshRecipe: { rva: 0x9003a0, methodName: 'lhy', argCount: 1 },
    busy: { rva: 0x8f8ab0, methodName: 'lep', argCount: 0 },
    getSlotList: { rva: 0x8f8a10, methodName: 'len', argCount: 0 },
    getSlotUid: { rva: 0x9a0e40, namespace: 'TaskbarHero', className: 'CubeInData', methodName: 'nmi', argCount: 0 },
    getSlotItem: { rva: 0x908680, methodName: 'lkd', argCount: 2 },
    getItemUid: { rva: 0x941e80, className: 'xo', methodName: 'lvo', argCount: 0 },
    getItemTier: { rva: 0x942050, className: 'xo', methodName: 'lvz', argCount: 0 }
};
var g_tbhSynthesisRowsApplied = false;
function tbhApplyNewSynthesisRows() {
    if (g_tbhSynthesisRowsApplied || !tbhNewBuild()) return;
    g_tbhSynthesisRowsApplied = true;
    Object.keys(TBH_NEW_SYNTHESIS).forEach(function (k) { SYNTHESIS_BRIDGE_CURRENT[k] = TBH_NEW_SYNTHESIS[k]; });
}
// 新版 TriggerCurrentRecipeLogic 多了一个 bool（是否拦截自动连发中的触发），传 false 只看魔方忙不忙
function tbhWrapTrigger(triggerRecipe) {
    var raw = new NativeFunction(triggerRecipe.ptr, 'uint8', ['int', 'pointer']);
    return function (mi) { raw(0, mi); };
}
// 新版污染值：PlaguelandsController.bwul(yf) +0x10 是 ObscuredLong，用游戏自己的解密函数读
// （ACTk ObscuredLong.op_Implicit(ObscuredLong):Int64）
var TBH_NEW_OBSCURED_LONG_DECRYPT = 0x7520e0;
// 新版：魔方窗口是否开着（只用 Unity 自带接口，按名字找，不校验 RVA）
var g_tbhUnityGo = null;
function tbhUnityGo() {
    if (g_tbhUnityGo) return g_tbhUnityGo;
    var go = resolveCubeBridgeMethod({ namespace: 'UnityEngine', className: 'Component', imageName: 'UnityEngine.CoreModule.dll', methodName: 'get_gameObject', argCount: 0 });
    var act = resolveCubeBridgeMethod({ namespace: 'UnityEngine', className: 'GameObject', imageName: 'UnityEngine.CoreModule.dll', methodName: 'get_activeInHierarchy', argCount: 0 });
    go.fn = new NativeFunction(go.ptr, 'pointer', ['pointer', 'pointer']);
    act.fn = new NativeFunction(act.ptr, 'bool', ['pointer', 'pointer']);
    g_tbhUnityGo = { componentGameObject: go, gameObjectActiveInHierarchy: act };
    return g_tbhUnityGo;
}
function tbhCubeStaticPtr(name) {
    var info = runtimeClassFields(findClassByEnumeratedName('', 'Cube'));
    var fi = info.fieldInfos[tbhName(name)];
    if (!fi) throw new Error('魔方字段 ' + tbhName(name) + ' 未找到');
    var st = Memory.alloc(Process.pointerSize); st.writePointer(ptr(0));
    il2cpp.fieldStaticGetValue(fi, st);
    return st.readPointer();
}
function tbhNewPollutionReader() {
    var decrypt = new NativeFunction(GA.base.add(TBH_NEW_OBSCURED_LONG_DECRYPT), 'int64', ['pointer', 'pointer']);
    return {
        mi: ptr(0),
        fn: function (progress) {
            var copy = Memory.alloc(0x20);
            Memory.copy(copy, progress.add(0x10), 0x20);
            return decrypt(copy, ptr(0));
        }
    };
}
"""

NEW_BUILD_FOOTER = r"""
// [新版兼容] 新版只放开自动开箱和自动存仓，其余功能先关掉
var tbhCompatStartLoop = typeof startLoop === 'function' ? startLoop : null;
var g_tbhCompatLogged = false;
if (tbhCompatStartLoop) startLoop = function (configJson) {
    if (!tbhNewBuild()) return tbhCompatStartLoop.apply(this, arguments);
    var cfg = {};
    try { cfg = JSON.parse(configJson || '{}'); } catch (e) { cfg = {}; }
    var off = [];
    [['autoTradeShip', '自动交易船']
    ].forEach(function (row) {
        if (cfg[row[0]] === true) off.push(row[1]);
        cfg[row[0]] = false;
    });
    if (!g_tbhCompatLogged) {
        g_tbhCompatLogged = true;
        channelLog('版本适配', '游戏已更新（GameAssembly ' + GA.size + '），新版已适配自动开箱、自动存仓、自动合成、自动腐蚀、自动制作、自动地图' +
            (off.length ? '；暂时关闭：' + off.join('、') : '') + '。');
    }
    return tbhCompatStartLoop.call(this, JSON.stringify(cfg));
};
"""


def patch_new_build(src):
    def rep(old, new, count=1):
        nonlocal src
        n = src.count(old)
        if n != count:
            raise SystemExit('新版补丁定位失败（出现 %d 次，期望 %d 次）：%r' % (n, count, old[:80]))
        src = src.replace(old, new)

    # 版本校验：两个版本都认，新版用新的接口指纹
    rep('    if (GA.size !== GAME_ASSEMBLY_VERIFIED_SIZE) {',
        '    if (GA.size !== GAME_ASSEMBLY_VERIFIED_SIZE && !tbhNewBuild()) {')
    rep('    anchors.forEach(function (anchor) {',
        '    if (tbhNewBuild()) anchors = TBH_NEW_ANCHORS;\n    anchors.forEach(function (anchor) {')
    # 物品移动管理器 sj -> tc
    rep("resolveCubeBridgeMethod(AUTO_DEPOSIT_BRIDGE_CURRENT.moveRequest)",
        "resolveCubeBridgeMethod(tbhNewBuild() ? TBH_NEW_MOVE_REQUEST : AUTO_DEPOSIT_BRIDGE_CURRENT.moveRequest)")
    rep("classInfo('', 'sj')", "classInfo('', tbhName('sj'))", src.count("classInfo('', 'sj')"))
    rep(".klass, 'sj')", ".klass, tbhName('sj'))", src.count(".klass, 'sj')"))
    rep("var moveManagerType = bridge.current ? 'sj' : 'ra';",
        "var moveManagerType = bridge.current ? tbhName('sj') : 'ra';")
    rep("==='sj.<>c') {closureClass=candidate;break;}",
        "===tbhName('sj')+'.<>c') {closureClass=candidate;break;}")
    rep("field=fields.fieldInfos['<>9__19_0'];", "field=fields.fieldInfos[tbhName('<>9__19_0')];")
    # 一键存入（材料箱清扫用）tc.kdn；新版没有可靠的翻页接口，满包按页清仓关掉，靠逐件存仓
    rep('    var depositAll = resolveCubeBridgeMethod(profile.depositAll);\n'
        '    var switchPage = resolveCubeBridgeMethod(profile.switchPage);\n'
        '    if (profile === FULL_BACKPACK_DEPOSIT_BRIDGE_CURRENT) {',
        '    var tbhNb = tbhNewBuild() && profile === FULL_BACKPACK_DEPOSIT_BRIDGE_CURRENT;\n'
        '    var depositAll = resolveCubeBridgeMethod(tbhNb ? TBH_NEW_DEPOSIT_ALL : profile.depositAll);\n'
        '    var switchPage = tbhNb ? null : resolveCubeBridgeMethod(profile.switchPage);\n'
        "    if (tbhNb) verifyManagedMethodShape('tc.kdn', depositAll, 'System.Void', ['ESlotType', 'ESlotType']);\n"
        '    else if (profile === FULL_BACKPACK_DEPOSIT_BRIDGE_CURRENT) {')
    rep("    switchPage.fn = new NativeFunction(switchPage.ptr, 'void', ['pointer', 'int', 'pointer']);",
        "    if (switchPage) switchPage.fn = new NativeFunction(switchPage.ptr, 'void', ['pointer', 'int', 'pointer']);")
    rep("        if (!counts.backpackFull) return '';",
        "        if (!counts.backpackFull || tbhNewBuild()) return '';")
    # 箱子数据 vq.binj -> xl.bwpf
    rep("findClassByEnumeratedName('', 'vq')", "findClassByEnumeratedName('', tbhName('vq'))")
    rep("if (name === 'binj') preferred = field;", "if (name === tbhName('binj')) preferred = field;")
    # 开箱忙碌字段（StageBox）
    for f in ('bknd', 'bknf', 'bkmy'):
        rep('fields.%s ' % f, "fields[tbhName('%s')] " % f, src.count('fields.%s ' % f))
        rep('fields.%s)' % f, "fields[tbhName('%s')])" % f, src.count('fields.%s)' % f))
    # 交换收据 zw/zc -> SteamInventoryAdapter/bco
    rep("classInfo('', 'zw')", "tbhExchangeOwner()", src.count("classInfo('', 'zw')"))
    rep("classInfo('', 'zc')", "classInfo('', tbhName('zc'))", src.count("classInfo('', 'zc')"))
    rep("!== 'zc'", "!== tbhName('zc')")
    rep("=== 'zc'", "=== tbhName('zc')")
    for f in ('bjkb', 'bjkf', 'bjkg'):
        rep('state.fields.%s' % f, "state.fields[tbhName('%s')]" % f, src.count('state.fields.%s' % f))
    # 已解锁仓库页数 Stash.lau -> Stash.nhw
    rep("        var method = resolveCubeBridgeMethod(LITE_STASH_PAGES);\n"
        "        verifyManagedMethodShape('Stash.lau', method, 'System.Int32', []);",
        "        var method = resolveCubeBridgeMethod(tbhNewBuild()\n"
        "            ? { rva: 0x9a7180, className: 'Stash', methodName: 'nhy', argCount: 0 } : LITE_STASH_PAGES);\n"
        "        verifyManagedMethodShape('Stash.lau', method, 'System.Int32', []);")
    # 材料箱开关 wb.kbz -> xy.mbw（新版有同签名的假方法，按地址核对）
    rep("    var wb = findClassByEnumeratedName('', 'wb');\n"
        "    if (isBadPtr(wb)) throw new Error('材料箱管理类未找到');\n"
        "    var mi = il2cpp.classGetMethod(wb, Memory.allocUtf8String('kbz'), 0);\n"
        "    if (isBadPtr(mi)) throw new Error('材料箱开关接口未找到');",
        "    var wb = findClassByEnumeratedName('', tbhNewBuild() ? 'xy' : 'wb');\n"
        "    if (isBadPtr(wb)) throw new Error('材料箱管理类未找到');\n"
        "    var mi = il2cpp.classGetMethod(wb, Memory.allocUtf8String(tbhNewBuild() ? 'mbw' : 'kbz'), 0);\n"
        "    if (isBadPtr(mi)) throw new Error('材料箱开关接口未找到');\n"
        "    if (tbhNewBuild() && !methodPtr(mi).equals(B.add(0x978db0))) throw new Error('材料箱开关接口地址不对');")
    # ===== 合成（魔方）=====
    rep("    if (g_synthesisBridgeResolved) return g_synthesisBridgeResolved;\n    var profile = synthesisBridgeProfile();",
        "    if (g_synthesisBridgeResolved) return g_synthesisBridgeResolved;\n    tbhApplyNewSynthesisRows();\n    var profile = synthesisBridgeProfile();")
    rep("verifyManagedMethodShape('Cube.jkj', selectSpecificRecipe, 'System.Boolean', ['xp']);",
        "verifyManagedMethodShape('Cube.jkj', selectSpecificRecipe, 'System.Boolean', [tbhName('xp')]);")
    rep("verifyManagedMethodShape('Cube.jle', triggerRecipe, 'Cysharp.Threading.Tasks.UniTaskVoid', []);",
        "verifyManagedMethodShape('Cube.jle', triggerRecipe, 'Cysharp.Threading.Tasks.UniTaskVoid', tbhNewBuild() ? ['System.Boolean'] : []);")
    rep("verifyManagedMethodShape('Cube.jml', getSlotItem, 'vs', ['ESlotType', 'System.Int32']);",
        "verifyManagedMethodShape('Cube.jml', getSlotItem, tbhName('vs'), ['ESlotType', 'System.Int32']);")
    rep("                'Cysharp.Threading.Tasks.UniTaskVoid' || il2cpp.methodGetParamCount(triggerRecipe.mi) !== 0)",
        "                'Cysharp.Threading.Tasks.UniTaskVoid' || il2cpp.methodGetParamCount(triggerRecipe.mi) !== (tbhNewBuild() ? 1 : 0))")
    rep("        triggerRecipe.fn = new NativeFunction(triggerRecipe.ptr, 'void', ['pointer']);",
        "        triggerRecipe.fn = tbhNewBuild() ? tbhWrapTrigger(triggerRecipe) : new NativeFunction(triggerRecipe.ptr, 'void', ['pointer']);")
    rep("    var recipe = staticData.add(bridge.current ? 0x128 : 0x140).readPointer();\n"
        "    var actualType = staticData.add(bridge.current ? 0x244 : 0x254).readS32();",
        "    var recipe = staticData.add(bridge.current ? (tbhNewBuild() ? 0x1d8 : 0x128) : 0x140).readPointer();\n"
        "    var actualType = staticData.add(bridge.current ? (tbhNewBuild() ? 0x300 : 0x244) : 0x254).readS32();")
    rep("findMethodInfoByClassMethod('', 'xp', 'lel')", "findMethodInfoByClassMethod('', tbhName('xp'), tbhName('lel'))")
    rep("runtimeClassFields(cubeClass).fields.bike;", "runtimeClassFields(cubeClass).fields[tbhName('bike')];")
    rep("runtimeClassFields(il2cpp.methodGetClass(bridge.selectRecipe.mi)).fields.bikk;",
        "runtimeClassFields(il2cpp.methodGetClass(bridge.selectRecipe.mi)).fields[tbhName('bikk')];")
    rep("runtimeClassFields(il2cpp.objectGetClass(model)).fields.bjcd;",
        "runtimeClassFields(il2cpp.objectGetClass(model)).fields[tbhName('bjcd')];")
    rep("runtimeClassFields(il2cpp.objectGetClass(subRecipe)).fields.blby;",
        "runtimeClassFields(il2cpp.objectGetClass(subRecipe)).fields[tbhName('blby')];")
    # ===== 腐蚀 =====
    rep("    bridge.busy = method('', 'Cube', 'jix', 0x962470, 'bool', ['pointer']);",
        "    bridge.busy = tbhNewBuild() ? method('', 'Cube', 'lep', 0x8f8ab0, 'bool', ['pointer']) :\n"
        "        method('', 'Cube', 'jix', 0x962470, 'bool', ['pointer']);")
    rep("'CorrosionFunctionResult', 'Initialize', 0xaaafd0,", "'CorrosionFunctionResult', 'Initialize', tbhNewBuild() ? 0x9f40f0 : 0xaaafd0,")
    rep("'CorrosionFunctionResult', 'get_IsSuccess', 0xaab660,", "'CorrosionFunctionResult', 'get_IsSuccess', tbhNewBuild() ? 0x9f4780 : 0xaab660,")
    rep("'CorrosionFunctionResult', 'get_Error', 0xaaac80,", "'CorrosionFunctionResult', 'get_Error', tbhNewBuild() ? 0x9ba850 : 0xaaac80,")
    rep("'CorrosionFunctionResult', 'get_PollutionValue', 0xaab690,", "'CorrosionFunctionResult', 'get_PollutionValue', tbhNewBuild() ? 0x7ba4e0 : 0xaab690,")
    rep("    bridge.progress = method('', 'wh', 'khk', 0xa36230, 'int64', ['pointer', 'pointer']);\n"
        "    bridge.recipeType = method('', 'xp', 'lel', 0xa86a40, 'int', ['pointer', 'pointer']);",
        "    bridge.progress = tbhNewBuild() ? tbhNewPollutionReader() : method('', 'wh', 'khk', 0xa36230, 'int64', ['pointer', 'pointer']);\n"
        "    bridge.recipeType = tbhNewBuild() ? method('', 'zu', 'nlt', 0x9ad9b0, 'int', ['pointer', 'pointer']) :\n"
        "        method('', 'xp', 'lel', 0xa86a40, 'int', ['pointer', 'pointer']);")
    rep("    var controllerField = fields.birr;", "    var controllerField = fields[tbhName('birr')];")
    rep("    var progressField = controllerFields.biry;", "    var progressField = controllerFields[tbhName('biry')];")
    # 后台选腐蚀配方：新版配方目录 bwln / 当前配方 bwlr
    rep("    if (info.fields.bikg !== 0x108 || info.fields.bikk !== 0x128 ||",
        "    if (info.fields[tbhName('bikg')] !== (tbhNewBuild() ? 0x1b8 : 0x108) ||\n"
        "            info.fields[tbhName('bikk')] !== (tbhNewBuild() ? 0x1d8 : 0x128) ||")
    n = src.count("info.fieldInfos.bikg")
    rep("info.fieldInfos.bikg", "info.fieldInfos[tbhName('bikg')]", n)
    n = src.count("info.fieldInfos.bikk")
    rep("info.fieldInfos.bikk", "info.fieldInfos[tbhName('bikk')]", n)
    rep("                'System.Collections.Generic.Dictionary<TaskbarHero.Data.ERecipeType,xp>' ||",
        "                'System.Collections.Generic.Dictionary<TaskbarHero.Data.ERecipeType,' + tbhName('xp') + '>' ||")
    rep("info.fieldInfos[tbhName('bikk')]))) !== 'xp') {", "info.fieldInfos[tbhName('bikk')]))) !== tbhName('xp')) {")
    rep("managedType(recipeRow.value) !== 'xp') {", "managedType(recipeRow.value) !== tbhName('xp')) {")

    # 魔方窗口让开：新版不走交易船桥，也不走制作桥
    rep("    var ui = resolveSynthesisCubeUi();\n    var bridge = resolveCurrentTradeBridge();",
        "    var ui = resolveSynthesisCubeUi();\n    var bridge = (typeof tbhNewBuild === 'function' && tbhNewBuild()) ? tbhUnityGo() : resolveCurrentTradeBridge();")
    rep("    return String(liteCraftStatic('bikk')) + '|' + (readCubeSlotUids(resolveSynthesisBridge()) || []).join(',');",
        "    return String((typeof tbhNewBuild === 'function' && tbhNewBuild()) ? tbhCubeStaticPtr('bikk') : liteCraftStatic('bikk')) + '|' + (readCubeSlotUids(resolveSynthesisBridge()) || []).join(',');")

    # 运行时物品字典：新版在 xr 的静态 Dictionary<UInt64, zt.xr.xo>
    rep("    var k = findClassByEnumeratedName('', 'vu');", "    var k = findClassByEnumeratedName('', tbhName('vu'));")
    rep("            if (typeName.indexOf('Dictionary<System.UInt64,xo.vu.vs>') !== -1) {",
        "            if (typeName.indexOf(tbhNewBuild() ? 'Dictionary<System.UInt64,zt.xr.xo>' : 'Dictionary<System.UInt64,xo.vu.vs>') !== -1) {")

    # ===== 自动制作 =====
    rep("    ['bike', 'bikk'].forEach(function (n) { if (!info.fieldInfos[n]) throw new Error('魔方配方字段 ' + n + ' 未找到'); });",
        "    ['bike', 'bikk'].forEach(function (n) { if (!info.fieldInfos[tbhName(n)]) throw new Error('魔方配方字段 ' + tbhName(n) + ' 未找到'); });")
    rep("        var mi = il2cpp.classGetMethod(cube, Memory.allocUtf8String(name), args);",
        "        name = tbhName(name);\n        var mi = il2cpp.classGetMethod(cube, Memory.allocUtf8String(name), args);")
    rep("    il2cpp.fieldStaticGetValue(c.info.fieldInfos[name], st);", "    il2cpp.fieldStaticGetValue(c.info.fieldInfos[tbhName(name)], st);")
    rep("        if (isBadPtr(xp) || managedType(xp) !== 'xp') return;", "        if (isBadPtr(xp) || managedType(xp) !== tbhName('xp')) return;")
    # ===== 地图 / 关卡 =====
    rep("    if (fields.fields.bizp !== 0xa8 ||", "    if (fields.fields.bizp !== (tbhNewBuild() ? 0x120 : 0xa8) ||")
    rep("fields.bizd !== 0x38)", "fields.bizd !== (tbhNewBuild() ? 0xb0 : 0x38))", src.count("fields.bizd !== 0x38)"))
    rep("    if (fields.bizo !== 0xa4)", "    if (fields.bizo !== (tbhNewBuild() ? 0x11c : 0xa4))")
    rep("            soulStoneItemKey: value(['SoulStoneItemKey'], 0x94),\n            soulStoneAmount: value(['SoulStoneAmount'], 0x98)",
        "            soulStoneItemKey: tbhNewBuild() ? (Number(il2cppString(stageInfoPtr.add(0x98).readPointer())) || 0) : value(['SoulStoneItemKey'], 0x94),\n"
        "            soulStoneAmount: value(['SoulStoneAmount'], tbhNewBuild() ? 0xa0 : 0x98)")
    rep("    if (g_autoBossStageBridgeResolved) return g_autoBossStageBridgeResolved;\n    if (synthesisBridgeProfile() === SYNTHESIS_BRIDGE_CURRENT) {",
        "    if (g_autoBossStageBridgeResolved) return g_autoBossStageBridgeResolved;\n"
        "    if (tbhNewBuild()) Object.keys(TBH_NEW_STAGE).forEach(function (k) { AUTO_BOSS_STAGE_BRIDGE_CURRENT[k] = TBH_NEW_STAGE[k]; });\n"
        "    if (synthesisBridgeProfile() === SYNTHESIS_BRIDGE_CURRENT) {")
    rep("    var row = resolveCubeBridgeMethod({className:'xi', methodName:'kvw', argCount:3, rva:0xa4f080});",
        "    var row = resolveCubeBridgeMethod(tbhNewBuild() ? {className:'zn', methodName:'nci', argCount:3, rva:0x996270} :\n"
        "        {className:'xi', methodName:'kvw', argCount:3, rva:0xa4f080});")
    rep("            params[2] !== 'System.Boolean' || resultType !== 'System.Void') {",
        "            params[2] !== 'System.Boolean' || resultType !== (tbhNewBuild() ? 'Cysharp.Threading.Tasks.UniTaskVoid' : 'System.Void')) {")
    import re as _re
    src = src.replace("findClassByEnumeratedName('', 'xi')", "findClassByEnumeratedName('', tbhName('xi'))")
    src = src.replace("'xo.StageCache'", "tbhType('xo.StageCache')")
    src = _re.sub(r"\.(bizd|bizp|bizo|bizw|bgoq|bksa|bgwe)(?=[\s;),\]!=.|&?])", r"[tbhName('\1')]", src)
    src = _re.sub(r"'(bizw|bksa|bgoq)'", r"tbhName('\1')", src)

    # StageNode：手动选关 iko -> jtd，入场回调 iku -> jte
    rep("        methodName: 'iko', argCount: 0, rva: 0x8fe860});",
        "        methodName: tbhName('iko'), argCount: 0, rva: tbhNewBuild() ? 0xf6a2b0 : 0x8fe860});")
    rep("findMethodInfo('TaskbarHero', 'StageNode', 'iku', 1);", "findMethodInfo('TaskbarHero', 'StageNode', tbhName('iku'), 1);")
    rep("cstr(il2cpp.methodGetName(currentCallbackMethod)) !== 'iku' ||", "cstr(il2cpp.methodGetName(currentCallbackMethod)) !== tbhName('iku') ||")

    # 新版 StageManager 不再持有当前关卡缓存，改读 zn 的当前关卡字段（12-17 版叫 bxdg，12-21 版叫 bxef）。2026-12-20 实测：人在瘟疫 20 层时它就是那一关，
    # 而前一个字段是“正要去的关卡”，进去后变回 -1；原先读那个，人在瘟疫也当成在普通图，反复去点传送门、等到超时
    rep("function activeStageManagerStageInfo() {\n    if (synthesisBridgeProfile() !== SYNTHESIS_BRIDGE_CURRENT) return null;\n",
        "function activeStageManagerStageInfo() {\n    if (synthesisBridgeProfile() !== SYNTHESIS_BRIDGE_CURRENT) return null;\n"
        "    if (tbhNewBuild()) {\n"
        "        var tbhStage = null;\n"
        "        try { tbhStage = readAutoBossStageInfo(currentStageCachePointer()); } catch (e) {}\n"
        "        if (tbhStage) tbhStage.mapSource = 'zn.' + tbhName('bizp');\n"
        "        return tbhStage;\n"
        "    }\n")

    return src


def patch(src):
    def rep(old, new, count=1):
        nonlocal src
        n = src.count(old)
        if n != count:
            raise SystemExit('补丁定位失败（出现 %d 次，期望 %d 次）：%r' % (n, count, old[:80]))
        src = src.replace(old, new)

    # 1. 每帧 JS 钩子 -> 原生闸门
    rep('    g_updateListener = Interceptor.attach(g_eventSystemUpdatePtr, {\n        onEnter: function () {',
        '    g_updateListener = tbhLiteAttachGate(g_eventSystemUpdatePtr, {\n        onEnter: function () {')
    # 2. 启动时不装被动追踪钩子（也就不会启动 700ms 一次的开箱日志轮询）
    rep('try { requireCurrentGameBuild(); installPassiveSynthesisTrace(); }',
        'try { requireCurrentGameBuild(); }')
    # 3. 去掉常驻定时器
    rep('    g_statusDumpTimer = setInterval(writeRuntimeStatusDump, 30000);\n    setTimeout(writeRuntimeStatusDump, 3000);',
        '    // [lite] 状态文件转储已移除')
    rep('    setInterval(runTask2TradeShipProbe, 500);', '    // [lite] 交易船探针已移除')
    rep("tradeShipState('正在检查交易船槽位与冷却 X')", "tradeShipState('正在检查交易船空位')")
    rep('var TRADE_SHIP_X_EXECUTION_ENABLED = true;', 'var TRADE_SHIP_X_EXECUTION_ENABLED = false; // [lite] X 是下载回游戏，不点')
    rep('setTimeout(function () {\n    try {\n        var diagnosis = JSON.parse(corrosionPollutionDiagnostics());',
        'if (false) setTimeout(function () {\n    try {\n        var diagnosis = JSON.parse(corrosionPollutionDiagnostics());')
    # 4. 每轮不再打印材料仓结构诊断
    rep('    logMaterialStashStructure(false);\n    if (g_autoBossEnabled)',
        '    if (g_autoBossEnabled)')
    # 5. 启动时不再做污染度字段全量诊断（只有读取失败才会记日志）
    rep('    if (g_autoCorrosionEnabled) {\n        resolveCorrosionBridge();\n        if (Date.now() - g_corrosionLastPollErrorLogAt > 60000) {',
        '    if (g_autoCorrosionEnabled) {\n        resolveCorrosionBridge();\n        if (false) {')
    # 6. 开了自动开箱或合成才装结果监听（开箱掉落记录、合成回包确认都靠它）
    rep('    g_boxOpenDelayMs = Math.max(1800, parseInt(cfg.boxOpenDelayMs, 10) || 1800);',
        '    g_boxOpenDelayMs = Math.max(1800, parseInt(cfg.boxOpenDelayMs, 10) || 1800);\n'
        '    if (cfg.autoOpenBoxes === true || cfg.mainEnabled === true) {\n'
        '        try { installPassiveSynthesisTrace(); }\n'
        '        catch (litePassiveError) { boxLog(\'开箱结果监听安装失败：\' + chineseError(litePassiveError)); }\n'
        '    }')
    # 7. 开箱产物补全品级
    rep('                mapName: (function () { try { return fridaStageName(currentAutoBossStage()); } catch (mapError) { return \'\'; } })(),\n'
        '                consumedCount: metadata.consumedCount,\n'
        '                produced: produced,',
        '                mapName: (function () { try { return fridaStageName(currentAutoBossStage()); } catch (mapError) { return \'\'; } })(),\n'
        '                consumedCount: metadata.consumedCount,\n'
        '                produced: liteEnrichProduced(produced, gameLogProduced),')
    # 仓库满的提示、腐蚀的仓库占用都按已解锁的仓库算
    rep("g_lastDepositResult = '7 个仓库均已满，等待出现空位' +", "g_lastDepositResult = liteStashFullText() + '，等待出现空位' +")
    rep("depositLog('自动存仓暂停：7 个仓库均已满。' +", "depositLog('自动存仓暂停：' + liteStashFullText() + '。' +")
    rep("    var warehouseCapacity = STASH_SLOT_COUNT;\n    var warehouseUsed = Math.max(0, Number(counts.stash) || 0);\n",
        "    var warehouse = liteStashUsage(counts);\n    var warehouseCapacity = warehouse.capacity;\n    var warehouseUsed = warehouse.used;\n")
    rep("    var warehouseUsed = Math.max(0, Number(counts.stash) || 0);\n    var warehousePercent = warehouseUsed * 100 / STASH_SLOT_COUNT;\n",
        "    var warehouse = liteStashUsage(counts);\n    var warehouseUsed = warehouse.used;\n    var warehousePercent = warehouseUsed * 100 / warehouse.capacity;\n")
    rep("本账号仓库 ' + warehouseUsed + '/' + STASH_SLOT_COUNT + ' 格", "本账号仓库 ' + warehouseUsed + '/' + warehouse.capacity + ' 格", 2)
    # 8. 主线程队列认识“回普通图”任务
    rep("                    } else if (item.action === 'autoPlagueStageSwitch') {\n"
        "                        processAutoPlagueStageSwitch(item);",
        "                    } else if (item.action === 'liteNormalStageSwitch') {\n"
        "                        liteProcessNormalStageSwitch(item);\n"
        "                    } else if (item.action === 'liteNormalUiRoute') {\n"
        "                        liteProcessNormalUiRoute(item);\n"
        "                    } else if (item.action === 'liteMaterialSweep') {\n"
        "                        liteProcessMaterialSweep(item);\n"
        "                    } else if (item.action === 'liteCraft') {\n"
        "                        liteProcessCraft(item);\n"
        "                    } else if (item.action === 'liteCraftReset') {\n"
        "                        liteProcessCraftReset(item);\n"
        "                    } else if (item.action === 'liteServerPopupOk') {\n"
        "                        liteProcessServerPopupOk(item);\n"
        "                    } else if (item.action === 'autoPlagueStageSwitch') {\n"
        "                        processAutoPlagueStageSwitch(item);")
    # 只延后常规扫描。地图限流之后再抽取，保留忙时轮询、快速唤醒和连续开箱的节奏。
    rep('    g_cycleNextDueAt = Date.now() + scheduledDelay;',
        '    if (delayOverrideMs === g_intervalMs && scheduledDelay > 2000) scheduledDelay += liteScanJitter();\n'
        '    g_cycleNextDueAt = Date.now() + scheduledDelay;')
    rep('g_boxSweepActive ? 2000 : g_boxScanIntervalMs',
        'g_boxSweepActive ? 2000 : g_boxScanIntervalMs + liteScanJitter()')
    out = GATE_JS + '\n' + NEW_BUILD_JS + '\n' + src + '\n' + FOOTER_JS + '\n' + NEW_BUILD_FOOTER
    return patch_new_build(out)


def main():
    if len(sys.argv) != 2:
        sys.exit('用法：python build_js.py 原版TBH助手.exe的路径')
    exe = sys.argv[1]
    src = extract_js(exe)
    out = patch(src)
    path = os.path.join(HERE, 'tbh_butler.js')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(out)
    print('已生成', path, len(out), '字节')
    build_items(exe)


if __name__ == '__main__':
    main()
