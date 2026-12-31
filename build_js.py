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
        g_liteMainThread = Process.getCurrentThreadId();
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

// ==== TBH Butler: 不调用引擎，直接看界面开没开 ====
// 脚本线程不能调用 Unity 自己的函数（get_gameObject、FindObjectsOfType 这类）：它们要抢引擎内部的
// 对象锁，撞上游戏正在建、删对象时锁会丢，游戏主线程从此一直等，窗口“未响应”（2026-12-26 15:15 抓到的现场）。
// 所以只读内存里现成的状态。各字段的位置从引擎自己的读取函数里取，认不出来就报错，不乱读。
var g_liteMainThread = 0;

// 这件东西在的格子里有没有上锁的
function liteSlotLocked(sources) {
    return (sources || []).some(function (s) { return s.locked === true; });
}
var g_liteUnityLayout = null;
function liteUnityCode(name, pattern) {
    var p = il2cpp.resolveIcall(Memory.allocUtf8String(name));
    if (isBadPtr(p)) throw new Error('引擎里没有 ' + name);
    for (var i = 0; i < 3 && p.readU8() === 0xe9; i++) p = p.add(5 + p.add(1).readS32());   // 只是个跳板
    var code = new Uint8Array(p.readByteArray(pattern.length)), field = -1;
    pattern.forEach(function (want, k) {
        if (want === null) field = code[k];
        else if (code[k] !== want) throw new Error('引擎里 ' + name + ' 的写法变了');
    });
    return field;
}
function liteUnityLayout() {
    if (g_liteUnityLayout) return g_liteUnityLayout;
    var lay = {
        // push rbx; sub rsp,20h; mov rdx,[rcx+??]
        gameObject: liteUnityCode('UnityEngine.Component::get_gameObject_Injected',
            [0x40, 0x53, 0x48, 0x83, 0xec, 0x20, 0x48, 0x8b, 0x51, null]),
        // movzx eax, byte ptr [rcx+??]; ret
        self: liteUnityCode('UnityEngine.GameObject::get_activeSelf_Injected', [0x0f, 0xb6, 0x41, null, 0xc3]),
        // push rbx; sub rsp,20h; cmp byte ptr [rcx+??],0FFh
        hierarchy: liteUnityCode('UnityEngine.GameObject::get_activeInHierarchy_Injected',
            [0x40, 0x53, 0x48, 0x83, 0xec, 0x20, 0x80, 0x79, null, 0xff]),
        // movss xmm0,[rcx+??]; ret
        alpha: liteUnityCode('UnityEngine.CanvasGroup::get_alpha_Injected', [0xf3, 0x0f, 0x10, 0x41, null, 0xc3])
    };
    g_liteUnityLayout = lay;
    return lay;
}
function liteUnityNative(managed) { return isBadPtr(managed) ? ptr(0) : managed.add(0x10).readPointer(); }
// 引擎把“连同上级都开着”记在一个字节里：0 没开，1 开着，0xff 还没算过。没算过时沿上级一层层看。
function liteGameObjectShown(go) {
    var lay = liteUnityLayout();
    for (var depth = 0; depth < 64 && !isBadPtr(go); depth++) {
        var known = go.add(lay.hierarchy).readU8();
        if (known !== 0xff) return known !== 0;
        if (!go.add(lay.self).readU8() || (go.add(0xc).readU32() >>> 20 & 1)) return false;
        var transform = go.add(0x20).readPointer().add(8).readPointer();   // 第一个组件总是 Transform
        var parent = isBadPtr(transform) ? ptr(0) : transform.add(0x80).readPointer();
        if (isBadPtr(parent)) return true;
        go = parent.add(lay.gameObject).readPointer();
    }
    return false;
}
function liteComponentShown(component) {
    var native = liteUnityNative(component);
    return !isBadPtr(native) && liteGameObjectShown(native.add(liteUnityLayout().gameObject).readPointer());
}
function liteCanvasAlpha(group) {
    var native = liteUnityNative(group);
    return isBadPtr(native) ? 0 : native.add(liteUnityLayout().alpha).readFloat();
}
function liteStageUi() {
    var info = classInfo('TaskbarHero', 'UIManager');
    if (info.fields.Ui_Stage == null) return [];
    var manager = findStaticSingleton(info.klass, 'TaskbarHero.UIManager');
    var ui = isBadPtr(manager) ? ptr(0) : manager.add(info.fields.Ui_Stage).readPointer();
    return liteComponentShown(ui) ? [ui] : [];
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
            enabled: !!g_autoCorrosionEnabled, pending: !!g_corrosionPending, nextCheckAt: g_corrosionNextCheckAt },
        box: { enabled: !!g_autoOpenBoxes, boxes: g_lastBoxCount, attempts: g_boxAttemptCount,
            last: String(g_lastBoxOpenResult || '') },
        plague: { enabled: !!g_autoPlagueMapEnabled, last: String(g_autoPlagueLastResult || '') },
        trade: { enabled: !!g_autoTradeShipEnabled, count: g_tradeShipCount,
            last: g_autoTradeShipEnabled ? String(g_lastTradeShipResult || '') : '',
            prices: g_marketPriceItemCount, protectedKeys: g_liteTrade.protectedKeys },
        boss: { enabled: !!g_liteBoss.enabled, count: g_liteBoss.count, last: g_liteBoss.last },
        loadout: { on: !!g_liteLoadout.saved, count: g_liteLoadout.count, last: g_liteLoadout.last },
        altar: { enabled: !!g_liteAltar.enabled, count: g_liteAltar.count, fought: g_liteAltar.fought, last: g_liteAltar.last },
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
orderedStashTarget = function (bridge, row, source) {
    if (!bridge.current) return liteOrigOrderedStashTarget.apply(this, arguments);
    scanInventory();
    var limit = liteReadStashPages() * STASH_PAGE_SIZE;
    var index = Number((g_lastSourceCounts || {}).firstEmptyStashIndex);
    var hasEmpty = Number.isInteger(index) && index >= 0 && index < limit;
    var stack = liteStashStackTarget(row, source, limit, hasEmpty);
    if (stack) return stack;
    // 满了只返回空，不设 g_depositRetryAt：那段时间会被当成“忙”，合成、腐蚀跟着停，就永远腾不出空位
    return hasEmpty ? stashTargetFromFlatIndex(index) : null;
};

// 同一种材料先叠到仓库里没满的那堆上。游戏的移动接口碰到目标格是同一个编号就自己合并，
// 编号不同它会对调，所以只认同编号。普通仓库每格最多几个：以前一律 5 个，2026-12-30 起按物品算
// （灵魂石碎片 50 个，别的材料还是 5 个），问游戏自己的 xr.cwix(物品键)，问不到按 5 个。
var LITE_STASH_STACK = 5;
var LITE_STACK_LIMIT = { rva: 0x944690, className: 'xr', methodName: 'cwix', argCount: 1 };
var g_liteStackLimit = { method: null, failed: false };
function liteStashStackLimit(itemKey) {
    var s = g_liteStackLimit;
    if (s.failed || !tbhNewBuild()) return LITE_STASH_STACK;
    try {
        if (!s.method) {
            var method = resolveCubeBridgeMethod(LITE_STACK_LIMIT);
            verifyManagedMethodShape('xr.cwix', method, 'System.Int32', ['System.Int32']);
            method.fn = new NativeFunction(method.ptr, 'int', ['int', 'pointer']);
            s.method = method;
        }
        var count = s.method.fn(Number(itemKey), s.method.mi) | 0;
        return count > 0 && count <= 999 ? count : LITE_STASH_STACK;
    } catch (e) {
        s.failed = true;
        depositLog('自动存仓：问不到每格能叠几个（' + chineseError(e) + '），按 5 个算。');
        return LITE_STASH_STACK;
    }
}
var g_liteNoStack = {};   // 叠不上去的材料：物品键 -> 到什么时候为止不再试
function liteStashStackTarget(row, source, limit, hasEmpty) {
    if (!row || !source || !liteIsMaterialKey(row) || g_liteNoStack[String(row.itemKey)] > Date.now()) return null;
    var now = (g_lastPlacedRows || []).filter(function (r) { return String(r.uid) === String(row.uid); })[0];
    var places = now && now.sources || [];
    var from = places.filter(function (p) { return p.source === '背包' && p.index === source.index; })[0];
    if (!from) return null;
    var most = liteStashStackLimit(row.itemKey);
    // 合并后两边的锁会并到一起，所以锁的状态不一样就不叠
    var stacks = places.filter(function (p) {
        return p.source === '仓库' && p.index >= 0 && p.index < limit && p.quantity < most && !p.locked === !from.locked;
    });
    var room = stacks.reduce(function (sum, p) { return sum + most - p.quantity; }, 0);
    // 叠不完、剩下的还得占一格，那就整堆放空格，少动一次
    if (!room || (hasEmpty && room < from.quantity)) return null;
    stacks.sort(function (a, b) { return b.quantity - a.quantity || a.index - b.index; });
    var fit = stacks.filter(function (p) { return p.quantity + from.quantity <= most; })[0] || stacks[stacks.length - 1];
    var target = stashTargetFromFlatIndex(fit.index);
    target.room = most - fit.quantity;
    return target;
}
function liteStackRefused(pending) {
    g_liteNoStack[String(pending.row.itemKey)] = Date.now() + 30 * 60000;
    g_depositPending = null;
    g_depositQueued = false;
    g_lastDepositResult = '没能叠到仓库里原有的那堆上，改放空格';
    depositLog('自动存仓：' + autoDepositItemLabel(pending.row) + '没能叠到原有的那堆上，30 分钟内放空格。');
}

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
    if (context.cancelled) g_liteNormalNextCheckAt = Date.now() + 10000;
    else if (context.failureReason) {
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
// 放之前逐种问游戏收不收：没有格子的一直存普通仓库，暂时放不下的 30 分钟后再试。
var LITE_FOREVER = 8e15;   // 一直不到期。别写 Infinity：Frida 自带的 JS 引擎里 Infinity > 1 是假的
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
        !(g_liteSweep.ineligible[String(row.itemKey)] > Date.now()) && backpackSourceForDeposit(row) != null;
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

// 问游戏某种材料能不能进材料箱，只查不放（xy.mby -> EAddMaterialStashResult，0 是能放）。
// 只在游戏主线程调用；这版游戏没有核对过的接口就返回 -1（不知道）。旁边的 mbz 签名一样但会真的放进去，所以按地址核对
var LITE_BOX_ASK = { rva: 0x9789b0, className: 'xy', methodName: 'mby', argCount: 4 };
var LITE_BOX_REFUSAL = { 1: '没有材料箱 DLC', 2: '游戏的材料箱里没有它的格子', 3: '箱里那格的编号对不上', 5: '箱里放满了' };
function liteBoxAnswer(it) {
    if (!tbhNewBuild()) return -1;
    try {
        if (!g_liteSweep.ask) {
            var method = resolveCubeBridgeMethod(LITE_BOX_ASK);
            verifyManagedMethodShape('xy.mby', method, 'EAddMaterialStashResult', ['System.Int32', 'System.UInt64', 'System.Int32', 'System.Int32']);
            method.fn = new NativeFunction(method.ptr, 'int', ['int', 'uint64', 'int', 'pointer', 'pointer']);
            g_liteSweep.ask = method;
        }
        var out = Memory.alloc(8);
        out.writeS32(0);
        return g_liteSweep.ask.fn(Number(it.itemKey), uint64(String(it.uid)), it.bag, out, g_liteSweep.ask.mi) | 0;
    } catch (e) {
        if (!g_liteSweep.askFailed) liteSweepLog('材料箱：问不到收不收（' + chineseError(e) + '），改成放了再看。');
        g_liteSweep.askFailed = true;
        return -1;
    }
}

// 进没进箱看数量，不看背包里还有没有：同种材料编号相同，刚好又掉一个会被当成没放进去
function liteSweepArrived(it) {
    var at = currentPlacementSources(it.uid);
    return placementQuantity(at, '背包') < it.bag || placementQuantity(at, MATERIAL_STASH_SOURCE) > it.box;
}
function liteSweepSettle() {
    var pending = g_liteSweep.await, now = Date.now();
    pending.items.forEach(function (it) { it.arrived = it.arrived || liteSweepArrived(it); });
    var left = pending.items.filter(function (it) { return !it.arrived; });
    if (left.length && now < pending.deadlineAt) return '等待材料箱确认';
    g_liteSweep.await = null;
    var moved = pending.items.length - left.length;
    if (moved > 0) {
        g_liteSweep.moved += moved;
        g_depositCount += moved;
        g_lastDepositAt = now;
        g_lastDepositResult = '已把 ' + moved + ' 格材料放进材料箱';
        liteSweepLog('材料箱：放入 ' + moved + ' 格材料。');
    }
    if (left.length) {
        left.forEach(function (it) { g_liteSweep.ineligible[String(it.itemKey)] = now + 30 * 60000; });
        liteSweepLog('材料箱：' + left.map(function (it) { return it.itemKey; }).join('、') + ' 没放进去，30 分钟内存普通仓库。');
    }
    return '';
}

function liteMaterialSweepPass(scannedRows) {
    if (!g_autoDepositUnsynthable || !liteSweepActive()) return '';
    var now = Date.now();
    if (g_liteSweep.queued) return '材料箱存放任务正在执行';
    if (!scannedRows) scanInventory();
    var mats = (g_lastPlacedRows || []).filter(liteSweepRow);
    if (g_liteSweep.await) return liteSweepSettle();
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
    g_depositBatchActive = true;
    g_liteSweep.queued = true;
    g_queue.push({ action: 'liteMaterialSweep', at: now,
        items: mats.map(function (row) { return { uid: String(row.uid), itemKey: Number(row.itemKey) }; }) });
    g_lastDepositResult = '准备把 ' + mats.length + ' 格材料放进材料箱';
    return g_lastDepositResult;
}

// 游戏主线程执行；错误自己处理，不能落进原版通用错误分支
function liteProcessMaterialSweep(item) {
    g_liteSweep.queued = false;
    try {
        if (!g_running || !liteSweepActive()) return;
        if (!liteMaterialStashUnlocked()) throw new Error('游戏显示材料箱不可用');
        var refused = [], items = item.items.filter(function (it) {
            var at = currentPlacementSources(it.uid);
            it.bag = placementQuantity(at, '背包');
            it.box = placementQuantity(at, MATERIAL_STASH_SOURCE);
            if (it.bag <= 0) return false;
            var answer = liteBoxAnswer(it);
            if (answer <= 0) return true;
            g_liteSweep.ineligible[String(it.itemKey)] = answer === 2 ? LITE_FOREVER : Date.now() + 30 * 60000;
            refused.push(it.itemKey + '（' + (LITE_BOX_REFUSAL[answer] || '游戏返回 ' + answer) + '）');
            return false;
        });
        if (refused.length) liteSweepLog('材料箱：不收 ' + refused.join('、') + '，存普通仓库。');
        if (!items.length) return;
        var bridge = resolveFullBackpackDepositBridge();
        if (!bridge.current) throw new Error('当前游戏版本不支持');
        var info = classInfo('', 'sj');
        var manager = info.klass && !info.klass.isNull() ? findStaticSingleton(info.klass, 'sj') : ptr(0);
        if (isObviouslyInvalidPtr(manager)) throw new Error('物品移动管理器尚未初始化');
        bridge.depositAll.fn(manager, 1, MATERIAL_STASH_SLOT_TYPE, bridge.depositAll.mi);
        g_liteSweep.await = { items: items, deadlineAt: Date.now() + 10000 };
        g_lastDepositResult = '已把背包材料交给材料箱，等待确认';
        liteSweepSettle();   // 游戏当场就放好，马上核对，不给新掉落混进来的机会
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
    demand: {}, values: {}, baseIgnore: {}, protectedKeys: 0, pushedAt: 0 };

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
        g_liteTrade.values = payload.values || {};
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

// ==== TBH Butler: 80 和 90 级一起合成 ====
// 游戏“Lv.80~90”这一档收 80 级和 90 级的混着放（2026-12-25 从游戏配方表读到：材料至少第 8 档、平均等级 ≥ 80）。
// 平均 80 出 80 级 70%、90 级 30%；平均 ≥ 85 反过来；9 件全是 90 必出 90。所以尽量往 90 级凑：
// 90 级够 9 件就单独合；有 5~8 件时只用刚好 5 件（平均 85.6），其余配 80 级，多出来的 90 级留着；
// 不到 5 件就不混，混了也还是 30%，白搭进去几件 90 级。80 级自己够 9 件照旧单独合。
// 原版把 80 级放进 65~80 那一档，出来的只会更低。这一档要魔方 80 级。
var LITE_TOP = { key: '80+', min: 80, max: 90, tier: 9, cubeLevel: 80, high: 90, need: 5 };
var g_liteCrossLevel = true;   // 界面上的“跨等级”

// 魔方等级是 Cube 里唯一的静态 ObscuredInt（哈希、密文、密钥），明文 = (密文 - 密钥) ^ 密钥
function liteCubeLevel() {
    try {
        var cube = findClassByEnumeratedName('', 'Cube');
        var infos = runtimeClassFields(cube).fieldInfos;
        var names = Object.keys(infos).filter(function (n) {
            return (il2cpp.fieldGetFlags ? il2cpp.fieldGetFlags(infos[n]) & 0x10 : true) &&
                /\.ObscuredInt$/.test(cstr(il2cpp.typeGetName(il2cpp.fieldGetType(infos[n]))));
        });
        if (names.length !== 1) return 0;
        var st = Memory.alloc(32);
        il2cpp.fieldStaticGetValue(infos[names[0]], st);
        var key = st.add(8).readS32();
        var level = ((st.add(4).readS32() - key) | 0) ^ key;
        return level >= 1 && level <= 1000 ? level : 0;
    } catch (e) { return 0; }
}

function liteTopLevel(level) { return Number(level) >= LITE_TOP.min && Number(level) <= LITE_TOP.max; }

function liteSameLevel(level, batch) {
    return batch.levelKey === LITE_TOP.key ? liteTopLevel(level) : Number(level || 0) === Number(batch.level || 0);
}

function liteTopHighs(items) { return items.filter(function (x) { return Number(x.level) >= LITE_TOP.high; }).length; }

// 同类别、同品级的 80 和 90 级：90 级有 5~8 件、加上 80 级够 9 件，就并成一组
function liteMergeTopLevels(map, threshold) {
    if (!g_sameLevelSynthesis || !g_liteCrossLevel) return;
    var pools = {};
    Object.keys(map).forEach(function (k) {
        var g = map[k];
        if (g.categoryKey === 'material' || !liteTopLevel(g.level)) return;
        var to = g.categoryKey + '|' + LITE_TOP.key + '|g=' + g.gradeIdentity;
        (pools[to] = pools[to] || []).push(k);
    });
    Object.keys(pools).forEach(function (to) {
        var items = pools[to].reduce(function (all, k) { return all.concat(map[k].items); }, []);
        var highs = liteTopHighs(items);
        if (highs < LITE_TOP.need || highs >= threshold || items.length < threshold || liteCubeLevel() < LITE_TOP.cubeLevel) return;
        var first = map[pools[to][0]];
        pools[to].forEach(function (k) {
            var g = map[k];
            delete map[k];
            if (g === first) return;
            first.count += g.count;
            Object.keys(g.gradeCounts).forEach(function (n) { first.gradeCounts[n] = (first.gradeCounts[n] || 0) + g.gradeCounts[n]; });
        });
        first.items = items;
        first.levelKey = LITE_TOP.key;
        map[to] = first;
    });
}

// 混合批次放哪 9 件由这里定：90 级只用够数的，其余 80 级；后面是备用的
var liteTopOrigBatch = synthesisBatchFromGroup;
synthesisBatchFromGroup = function (g) {
    if (g.levelKey === LITE_TOP.key) {
        var high = g.items.filter(function (x) { return Number(x.level) >= LITE_TOP.high; });
        var low = g.items.filter(function (x) { return Number(x.level) < LITE_TOP.high; });
        var use = Math.max(LITE_TOP.need, g_threshold - low.length);
        g.items = high.slice(0, use).concat(low.slice(0, g_threshold - use), high.slice(use), low.slice(g_threshold - use));
    }
    return liteTopOrigBatch.apply(this, arguments);
};

// 游戏的自动填充不管凑几件 90 级，混合批次不用它，直接按上面的顺序一件件放
var liteTopOrigAutoFill = tryNativeSynthesisAutoFill;
tryNativeSynthesisAutoFill = function (bridge, item, batch) {
    if (batch.levelKey !== LITE_TOP.key) return liteTopOrigAutoFill.apply(this, arguments);
    item.autoFillFailure = '80-90 混合按程序挑的放';
    return false;
};

var liteTopOrigRecipeTier = synthesisRecipeTierForLevel;
synthesisRecipeTierForLevel = function (categoryKey, level) {
    if (categoryKey !== 'material' && liteTopLevel(level) && liteCubeLevel() >= LITE_TOP.cubeLevel)
        return { tier: LITE_TOP.tier, min: LITE_TOP.min, max: LITE_TOP.max };
    return liteTopOrigRecipeTier.apply(this, arguments);
};

// 65 级的传奇以上装备、首饰不合成，留着让人自己处理（用户 2026-12-25 定的）：合了最高只出 65 级，又很少凑得齐。
// 身上最高还不到 80 级的人，65 级正是主力，照常合；读不到身上装备时当作不合，合掉了拿不回来。
var LITE_KEEP = { min: 65, max: 80, grade: 3 };
var liteKeepOrigGradeRejection = synthesisGradeRejection;
synthesisGradeRejection = function (row, categoryKey) {
    var why = liteKeepOrigGradeRejection.apply(this, arguments);
    if (why || categoryKey === 'material' || !row) return why;
    var level = Number(row.level) || 0;
    if (level < LITE_KEEP.min || level >= LITE_KEEP.max || !(Number(row.gradeValue) >= LITE_KEEP.grade)) return why;
    var worn = liteWornMaxLevel();
    return worn > 0 && worn < LITE_KEEP.max ? why : '65 级的高品质装备留给玩家自己处理';
};

// ==== TBH Butler: 自己做的低级装备也腐蚀 ====
// 制作会出传奇、不朽的低级装备：高于腐蚀品级上限，又凑不齐 9 件同等级的去合成，只会占仓库。
// 毁了拿不回来，所以每一条都要能确认才动手，缺一样就留着：
//   是程序自己做出来的（按唯一编号认，不按样子猜）；品级不超过单独设的上限；没上锁；
//   比身上穿的最高等级低 30 级以上（自己还在低等级时，做出来的可能正好能穿）；
//   有 24 小时内的市场价，而且低于交易船最低价（不管有没有人求购、成交多少）。
// 其余保护（穿着的、合成忽略列表、能卖的、腐蚀类别开关）沿用原来的判断。
var g_liteCrafted = { enabled: false, maxGrade: 4, uids: {}, levelGap: 30 };

function liteCraftedRemember(uid) { if (uid) g_liteCrafted.uids[String(uid)] = true; }

function liteWornMaxLevel() {
    return Object.keys(g_lastEquippedUids || {}).reduce(function (max, uid) {
        var info = g_lastRuntimeItemInfoByUid[uid];
        return Math.max(max, Number(info && info.level) || 0);
    }, 0);
}

function liteCraftedJunk(row) {
    if (!g_liteCrafted.enabled || !row || g_liteCrafted.uids[String(row.uid)] !== true) return false;
    if (row.categoryKey !== 'equipment' || row.locked !== false || row.gradeValue == null) return false;
    var grade = Number(row.gradeValue), level = Number(row.level) || 0;
    if (!(grade >= 0 && grade <= g_liteCrafted.maxGrade)) return false;
    if (!(level > 0 && level + g_liteCrafted.levelGap <= liteWornMaxLevel())) return false;
    // values 是在售价和求购价里高的那个，和交易船按哪种价算无关
    var value = marketPriceIsFresh() ? Number(g_liteTrade.values[String(row.itemKey)]) || 0 : 0;
    return value > 0 && value + 0.000000001 < g_tradeShipMinPriceCny;
}

var liteCraftedOrigCandidate = corrosionCandidate;
corrosionCandidate = function (row) {
    if (liteCraftedOrigCandidate.apply(this, arguments)) return true;
    var rule = g_corrosionCategoryRules.equipment;
    if (!rule || rule.enabled !== true || !(Number(rule.maxGrade) < g_liteCrafted.maxGrade) || !liteCraftedJunk(row)) return false;
    // 只把品级上限临时放宽，别的保护照样过一遍
    var keep = rule.maxGrade;
    rule.maxGrade = g_liteCrafted.maxGrade;
    try { return liteCraftedOrigCandidate.apply(this, arguments); }
    finally { rule.maxGrade = keep; }
};

var liteCraftedStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {};
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    g_liteCrossLevel = cfg.crossLevelSynthesis !== false;
    g_liteCrafted.enabled = cfg.liteCorrodeCrafted === true;
    g_liteCrafted.maxGrade = Math.max(0, Math.min(9, parseInt(cfg.liteCorrodeCraftedMaxGrade, 10) || 0));
    (cfg.liteCraftedUids || []).forEach(liteCraftedRemember);
    return liteCraftedStartLoop.apply(this, arguments);
};

// ==== TBH Butler: 改了腐蚀设置马上重新检查 ====
// 原版只有腐蚀从关到开时才马上检查，改触发线要等到下一次（默认 5 分钟），这段时间状态还是按旧的线写的，日志也没有。
var g_liteCorrosionSaid = '';

function liteCorrosionRuleText() {
    var names = { equipment: '装备', accessory: '首饰', material: '材料', relic: '圣物' };
    return Object.keys(names).filter(function (k) { return (g_corrosionCategoryRules[k] || {}).enabled === true; })
        .map(function (k) { return names[k] + '到' + gradeZh(g_corrosionCategoryRules[k].maxGrade); }).join('、') || '没勾类别';
}

var liteCorrosionStartLoop = startLoop;
startLoop = function () {
    var result = liteCorrosionStartLoop.apply(this, arguments);
    g_liteCorrosionSaid = '';
    if (g_autoCorrosionEnabled) {
        g_corrosionNextCheckAt = 0;
        g_corrosionBatchActive = false;   // 正在按旧条件腐蚀的，也重新判断
        g_corrosionLastResult = '按新设置重新检查';
    }
    return result;
};

// 条件到没到，变了才写一行日志
var liteCorrosionOrigAllows = corrosionThresholdAllows;
corrosionThresholdAllows = function (rows) {
    var before = g_corrosionNextCheckAt, active = g_corrosionBatchActive;
    var ok = liteCorrosionOrigAllows.apply(this, arguments);
    if (active || g_corrosionNextCheckAt === before) return ok;
    var s = g_corrosionThresholdState, say = ok ? 'yes' : 'no';
    if (say === g_liteCorrosionSaid) return ok;
    g_liteCorrosionSaid = say;
    corrosionLog((ok ? '条件到了，开始腐蚀' : '条件没到，先不腐蚀') + '：' + liteCorrosionRuleText() +
        '；污染度 ' + (s.pollution >= 0 ? s.pollution : '没读到') + '（低于 ' + s.pollutionThreshold + ' 腐蚀），仓库占用 ' +
        s.warehousePercent.toFixed(0) + '%（达到 ' + s.warehouseThresholdPercent + '% 腐蚀），能腐蚀的有 ' +
        (rows || []).filter(function (row) { return corrosionCandidate(row); }).length + ' 件。');
    return ok;
};

// ==== TBH Butler: 合成只用魔方已解锁的档 ====
// 每一档要的魔方等级写在游戏配方表里（2026-12-25 读到：第 2 档 10 级，往上每档加 10，第 9 档 80 级），没到就切不过去。
// 原版合材料总从第 9 档试起，切不过去就把整个合成停掉，魔方不到 80 级的人一直合不了。现在：
//   没解锁的档不试；装备、首饰换成装得下的低一档，没有就不拿去凑（不限等级时也不会拖住同组的低等级物品）；
//   读不到魔方等级时，被游戏拒绝的档记 30 分钟，材料当场换低一档；
//   等级明明够却切不过去，只跳过这一组 10 分钟，不降档（降了出的东西差），也不停合成。
var LITE_TIER_REFUSED = '游戏未切换到所需合成等级区间';
var g_liteTierNeed = null, g_liteTierRefused = {}, g_liteTierLocked = {}, g_liteTierSaid = '';

function liteTierNeeds() {
    if (g_liteTierNeed) return g_liteTierNeed;
    var need = {};
    try {
        var row = intPointerDictionaryRows(liteCraftStatic('bike'), 64).filter(function (r) { return r.key === 1; })[0];
        readListObjects(row.value).forEach(function (xp) {
            if (isBadPtr(xp) || managedType(xp) !== tbhName('xp')) return;
            var sub = xp.add(32).readPointer();
            if (!isBadPtr(sub) && sub.add(48).readS32() === 1) need[sub.add(56).readS32()] = sub.add(64).readS32();
        });
    } catch (e) { return {}; }
    if (Object.keys(need).length) g_liteTierNeed = need;
    return need;
}

function liteTierRefresh() {
    var level = liteCubeLevel(), need = level > 0 ? liteTierNeeds() : {}, locked = {};
    for (var t = 1; t <= 9; t++) {
        if (level > 0 && need[t] != null ? need[t] > level : g_liteTierRefused[t] > Date.now()) locked[t] = true;
    }
    g_liteTierLocked = locked;
    var tiers = Object.keys(locked), say = tiers.join(',');
    if (say !== g_liteTierSaid && tiers.length) log('魔方' + (level > 0 ? ' ' + level + ' 级' : '等级没读到') +
        '，合成第 ' + tiers.join('、') + ' 档还没解锁，先用低的档。');
    g_liteTierSaid = say;
    return locked;
}

var liteTierOrigForLevel = synthesisRecipeTierForLevel;
synthesisRecipeTierForLevel = function (categoryKey, level) {
    var recipe = liteTierOrigForLevel.apply(this, arguments);
    if (!(Number(level) > 0) || !g_liteTierLocked[recipe.tier]) return recipe;
    return (CURRENT_SYNTHESIS_LEVEL_BANDS[categoryKey] || []).reduce(function (best, b) {
        return b[0] < recipe.tier && b[2] >= Number(level) && !g_liteTierLocked[b[0]] ? { tier: b[0], min: b[1], max: b[2] } : best;
    }, recipe);
};

var liteTierOrigGroupRows = groupRows;
groupRows = function (rows, options) {
    var locked = liteTierRefresh();
    if (!Object.keys(locked).length) return liteTierOrigGroupRows.apply(this, arguments);
    var groups = liteTierOrigGroupRows.call(this, rows.filter(function (row) {
        return !(Number(row.level) > 0) || !locked[synthesisRecipeTierForLevel(row.categoryKey, row.level).tier];
    }), options);
    groups.forEach(function (g) {
        if (g.recipeTiers && g.recipeTiers.length > 1) g.recipeTiers = g.recipeTiers.filter(function (t) { return !locked[t]; });
    });
    return groups;
};

var liteTierOrigSynthesis = processNativeSynthesisQueueItem;
processNativeSynthesisQueueItem = function (item) {
    try { return liteTierOrigSynthesis.apply(this, arguments); }
    catch (e) {
        var batch = item && item.batch;
        if (!batch || String(e && e.message || e).indexOf(LITE_TIER_REFUSED) < 0) throw e;
        var tier = Number(batch.recipeTier), level = liteCubeLevel();
        if (!(level > 0 && liteTierNeeds()[tier] != null)) {
            g_liteTierRefused[tier] = Date.now() + 30 * 60000;
            var lower = (batch.recipeTiers || []).filter(function (t) { return t < tier; });
            if (lower.length) {
                batch.recipeTiers = lower;
                item.initialized = false;
                item.deferUntil = Date.now() + 50;
                g_queue.unshift(item);
                log('游戏不给切合成第 ' + tier + ' 档，换第 ' + lower[0] + ' 档。');
                return;
            }
        }
        var why = '游戏不给切合成第 ' + tier + ' 档' + (level > 0 ? '（魔方 ' + level + ' 级）' : '，多半是魔方等级不够');
        g_synthesisAutoFillRejectedGroups[batch.key] = { reason: why, at: Date.now(), retryAt: Date.now() + 10 * 60000 };
        finishRecoverableSynthesisBatch(resolveSynthesisBridge(), item, why);
    }
};

// ==== TBH Butler: 蓝色及以下制作材料先制作成装备，成品交给腐蚀 ====
// 魔方“制作”配方（ERecipeType.CRAFTING=2）按档位用矿石/锭做一件随机装备：
// 1 档木材/皮革，2 档石头/铜块，3-4 档青铜锭/铁锭，5 档银锭/金锭……每档还要金币和等级。
// 2026-12-13 实测：Cube.jkj(档位配方) 选档，Cube.jjt(EItemCraftingType) 选部位，
// Cube.jmg(来源, 索引, 数量, false) 放材料；材料箱里的东西当时返回“物品无效”
// （位置给错了：材料箱要给物品编号，当时给的是第几格）。1.0.14 起背包、仓库、材料箱里的都用，背包和仓库的优先。
// 开着制作时这些材料不参与合成，也不主动放进材料箱。
// 饰品（部位 6）要用宝石，不做。做出来的装备按现有腐蚀规则处理。
var CRAFT_TYPE_NAMES = ['主武器', '副武器', '头盔', '护甲', '手套', '鞋子', '饰品'];
// 专做：Lv.10~20 副武器（2 档，皮革×1 + 铜块×1，500 金币）有机会出至宝冰冻法球，能卖钱。
// 开着时这两种材料只留给它，不拿去做主武器或 1 档副武器；材料箱里的也用。
var LITE_ORB = { tier: 2, type: 1, name: 'Lv.10~20 副武器', keys: { 140003: '皮革', 140004: '铜块' } };
// 丰饶灵魂石（制作类型 8 = MaterialDungeonSoulstone，进资源圣所用）：空灵魂石×1 + 灵魂石碎片×2~5。
// 下标是难度：普通、噩梦、地狱、折磨。2026-12-20 从游戏配方表读到，材料用量以游戏当时的表为准。
var LITE_STONE = { type: 8, shard: 191101, empty: 191001, made: [191201, 195201], tiers: [2, 4, 6, 7],
    names: ['普通', '噩梦', '地狱', '折磨'] };
// 石头默认做鞋子（用户 2026-12-25 定的），别的锭照旧从主武器往后找第一个材料够的部位
var LITE_FIRST_TYPE = { 2: 5 };
var g_liteCraft = { enabled: false, general: false, orb: false, stone: -1, noStashUntil: 0, maxGrade: 2, queued: false, pending: null, count: 0, last: '',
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
        addOne: m('jmg', 4, 'int', ['int', 'int', 'int', 'bool', 'pointer'],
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

// 可用的制作材料：背包、普通仓库、材料箱里没锁、没穿、不在等服务器的。
// 材料箱：灵魂石 2026-12-24 起实测能从里面放进魔方；矿石、锭以前不拿，进了材料箱就一直堆着
function liteCraftStock(rows) {
    var stock = {};
    (rows || []).forEach(function (row) {
        if (!row || !(liteCraftKey(row.itemKey) || liteStoneKey(row.itemKey)) || row.locked || row.equipped || row.serverPending ||
                row.deletedInServer || row.temporaryBlocked) return;
        (row.sources || []).forEach(function (s) {
            var key = String(row.itemKey);
            var slotType = s.source === '背包' ? 1 : s.source === '仓库' ? 2 :
                s.source === '材料仓库' && (liteStoneKey(key) || g_liteCraft.noStashUntil <= Date.now()) ? 6 : 0;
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
        var types = [0, 1, 2, 3, 4, 5], firstType = LITE_FIRST_TYPE[recipe.tier];
        if (firstType) types = [firstType].concat(types.filter(function (t) { return t !== firstType; }));
        for (var t = 0; t < types.length; t++) {
            var type = types[t];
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
        if (!p.stone) made.forEach(function (m) { liteCraftedRemember(m.uid); });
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
    var bridge = null, step = '准备';   // 游戏函数报错只有一句 system error，记下当时在做哪步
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
        step = '切换配方';
        bridge.reset.fn(bridge.reset.mi);
        // 已经停在这个配方上时游戏回 false，所以只看现在选中的是不是它
        bridge.selectSpecificRecipe.fn(recipe.xp, bridge.selectSpecificRecipe.mi);
        if (!sameNativePointer(liteCraftStatic('bikk'), recipe.xp)) throw new Error('切换到制作配方失败');
        c.setType.fn(item.type, c.setType.mi);
        if (c.getType.fn(c.getType.mi) !== item.type) throw new Error('选择制作部位失败');
        step = '放材料';
        var picks = [];
        for (var i = 0; i < item.picks.length; i++) {
            var pick = item.picks[i], row = byUid[pick.uid];
            var source = row && (row.sources || []).filter(function (s) {
                return (pick.slotType === 1 && s.source === '背包') || (pick.slotType === 2 && s.source === '仓库') ||
                    (pick.slotType === 6 && s.source === '材料仓库');
            })[0];
            if (!source) { bridge.reset.fn(bridge.reset.mi); return; }   // 材料刚被挪走，下一轮重算
            // 材料箱的“位置”是物品编号，不是第几格。
            // 魔方一格只放 1 个，第三个参数是想放进第几格、不是数量，所以要几个就放几次，格子由游戏自己找
            var r = 0;
            for (var n = 0; n < pick.quantity && r === 0; n++)
                r = c.addOne.fn(pick.slotType, pick.slotType === 6 ? pick.key : source.index | 0, 0, 0, c.addOne.mi);
            if (r !== 0) {
                bridge.reset.fn(bridge.reset.mi);
                if (pick.slotType === 6 && !item.stone) {
                    g_liteCraft.noStashUntil = Date.now() + 30 * 60000;
                    liteCraftLog('材料箱里的' + (LITE_ORB.keys[pick.key] || pick.key) + '放不进魔方（' + (E_ADD_CUBE_RESULT_NAMES[r] || ('结果 ' + r)) +
                        '），30 分钟内只用背包和仓库里的。');
                    return;
                }
                liteCraftFail(item.backoff || item.tier, '制作材料放不进魔方：' + (E_ADD_CUBE_RESULT_NAMES[r] || ('结果 ' + r)), 30 * 60000);
                return;
            }
            picks.push({ uid: pick.uid, before: (row.sources || []).reduce(function (n, s) {
                return n + Math.max(1, parseInt(s.quantity, 10) || 1); }, 0) });
        }
        // 放不下时游戏也回“成功”，所以数一遍格子，没放齐就不提交
        var wanted = item.picks.reduce(function (n, p) { return n + p.quantity; }, 0);
        var placed = (readCubeSlotUids(bridge) || []).length;
        if (placed !== wanted) {
            bridge.reset.fn(bridge.reset.mi);
            liteCraftFail(item.backoff || item.tier, '制作' + liteCraftName(item) + '的材料没放齐（要 ' + wanted + ' 个，放进 ' + placed + ' 个）', 30 * 60000);
            return;
        }
        step = '提交';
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
        liteCraftFail(item.backoff || item.tier, '制作出错（' + step + '）：' + chineseError(e), 30 * 60000);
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
    g_liteCraft.noStashUntil = 0;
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
    return liteComponentShown(component);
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
        var index = source.index;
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
    return liteComponentShown(resolveSynthesisCubeUi());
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
# 公会祭坛：隔一段时间让游戏自己重读一次祭坛，记下 Boss 封印到期时间，到点后 1 分钟领奖。
# 都走游戏自己的入口：读取 = 红点检查用的 bgh.prg，领奖 = “领取奖励”按钮用的 bgh.prs（到没到点、领没领过它自己再查一遍）。
ALTAR_JS = r"""
// ==== TBH Butler: 公会祭坛 ====
// 只有 2026-12-30 这版（载入大小 121319424）核对过，别的版本不开
var LITE_ALTAR = {
    presenter: 'bgh', model: 'bgf',
    methods: {
        inGuild: { rva: 0xa76870, methodName: 'pri', argCount: 0, result: 'System.Boolean', params: [] },
        guildId: { rva: 0xa767b0, methodName: 'prh', argCount: 0, result: 'System.String', params: [] },
        load: { rva: 0xa76700, methodName: 'prg', argCount: 1, result: 'UniTaskVoid', params: ['System.String'] },
        claim: { rva: 0xa77c80, methodName: 'prs', argCount: 2, result: 'System.Void', params: ['System.Int32', 'System.String'] },
        toast: { rva: 0xa79700, methodName: 'psl', argCount: 1, result: 'System.Void', params: ['System.String'] }
    },
    // 领奖回包里真正发给你的那几件，返回 List<bgq>：物品编号 +0x10、数量 +0x20
    reward: { granted: { rva: 0xa90610, className: 'bgr', methodName: 'pus', argCount: 3, result: 'System.Collections.Generic.List<bgq>', params: ['IReadOnlyList<bgp>', 'List<System.Int32>', 'Func<System.Int32,System.Boolean>'] } },
    // 这一档祭坛每种身份各发几件：打 Boss +0x34、献祭 +0x38、击杀 +0x58、助战 +0x5c
    amounts: { info: { rva: 0xa6e870, className: 'bfg', methodName: 'pho', argCount: 1, result: 'TaskbarHero.Altar.GuildAltarInfoData', params: ['System.Int32'] } },
    sheetTimeoutMs: 45000,
    claimDelayMs: 60000, firstCheckMs: 30000, loadTimeoutMs: 60000, claimTimeoutMs: 90000,
    // 领不到时隔多久再试；用完就按检查间隔试
    retryMs: [5 * 60000, 15 * 60000, 60 * 60000]
};
var g_liteAltar = { enabled: false, intervalMs: 90 * 60000, nextCheckAt: 0, queued: false, wait: null, stones: [], failures: {},
    offsetMs: 0, count: 0, last: '', said: '', toast: '', bridge: null, toastHook: null, rewardHook: null, reward: null,
    manual: null, amounts: null, want: [], busy: 'wait', members: '', roster: false, rosterAt: 0,
    fight: false, fights: {}, fought: 0, fightBridge: null };

function liteAltarLog(text) { g_liteAltar.last = text; channelLog('公会祭坛', text); }
function liteAltarClock(ms) {
    var d = new Date(ms), t = new Date(), two = function (n) { return (n < 10 ? '0' : '') + n; };
    return (d.getDate() === t.getDate() && d.getMonth() === t.getMonth() ? '' : (d.getMonth() + 1) + '月' + d.getDate() + '日 ') +
        two(d.getHours()) + ':' + two(d.getMinutes());
}
function liteAltarClaiming() { return !!(g_liteAltar.wait && g_liteAltar.wait.kind === 'claim'); }

function liteAltarResolve(rows) {
    var b = {};
    Object.keys(rows).forEach(function (k) {
        var row = rows[k], owner = row.className || LITE_ALTAR.presenter;
        b[k] = resolveCubeBridgeMethod({ rva: row.rva, className: owner, methodName: row.methodName, argCount: row.argCount });
        verifyManagedMethodShape(owner + '.' + row.methodName, b[k], row.result, row.params);
    });
    return b;
}
function liteAltarBridge() {
    if (g_liteAltar.bridge) return g_liteAltar.bridge;
    var b = liteAltarResolve(LITE_ALTAR.methods);
    b.inGuild.fn = new NativeFunction(b.inGuild.ptr, 'bool', ['pointer']);
    b.guildId.fn = new NativeFunction(b.guildId.ptr, 'pointer', ['pointer']);
    b.load.fn = new NativeFunction(b.load.ptr, 'uint8', ['pointer', 'pointer', 'pointer']);
    b.claim.fn = new NativeFunction(b.claim.ptr, 'void', ['pointer', 'int', 'pointer', 'pointer']);
    var info = classInfo('TaskbarHero.Structure.MVP', 'PresenterContainer');
    if (!info.fieldInfos.cfmu || info.fields.cfmv !== 0x20 || info.fields.cfmw !== 0x28) throw new Error('祭坛入口的字段和这版游戏对不上');
    b.container = info.fieldInfos.cfmu;
    g_liteAltar.bridge = b;
    return b;
}

function liteAltarDictValues(d, limit) {
    var out = [];
    if (isBadPtr(d)) return out;
    var e = d.add(0x18).readPointer(), n = d.add(0x20).readS32();
    if (isBadPtr(e) || n < 0 || n > limit) return out;
    for (var i = 0; i < n; i++) {
        var x = e.add(0x20 + i * 0x18);
        if (x.readS32() >= 0) out.push(x.add(0x10).readPointer());
    }
    return out;
}

// 祭坛的界面和数据对象；还在登录、换场景时没有，返回 null
function liteAltarObjects() {
    var st = Memory.alloc(Process.pointerSize); st.writePointer(ptr(0));
    il2cpp.fieldStaticGetValue(liteAltarBridge().container, st);
    var c = st.readPointer();
    if (isBadPtr(c)) return null;
    var p = liteAltarDictValues(c.add(0x28).readPointer(), 64).filter(function (o) { return managedType(o) === LITE_ALTAR.presenter; })[0];
    if (!p) return null;
    var holder = p.add(0x18).readPointer();
    if (managedType(holder) !== LITE_ALTAR.model) return null;
    var m = holder.add(0x18).readPointer();
    return isBadPtr(m) ? null : { presenter: p, model: m };
}

// DateTime 的高两位是时区标记；祭坛的时间都是 UTC
function liteAltarDate(p) {
    var ticks = p.readU64().and(uint64('0x3fffffffffffffff'));
    return Math.round(Number(ticks) / 10000 - 62135596800000);
}
function liteAltarStone(s, slot) {
    return { ptr: s.add(0x10).readPointer(), id: il2cppString(s.add(0x10).readPointer()), slot: slot || s.add(0x18).readS32(),
        owner: il2cppString(s.add(0x28).readPointer()), readyAt: liteAltarDate(s.add(0x38)), expires: s.add(0x38).readU64(),
        damage: Number(s.add(0x50).readS64()),
        joined: Number(s.add(0x40).readS64()) > 0, claimed: Number(s.add(0x48).readS64()) !== 0 };
}
function liteAltarStones(m) {
    var out = [], seen = {};
    function add(s, slot) {
        if (isBadPtr(s)) return;
        var x = liteAltarStone(s, slot);
        if (!x.id || seen[x.id]) return;
        seen[x.id] = 1; out.push(x);
    }
    liteAltarDictValues(m.add(0x18).readPointer(), 16).forEach(function (row) {
        if (!isBadPtr(row)) add(row.add(0x18).readPointer(), row.add(0x10).readS32());
    });
    liteAltarDictValues(m.add(0x50).readPointer(), 256).forEach(function (s) { add(s, 0); });
    return out;
}

function liteAltarName(s) { return '第 ' + s.slot + ' 格' + (s.owner ? '（' + s.owner + ' 献祭）' : ''); }
function liteAltarClaimAt(s) {
    var f = g_liteAltar.failures[s.id];
    return Math.max(s.readyAt - g_liteAltar.offsetMs + LITE_ALTAR.claimDelayMs, f ? f.nextAt : 0);
}
function liteAltarDue() {
    return g_liteAltar.stones.filter(function (s) { return s.joined && !s.claimed; })
        .sort(function (a, b) { return liteAltarClaimAt(a) - liteAltarClaimAt(b); })[0] || null;
}

// 读完说一次；内容没变就不重复刷日志，只更新界面上那行
function liteAltarReport() {
    var now = Date.now(), parts = [];
    g_liteAltar.stones.forEach(function (s) {
        var ready = s.readyAt - g_liteAltar.offsetMs;
        if (s.claimed) return;
        if (s.joined) parts.push(liteAltarName(s) + '：' + (ready > now ? liteAltarClock(ready) + ' 可领，' : '奖励可以领了，') +
            liteAltarClock(Math.max(now, liteAltarClaimAt(s))) + ' 自动领');
        else if (ready > now) parts.push(liteAltarName(s) + '：有 Boss，你还没打，' +
            (!liteAltarFightable(s) ? '打过才有奖励' : liteAltarFightRecord(s.id).hold ? '在等指定的助战' : '马上自动打') + '，' + liteAltarClock(ready) + ' 结束');
    });
    var text = parts.length ? parts.join('；') : '现在没有 Boss，也没有要领的奖励';
    if (text === g_liteAltar.said) g_liteAltar.last = text;
    else { g_liteAltar.said = text; liteAltarLog(text + '。'); }
}

function liteAltarRetryCheck(text, ms) {
    g_liteAltar.wait = null;
    g_liteAltar.nextCheckAt = Date.now() + ms;
    if (g_liteAltar.last !== text) liteAltarLog(text);
}
function liteAltarClaimFailed(w, reason) {
    var f = g_liteAltar.failures[w.id] || { times: 0, nextAt: 0 };
    var delay = f.times < LITE_ALTAR.retryMs.length ? LITE_ALTAR.retryMs[f.times] : Math.max(g_liteAltar.intervalMs, 60 * 60000);
    f.times++;
    f.nextAt = Date.now() + delay;
    g_liteAltar.failures[w.id] = f;
    g_liteAltar.wait = null;
    liteAltarLog(w.name + '的奖励没领到：' + reason + '；' + Math.round(delay / 60000) + ' 分钟后再试。');
}

// 脚本线程：只看时间、排任务
function liteAltarPass() {
    var a = g_liteAltar, now = Date.now();
    if (!a.enabled || !g_running || a.queued) return;
    var step = null;
    if (a.manual && !a.wait) {
        a.wait = { kind: 'sheet', at: now, ref: a.manual.ref, id: '', made: a.manual.made, before: a.manual.before };
        a.manual = null;
    }
    if (a.wait) step = 'poll';
    else if (now >= a.nextCheckAt) step = 'load';
    else {
        var due = liteAltarDue(), boss = liteAltarFightNext();
        if (due && now >= liteAltarClaimAt(due)) step = 'claim';
        else if (boss && now >= liteAltarFightAt(boss)) step = 'fight';
        else if (a.fight && !a.roster && !boss && a.stones.length && now >= a.rosterAt) step = 'roster';
        else return;
        if (automationCycleBusy() || liteSynthesisBusy() || sharedGameActionWaiting()) return;
    }
    if (!ensureUpdateHook()) return;
    a.queued = true;
    g_queue.push({ action: 'liteAltar', step: step, at: now });
}
// 下一轮最迟什么时候来：等回包 2 秒看一次，快到领奖时间就准点来
function liteAltarDelay(next) {
    var a = g_liteAltar;
    if (!a.enabled || !g_running) return next;
    if (a.wait || a.queued) return Math.min(next, 2000);
    var due = liteAltarDue(), boss = liteAltarFightNext();
    [due && liteAltarClaimAt(due), boss && liteAltarFightAt(boss)].forEach(function (at) {
        var left = at ? at - Date.now() : 0;
        if (left > 0) next = Math.min(next, Math.max(500, left));
    });
    return next;
}

function liteAltarLoad(o) {
    var b = liteAltarBridge();
    liteAltarWatchReward();
    if (!b.inGuild.fn(b.inGuild.mi)) {
        // 刚登录时公会信息还没到，也会读成没加入，先多看几次
        if (g_liteAltar.noGuild++ < 3) return liteAltarRetryCheck('还没读到公会，2 分钟后再看祭坛', 2 * 60000);
        return liteAltarRetryCheck('没有加入公会，不检查祭坛', g_liteAltar.intervalMs);
    }
    g_liteAltar.noGuild = 0;
    var before = liteAltarDate(o.model.add(0x40));
    if (o.model.add(0x10).readU8() === 0) {
        var guild = b.guildId.fn(b.guildId.mi);
        if (!il2cppString(guild)) return liteAltarRetryCheck('公会信息还没加载好，5 分钟后再看祭坛', 5 * 60000);
        b.load.fn(o.presenter, guild, b.load.mi);
    }
    g_liteAltar.wait = { kind: 'load', at: Date.now(), before: before };
}
// 游戏给的提示（背包满了、助战被占用之类），写进日志用
function liteAltarWatchToast() {
    if (g_liteAltar.toastHook) return;
    g_liteAltar.toastHook = Interceptor.attach(liteAltarBridge().toast.ptr, { onEnter: function (args) {
        if (liteAltarClaiming() || liteAltarFightWait()) g_liteAltar.toast = il2cppString(args[0]);
    } });
}
// 领到了什么：回包处理完就读，等存进材料箱、和旧的叠在一起就分不出来了。你自己点领取的也记
function liteAltarWatchReward() {
    if (g_liteAltar.rewardHook) return;
    try {
        var m = liteAltarResolve(LITE_ALTAR.reward).granted;
        g_liteAltar.rewardHook = Interceptor.attach(m.ptr, { onLeave: function (list) {
            try {
                var made = readListObjects(list, 64).map(function (x) { return { itemKey: x.add(0x10).readS32(), count: x.add(0x20).readS32() }; });
                if (liteAltarClaiming()) g_liteAltar.reward = made;
                else if (made.length) {
                    // 记下现在这张奖励名单：领完游戏会换一张新的，换了才是这次的
                    g_liteAltar.manual = { ref: 'me-' + Date.now(), made: made, before: liteAltarSheetAt(liteAltarObjects()) };
                    liteAltarSayReward('你自己领了祭坛奖励', made, g_liteAltar.manual.ref, null);
                }
            } catch (e) {}
        } });
    } catch (e) {
        g_liteAltar.rewardHook = {}; // 只是记不下领到什么，领奖照常
        liteAltarLog('读不到领奖内容，日志里只写领没领到：' + chineseError(e));
    }
}
// 物品名字在外面的助手里，发过去由它写日志、记进“公会祭坛”页
function liteAltarSend(type, body) {
    body.type = type;
    body.account = '';
    try { if (/^steam:/.test(tradeShipAccountKey())) body.account = tradeShipAccountKey(); } catch (e) {}
    send(body);
}
function liteAltarSayReward(text, made, ref, stone) {
    g_liteAltar.last = text;
    liteAltarSend('lite_altar_reward', { text: text, made: made, ref: ref, stone: stone });
}

// 领奖后游戏会自己读一张奖励名单（祭坛数据 +0x68 的 bgm）：每个人的身份和拿到的东西。
// 身份 0 献祭的人、1 英雄帮别人打过（助战）、2 只打了 Boss。献祭的人同时帮过别人也算助战，看 +0x34
function liteAltarSheetAt(o) { return o ? String(o.model.add(0x68).readPointer()) : ''; }
function liteAltarSheet(m) {
    var h = m.add(0x68).readPointer();
    if (isBadPtr(h) || h.add(0x1c).readS32() !== 2) return null;
    return { id: il2cppString(h.add(0x10).readPointer()), slot: h.add(0x18).readS32(), downed: h.add(0x21).readU8() !== 0,
        rows: readListObjects(h.add(0x30).readPointer(), 500).map(function (x) {
            return { id: il2cppString(x.add(0x10).readPointer()), name: il2cppString(x.add(0x18).readPointer()), owner: x.add(0x20).readS32() === 0,
                me: x.add(0x24).readU8() !== 0, total: x.add(0x30).readS32(), helped: x.add(0x34).readS32() > 0,
                made: readListObjects(x.add(0x28).readPointer(), 64).map(function (i) { return { itemKey: i.add(0x10).readS32(), count: i.add(0x14).readS32() }; }) };
        }) };
}
function liteAltarAmounts(slot) {
    var a = g_liteAltar;
    if (!a.amounts) {
        a.amounts = liteAltarResolve(LITE_ALTAR.amounts).info;
        a.amounts.fn = new NativeFunction(a.amounts.ptr, 'pointer', ['int', 'pointer']);
    }
    var p = a.amounts.fn(slot, a.amounts.mi);
    if (isBadPtr(p)) throw new Error('没有这一档的奖励件数');
    return { fight: p.add(0x34).readS32(), owner: p.add(0x38).readS32(), downed: p.add(0x58).readS32(), help: p.add(0x5c).readS32() };
}
function liteAltarMadeKey(made) {
    var n = {};
    made.forEach(function (x) { n[x.itemKey] = (n[x.itemKey] || 0) + x.count; });
    return JSON.stringify(n);
}
// 奖励里打 Boss 的几件、助战的几件。游戏只记总共拿到哪些，没记哪件属于哪种，所以只有件数
function liteAltarParts(sheet, me) {
    var n = liteAltarAmounts(sheet.slot), parts = [['打 Boss', n.fight]], sum = 0;
    if (me.owner) parts.push(['献祭', n.owner]);
    if (sheet.downed) parts.push(['击杀', n.downed]);
    if (me.helped) parts.push(['助战', n.help]);
    parts = parts.filter(function (x) { return x[1] > 0; });
    parts.forEach(function (x) { sum += x[1]; });
    var got = me.made.reduce(function (s, x) { return s + x.count; }, 0);
    return sum === me.total && sum === got ? parts : [];   // 对不上就不说，免得写错
}
function liteAltarPollSheet(o) {
    var a = g_liteAltar, w = a.wait, sheet = null, stone = null;
    try {
        sheet = o && liteAltarSheet(o.model);
        stone = sheet && liteAltarStones(o.model).filter(function (x) { return x.id === sheet.id; })[0];
        var me = sheet && sheet.rows.filter(function (x) { return x.me; })[0];
        // 你自己领的不知道是哪个 Boss：名单换过、领过、东西也一样的才是
        if (me && me.made.length && (w.id ? sheet.id === w.id : stone && stone.claimed && liteAltarSheetAt(o) !== w.before &&
                liteAltarMadeKey(me.made) === liteAltarMadeKey(w.made))) {
            a.wait = null;
            liteAltarSend('lite_altar_detail', { ref: w.ref, name: w.name || (stone ? liteAltarName(stone) : '第 ' + sheet.slot + ' 格'),
                stone: { id: sheet.id, slot: sheet.slot, owner: stone ? stone.owner : '' }, made: me.made, parts: liteAltarParts(sheet, me), helped: me.helped });
            return liteAltarSayMembers(o);
        }
    } catch (e) {
        a.wait = null;
        return liteAltarLog('奖励明细读不出来：' + chineseError(e) + '；领奖不受影响。');
    }
    if (Date.now() - w.at > LITE_ALTAR.sheetTimeoutMs) a.wait = null;   // 游戏自己没读到名单，就没有明细
}

// 能选来助战的人：助战名单最全，没有就用奖励名单里的。只读游戏手上现成的，不另外去问服务器
function liteAltarMembers(m) {
    var h = m.add(0x48).readPointer(), id = isBadPtr(h) ? '' : il2cppString(h.add(0x10).readPointer());
    var rows = id ? liteAltarHelpers(m, id).rows : [], full = rows.length > 0;
    if (!full) rows = ((liteAltarSheet(m) || {}).rows || []).filter(function (x) { return !x.me; });
    return { full: full, rows: rows.map(function (x) { return { id: x.id, name: x.name }; }).filter(function (x) { return x.id && x.name; }) };
}
function liteAltarSayMembers(o) {
    try {
        var got = liteAltarMembers(o.model), key = JSON.stringify(got);
        if (!got.rows.length || key === g_liteAltar.members) return;
        g_liteAltar.members = key;
        liteAltarSend('lite_altar_members', got);
    } catch (e) {}   // 只是名单不更新
}
rpc.exports.litealtarmembers = function () {
    if (!tbhNewBuild()) return '';
    var o = liteAltarObjects();
    return o ? JSON.stringify(liteAltarMembers(o.model)) : '';
};
function liteAltarClaim(o) {
    var b = liteAltarBridge(), due = liteAltarDue();
    if (!due) return;
    // 指针可能已经被回收，按编号从最新数据里重新找
    var s = liteAltarStones(o.model).filter(function (x) { return x.id === due.id; })[0];
    if (!s || !s.joined || s.claimed) { g_liteAltar.stones = liteAltarStones(o.model); g_liteAltar.nextCheckAt = 0; return; }
    if (o.presenter.add(0xb1).readU8()) return; // 你自己正在点领取
    liteAltarWatchToast();
    liteAltarWatchReward();
    g_liteAltar.toast = '';
    g_liteAltar.reward = null;
    g_liteAltar.wait = { kind: 'claim', at: Date.now(), id: s.id, name: liteAltarName(s) };
    liteAltarLog('开始领取' + liteAltarName(s) + '的奖励。');
    b.claim.fn(o.presenter, s.slot, s.ptr, b.claim.mi);
}
function liteAltarPoll(o) {
    var a = g_liteAltar, w = a.wait, waited = Date.now() - w.at;
    if (w.kind === 'load') {
        var at = liteAltarDate(o.model.add(0x40));
        if (o.model.add(0x10).readU8() === 0 && at !== w.before) {
            a.wait = null;
            a.offsetMs = at - Date.now();
            // 差几秒是等回包的时间，不算时钟不准
            if (Math.abs(a.offsetMs) < 15000) a.offsetMs = 0;
            a.nextCheckAt = Date.now() + a.intervalMs;
            a.stones = liteAltarStones(o.model);
            liteAltarReport();
            liteAltarSayMembers(o);
        } else if (waited > LITE_ALTAR.loadTimeoutMs) liteAltarRetryCheck('祭坛没有读出来，10 分钟后再看', 10 * 60000);
        return;
    }
    var s = liteAltarStones(o.model).filter(function (x) { return x.id === w.id; })[0];
    if (s && s.claimed) {
        a.wait = null;
        a.count++;
        delete a.failures[w.id];
        a.stones = liteAltarStones(o.model);
        var done = '已领取' + w.name + '的奖励' + (a.toast ? '，游戏提示：' + a.toast : '');
        if (a.reward && a.reward.length) liteAltarSayReward(done, a.reward, s.id, { id: s.id, slot: s.slot, owner: s.owner });
        else liteAltarLog(done + '，没读到领到了什么。');
        a.reward = null;
        a.wait = { kind: 'sheet', at: Date.now(), ref: s.id, id: s.id, name: w.name };
        return;
    }
    if (!s && waited >= 3000) {
        liteAltarClaimFailed(w, '祭坛里找不到这个 Boss 了，马上重新读一遍');
        a.nextCheckAt = 0;
        return;
    }
    if (waited < 3000 || (o.presenter.add(0xb1).readU8() && waited < LITE_ALTAR.claimTimeoutMs)) return;
    liteAltarClaimFailed(w, a.toast || '游戏没有给出原因');
}

// ---- 自动打祭坛 Boss，尽量带一位公会成员的助战 ----
// 走“挑战”按钮的同一个入口 psg(格, 助战成员, 站位, 上阵英雄)：占用助战、进场、失败退还助战都由游戏自己做
var LITE_ALTAR_FIGHT = {
    methods: {
        allowHelper: { rva: 0xa79450, methodName: 'psi', argCount: 1, result: 'System.Boolean', params: ['System.Int32'] },
        helpList: { rva: 0xa78200, methodName: 'prv', argCount: 1, result: 'System.Void', params: ['System.Int32'] },
        challenge: { rva: 0xa78e40, methodName: 'psg', argCount: 4, result: 'System.Void', params: ['System.Int32', 'System.String', 'System.Int32', 'System.Int32[]'] },
        precheck: { rva: 0x992210, className: 'zn', methodName: 'naq', argCount: 4, result: 'EGuildBossEntryResult',
            params: ['System.String', 'System.Int32', 'System.DateTime', 'System.Int32'] },
        myGuild: { rva: 0xbb1e80, className: 'bqj', methodName: 'onj', argCount: 2, result: 'UniTask', params: ['GetMyGuildRequest', 'System.Threading.CancellationToken'] },
        stageGroup: { rva: 0xa6e910, className: 'bfg', methodName: 'php', argCount: 1, result: 'System.Int32', params: ['System.Int32'] },
        party: { rva: 0x9376c0, className: 'xj', methodName: 'lrd', argCount: 0, result: 'System.Int32[]', params: [] }
    },
    stageType: 9, maxTries: 2, minLeftMs: 5 * 60000, soloLeftMs: 2 * 3600000, retryMs: 10 * 60000,
    guildTimeoutMs: 30000, listTimeoutMs: 30000, enterTimeoutMs: 3 * 60000, enteringTimeoutMs: 90000,
    // 别的活最多停 15 分钟（开箱 20 分钟没开成会触发重启游戏，要留出余量）
    pauseMs: 15 * 60000, fightTimeoutMs: 60 * 60000, recordTimeoutMs: 60000, backTimeoutMs: 30 * 60000
};

function liteAltarFightBridge() {
    if (g_liteAltar.fightBridge) return g_liteAltar.fightBridge;
    var b = liteAltarResolve(LITE_ALTAR_FIGHT.methods);
    b.allowHelper.fn = new NativeFunction(b.allowHelper.ptr, 'bool', ['int', 'pointer']);
    b.helpList.fn = new NativeFunction(b.helpList.ptr, 'void', ['pointer', 'int', 'pointer']);
    b.challenge.fn = new NativeFunction(b.challenge.ptr, 'void', ['pointer', 'int', 'pointer', 'int', 'pointer', 'pointer']);
    b.precheck.fn = new NativeFunction(b.precheck.ptr, 'int', ['pointer', 'int', 'uint64', 'pointer', 'pointer']);
    // 返回值是 24 字节的结构，第一个参数是放它的地方
    b.myGuild.fn = new NativeFunction(b.myGuild.ptr, 'pointer', ['pointer', 'pointer', 'uint8', 'pointer', 'pointer']);
    b.newObject = api('il2cpp_object_new', 'pointer', ['pointer']);
    b.setField = api('il2cpp_gc_wbarrier_set_field', 'void', ['pointer', 'pointer', 'pointer']);
    b.guildReader = findClassByEnumeratedName('', 'bqj');
    var gm = findClassByEnumeratedName('', 'bpd'), gs = findClassByEnumeratedName('', 'bpr');
    if (isBadPtr(b.guildReader) || isBadPtr(gm) || isBadPtr(gs) || runtimeClassFields(b.guildReader).fields.cawk !== 0x10 ||
        runtimeClassFields(gm).fields.cari !== 0x90 || runtimeClassFields(gs).fields.catc !== 0x18) throw new Error('公会信息的字段和这版游戏对不上');
    b.stageGroup.fn = new NativeFunction(b.stageGroup.ptr, 'int', ['int', 'pointer']);
    b.party.fn = new NativeFunction(b.party.ptr, 'pointer', ['pointer']);
    b.newArray = api('il2cpp_array_new_specific', 'pointer', ['pointer', 'uint64']);
    var zn = findClassByEnumeratedName('', 'zn');
    if (isBadPtr(zn) || runtimeClassFields(zn).fields.bxdl !== 0x70) throw new Error('祭坛 Boss 关卡标记和这版游戏对不上');
    b.inBossFlag = il2cpp.classGetStaticFieldData(zn).add(0x70);
    g_liteAltar.fightBridge = b;
    return b;
}
function liteAltarStage() { try { return currentAutoBossStage(); } catch (e) { return null; } }
function liteAltarInBoss() {
    var s = liteAltarStage();
    return !!(s && s.stageType === LITE_ALTAR_FIGHT.stageType) || liteAltarFightBridge().inBossFlag.readU8() !== 0;
}
// 现在的上阵英雄；复制一份，不把游戏自己的数组交出去
function liteAltarParty() {
    var b = liteAltarFightBridge(), src = b.party.fn(b.party.mi);
    if (isBadPtr(src)) throw new Error('读不到上阵英雄');
    var n = src.add(0x18).readS32(), keys = [];
    if (n < 1 || n > 8) throw new Error('上阵英雄数量不对');
    var copy = b.newArray(il2cpp.objectGetClass(src), n);
    for (var i = 0; i < n; i++) {
        keys.push(src.add(0x20 + i * 4).readS32());
        copy.add(0x20 + i * 4).writeS32(keys[i]);
    }
    return { array: copy, keys: keys };
}
// 游戏每次启动后，没点开过公会界面就没有公会信息，这时读助战名单必定失败。
// 下面两个：看有没有；没有就用公会界面同一个入口（bqj.onj）读一遍
function liteAltarGuildModel() {
    var st = Memory.alloc(Process.pointerSize); st.writePointer(ptr(0));
    il2cpp.fieldStaticGetValue(liteAltarBridge().container, st);
    var c = st.readPointer();
    if (isBadPtr(c)) return null;
    return liteAltarDictValues(c.add(0x20).readPointer(), 256).filter(function (o) { return managedType(o) === 'bpd'; })[0] || null;
}
function liteAltarGuildReady() {
    var m = liteAltarGuildModel(), state = m && m.add(0x90).readPointer();
    return !!m && !isBadPtr(state) && !isBadPtr(state.add(0x18).readPointer());
}
function liteAltarGuildLoad() {
    var b = liteAltarFightBridge(), m = liteAltarGuildModel();
    if (!m) return false;
    var reader = b.newObject(b.guildReader), out = Memory.alloc(32);
    if (isBadPtr(reader)) return false;
    b.setField(reader, reader.add(0x10), m);
    b.myGuild.fn(out, reader, 0, ptr(0), b.myGuild.mi);
    return true;
}
// 助战名单：status 1 读取中，2 读好了，3 失败。name 之类只用来写日志
function liteAltarHelpers(m, stoneId) {
    var h = m.add(0x48).readPointer(), out = { status: 0, rows: [] };
    if (isBadPtr(h) || il2cppString(h.add(0x10).readPointer()) !== stoneId) return out;
    out.status = h.add(0x18).readS32();
    var list = h.add(0x20).readPointer();
    if (out.status !== 2 || isBadPtr(list)) return out;
    readListObjects(list, 500).forEach(function (x) {
        if (isBadPtr(x)) return;
        var profile = x.add(0x30).readPointer();
        out.rows.push({ idPtr: x.add(0x10).readPointer(), id: il2cppString(x.add(0x10).readPointer()), name: il2cppString(x.add(0x18).readPointer()), hero: x.add(0x24).readS32(),
            level: x.add(0x28).readS32(), state: x.add(0x2c).readS32(),
            ready: !isBadPtr(profile) && !isBadPtr(profile.add(0x30).readPointer()) });
    });
    return out;
}
function liteAltarUsable(r) { return !!r && r.state === 0 && r.ready && !!r.idPtr && r.hero > 0; }
// 指定的人在名单里的那一行；编号不会变，没有编号（自己填的名字）才按名字找
function liteAltarWanted(rows, p) {
    return rows.filter(function (r) { return p.id ? r.id === p.id : r.name === p.name; })[0] || null;
}
// 指定的都用不了时能不能带别人
function liteAltarOthersAllowed(left) {
    var a = g_liteAltar;
    return !a.want.length || a.busy === 'random' || (a.busy === 'wait' && left <= LITE_ALTAR_FIGHT.soloLeftMs);
}
// 顶替自己队里同职业的那位；没有同职业：有空位放空位，没有就换最后一位
function liteAltarPlace(row, party) {
    var at = party.indexOf(row.hero);
    if (at < 0) at = party.indexOf(-1);
    return { row: row, index: at >= 0 ? at : party.length - 1 };
}
// 指定了人就按顺序找第一个能用的。没指定、或允许带别人：等级最高的里面挑，
// 同等级优先和自己队里同职业的，这样换人后队伍搭配不变；还一样就随机，不总占同一个人的
function liteAltarPickHelper(rows, party, left) {
    var mine = g_liteAltar.want.map(function (p) { return liteAltarWanted(rows, p); }).filter(liteAltarUsable)[0];
    if (mine) return liteAltarPlace(mine, party);
    if (!liteAltarOthersAllowed(left)) return null;
    var usable = rows.filter(liteAltarUsable);
    if (!usable.length) return null;
    var top = Math.max.apply(null, usable.map(function (r) { return r.level; }));
    var best = usable.filter(function (r) { return r.level === top; });
    var same = best.filter(function (r) { return party.indexOf(r.hero) >= 0; });
    if (same.length) best = same;
    return liteAltarPlace(best[Math.floor(Math.random() * best.length)], party);
}

function liteAltarFightRecord(id) { return g_liteAltar.fights[id] || (g_liteAltar.fights[id] = { tries: 0, nextAt: 0, over: false }); }
function liteAltarFightable(s) {
    var r = g_liteAltar.fights[s.id];
    return g_liteAltar.fight && !s.joined && !s.claimed && !(r && r.over) &&
        s.readyAt - g_liteAltar.offsetMs - Date.now() > LITE_ALTAR_FIGHT.minLeftMs;
}
function liteAltarFightAt(s) { var r = g_liteAltar.fights[s.id]; return r ? r.nextAt : 0; }
function liteAltarFightNext() {
    return g_liteAltar.stones.filter(liteAltarFightable)
        .sort(function (a, b) { return liteAltarFightAt(a) - liteAltarFightAt(b) || a.readyAt - b.readyAt; })[0] || null;
}
function liteAltarFightWait() {
    var w = g_liteAltar.wait;
    return w && w.fight ? w : null;
}
// 从准备进场到打完记上伤害，别的活都停
function liteAltarFightHolding() {
    var w = liteAltarFightWait();
    return !!w && (w.kind === 'enter' || w.kind === 'entering' || w.kind === 'after' ||
        (w.kind === 'fight' && Date.now() - w.at < LITE_ALTAR_FIGHT.pauseMs));
}
function liteAltarOthersBusy() {
    return !!(liteAltarOrigCycleBusy() || liteSynthesisBusy() || sharedGameActionWaiting());
}
function liteAltarStep(w, kind) { w.kind = kind; w.at = Date.now(); }
function liteAltarFightLater(w, text, ms) {
    var r = liteAltarFightRecord(w.id);
    r.over = r.over || r.tries >= LITE_ALTAR_FIGHT.maxTries;
    r.nextAt = Date.now() + ms;
    g_liteAltar.wait = null;
    text = w.name + '：' + text + (r.over ? '；' + (r.tries ? '已经试了 ' + r.tries + ' 次，' : '') + '不再自动打，要打请自己点。' :
        '；' + Math.max(1, Math.round(ms / 60000)) + ' 分钟后再试。');
    // 写过“先找助战”的，结果每次都写，不能只有开头没有下文
    if (r.said === text && !w.began) g_liteAltar.last = text;
    else { r.said = text; liteAltarLog(text); }
}

function liteAltarFightStart(o) {
    var a = g_liteAltar, due = liteAltarFightNext();
    if (!due) return;
    var s = liteAltarStones(o.model).filter(function (x) { return x.id === due.id; })[0];
    if (!s || s.joined) { a.stones = liteAltarStones(o.model); return liteAltarReport(); }
    var w = { fight: true, id: s.id, slot: s.slot, name: liteAltarName(s), kind: '', at: 0 };
    if (g_instantKillEnabled || g_godModeEnabled || g_waveLockEnabled)
        return liteAltarFightLater(w, '开着修改战斗的功能，不拿去打公会 Boss', LITE_ALTAR_FIGHT.retryMs);
    var stage = liteAltarStage();
    if (!stage) return liteAltarFightLater(w, '还没进到关卡里', LITE_ALTAR_FIGHT.retryMs);
    if (stage.stageType !== 0 && stage.stageType !== 2)
        return liteAltarFightLater(w, '现在不在普通关卡或瘟疫之地，进不了 Boss', LITE_ALTAR_FIGHT.retryMs);
    var b = liteAltarFightBridge();
    a.wait = w;
    w.helper = !!b.allowHelper.fn(s.slot, b.allowHelper.mi);
    // 在等指定的助战时每次都要重新看名单，不重复写日志
    if (!w.helper || !liteAltarFightRecord(s.id).hold) {
        liteAltarLog(w.name + '：有 Boss 没打，' + (w.helper ? '先找助战。' : '这一档不能带助战，自己打。'));
        w.began = true;
    }
    if (!w.helper) return liteAltarStep(w, 'enter');
    if (liteAltarGuildReady()) return liteAltarFightList(o, w);
    liteAltarStep(w, 'guild');
    liteAltarGuildLoad();
}
function liteAltarFightList(o, w) {
    var b = liteAltarFightBridge();
    liteAltarStep(w, 'help');
    b.helpList.fn(o.presenter, w.slot, b.helpList.mi);
}
// 没有 Boss 要打时也读一次助战名单，界面上才有人可选（游戏重启后要有人去读才有）。
// 用的是打过的 Boss，只看名单不占用谁；读不出来等下次检查再试
function liteAltarRoster(o) {
    var a = g_liteAltar, b = liteAltarFightBridge();
    a.rosterAt = Date.now() + a.intervalMs;
    var s = a.stones.filter(function (x) { return b.allowHelper.fn(x.slot, b.allowHelper.mi); })[0];
    if (!s) return;
    a.wait = { kind: 'roster', at: Date.now(), id: s.id, slot: s.slot, asked: false };
    if (!liteAltarGuildReady()) liteAltarGuildLoad();
}
function liteAltarPollRoster(o) {
    var a = g_liteAltar, w = a.wait, waited = Date.now() - w.at;
    try {
        if (!w.asked) {
            if (o && liteAltarGuildReady()) {
                var b = liteAltarFightBridge();
                w.asked = true;
                w.at = Date.now();
                b.helpList.fn(o.presenter, w.slot, b.helpList.mi);
            } else if (waited > LITE_ALTAR_FIGHT.guildTimeoutMs) a.wait = null;
            return;
        }
        if (waited < 1000) return;
        if (o && liteAltarHelpers(o.model, w.id).status === 2) {
            a.wait = null;
            a.roster = true;
            return liteAltarSayMembers(o);
        }
    } catch (e) { a.wait = null; return; }   // 只是没人可选，可以自己填名字
    if (waited > LITE_ALTAR_FIGHT.listTimeoutMs) a.wait = null;
}
function liteAltarFightGuild(o, w, waited, left) {
    if (liteAltarGuildReady()) return liteAltarFightList(o, w);
    if (waited > LITE_ALTAR_FIGHT.guildTimeoutMs) liteAltarFightNoHelper(w, '公会信息没读出来', left, LITE_ALTAR_FIGHT.retryMs);
}

function liteAltarFightHelp(o, w, waited, left) {
    if (waited < 1000) return;
    var list = liteAltarHelpers(o.model, w.id), failed = list.status === 3 || waited > LITE_ALTAR_FIGHT.listTimeoutMs;
    if (list.status !== 2 && !failed) return;
    if (list.status === 2) { g_liteAltar.roster = true; liteAltarSayMembers(o); }
    if (list.status === 2 && liteAltarPickHelper(list.rows, [], left)) return liteAltarStep(w, 'enter');
    if (list.status === 2 && !liteAltarOthersAllowed(left)) return liteAltarFightHold(w, list.rows, left);
    if (list.status === 2) liteAltarFightNoHelper(w, '公会里暂时没有能用的助战', left, g_liteAltar.intervalMs);
    else liteAltarFightNoHelper(w, '助战名单没读出来', left, LITE_ALTAR_FIGHT.retryMs);
}
// 指定的助战都用不了，先不打。状态 1 是正被人占着（10 分钟左右会放出来），2 是已经帮别人打过这个 Boss（不会再空出来）
function liteAltarFightHold(w, rows, left) {
    var a = g_liteAltar, r = liteAltarFightRecord(w.id), F = LITE_ALTAR_FIGHT, never = a.busy === 'skip', spare = left - F.soloLeftMs;
    var states = a.want.map(function (p) { var x = liteAltarWanted(rows, p); return !x ? -1 : x.state === 0 ? 0 : x.state; });
    var why = a.want.map(function (p, i) {
        return p.name + (states[i] === 2 ? ' 已经帮别人打过这个 Boss' : states[i] === 1 ? ' 正被别人占着' : states[i] < 0 ? ' 不在助战名单里' : ' 的英雄数据没读到');
    }).join('，');
    var used = states.every(function (x) { return x === 2; }), ms = states.indexOf(1) >= 0 ? F.retryMs : a.intervalMs;
    r.hold = true;
    r.over = never && used;
    if (!never) ms = used ? spare : Math.min(spare, ms);
    r.nextAt = Date.now() + Math.max(60000, ms);
    a.wait = null;
    var text = w.name + '：指定的助战用不了（' + why + '），' + (r.over ? '按设置不打这个 Boss。' : never ? '先不打，等能用了再打。' :
        '先不打，等到 ' + liteAltarClock(Date.now() + spare) + ' 还不行就带别人打。');
    // 等的截止时间会差几秒，只比原因
    if (r.why === why + r.over) a.last = text;
    else { r.why = why + r.over; liteAltarLog(text); }
}
// 没助战可带：时间还多就等下一轮，快结束了就自己打
function liteAltarFightNoHelper(w, why, left, retryMs) {
    if (g_liteAltar.want.length && g_liteAltar.busy === 'skip') return liteAltarFightLater(w, why, retryMs);
    var spare = left - LITE_ALTAR_FIGHT.soloLeftMs;
    if (spare > 0) return liteAltarFightLater(w, why, Math.max(60000, Math.min(spare, retryMs)));
    w.helper = false;
    liteAltarLog(w.name + '：' + why + '，离结束不到 2 小时，自己打。');
    liteAltarStep(w, 'enter');
}

function liteAltarFightEnter(o, w, waited, s) {
    var b = liteAltarFightBridge(), out = Memory.alloc(8);
    out.writeS32(0);
    w.othersBusy = liteAltarOthersBusy() || bossReturnActionBusy();
    var code = w.othersBusy ? 2 : b.precheck.fn(s.ptr, b.stageGroup.fn(s.slot, b.stageGroup.mi), s.expires, out, b.precheck.mi);
    if (code === 2 || code === 5) { // 关卡正在切换、刚换过关，或别的活没收尾
        if (waited > LITE_ALTAR_FIGHT.enterTimeoutMs)
            liteAltarFightLater(w, w.othersBusy ? '别的活一直没做完，先不进场' : '游戏一直在切换关卡，进不去', LITE_ALTAR_FIGHT.retryMs);
        return;
    }
    if (code === 3) return liteAltarFightLater(w, '现在不在普通关卡或瘟疫之地，进不了 Boss', LITE_ALTAR_FIGHT.retryMs);
    if (code !== 0) {
        liteAltarFightRecord(w.id).over = true;
        return liteAltarFightLater(w, code === 4 ? '快结束了，来不及打' : '游戏里没有这个 Boss 的关卡', 0);
    }
    var party = liteAltarParty(), pick = null;
    w.origin = liteAltarStage();
    if (w.helper) {
        pick = liteAltarPickHelper(liteAltarHelpers(o.model, w.id).rows, party.keys, s.readyAt - g_liteAltar.offsetMs - Date.now());
        if (!pick) return liteAltarFightLater(w, '助战刚刚被别人用了', 60000);
        w.who = pick.row.name;
        w.with = '带 ' + pick.row.name + ' 的助战（' + pick.row.level + ' 级，站第 ' + (pick.index + 1) + ' 位）';
    } else w.with = '没带助战';
    liteAltarFightRecord(w.id).tries++;
    g_liteAltar.toast = '';
    liteAltarWatchToast();
    liteAltarStep(w, 'entering');
    liteAltarLog(w.name + '：进场打 Boss，' + w.with + '。');
    liteLoadoutWear();
    b.challenge.fn(o.presenter, s.slot, pick ? pick.row.idPtr : ptr(0), pick ? pick.index : -1, party.array, b.challenge.mi);
}

// 打完回原来的关卡；祭坛 Boss 和灵魂石 Boss 共用。done(要说的话) 表示不用再管了
function liteFightBack(w, waited, done, log) {
    var stage = liteAltarStage(), origin = w.origin, now = Date.now();
    if (!stage) { if (waited > LITE_ALTAR_FIGHT.backTimeoutMs) done('打完后一直读不到当前关卡'); return; }
    if (!origin) return done('');
    if (stage.stageKey === origin.stageKey) {
        if (!w.stableAt) w.stableAt = now;
        if (now - w.stableAt >= 5000) done('已回到 ' + liteStageName(stage));
        return;
    }
    w.stableAt = 0;
    if (!w.landed) w.landed = stage.stageKey;
    // 自动地图开着时由它决定去哪；你自己换了关卡就不再动
    if (g_autoPlagueMapEnabled) return done('');
    if (stage.stageKey !== w.landed) return done('打完后关卡已经换过，留在 ' + liteStageName(stage));
    if (origin.stageType !== 2 || stage.stageType !== 0) {
        if (waited > 15000) done('打完后游戏停在 ' + liteStageName(stage) + '，原来在 ' + liteStageName(origin));
        return;
    }
    // 从瘟疫进场的，游戏只会退回普通关卡，要自己回瘟疫。
    // 直接调切场景的 neg 进不了瘟疫（2026-12-26 实测三次都没动），走自动地图那条：开传送门、选层、点进入
    if (g_autoPlagueUiRoute || g_autoPlagueSwitchQueued || g_autoPlaguePortalCloseQueued) return;
    if (waited > LITE_ALTAR_FIGHT.backTimeoutMs || (w.backTries || 0) >= 3 && now >= w.backNextAt)
        return done('没能回到 ' + liteStageName(origin) + '，现在在 ' + liteStageName(stage) + '，请自己切一下');
    if (now < (w.backNextAt || 0) || now < liteMapSafeAt() || liteAltarOthersBusy() || bossReturnActionBusy()) return;
    var bridge = resolveAutoBossStageBridge(), cache = bridge.cacheByKey.fn(origin.stageKey, bridge.cacheByKey.mi);
    var code = bridge.validatePlague.fn(cache, bridge.validatePlague.mi) | 0;
    if (code !== 0) {
        if (!w.backSaid) { w.backSaid = true; log('打完了，等瘟疫之地能进了再回 ' + liteStageName(origin)); }
        w.backNextAt = now + 10000;
        return;
    }
    w.backTries = (w.backTries || 0) + 1;
    w.backNextAt = now + 30000;
    g_autoPlagueSwitchQueued = true;
    g_queue.push({ action: 'autoPlagueStageSwitch', difficulty: origin.difficulty, targetStageNo: origin.stageNo,
        targetStageKey: origin.stageKey, expectedStageKey: stage.stageKey, retryCount: 0, manual: true, at: now });
}

function liteAltarFightPoll(o, w) {
    var a = g_liteAltar, F = LITE_ALTAR_FIGHT, waited = Date.now() - w.at;
    if (w.kind === 'back') return liteFightBack(w, waited, function (text) {
        a.wait = null;
        if (text) liteAltarLog(text + '。');
    }, function (text) { liteAltarLog(text + '。'); });
    if (w.kind === 'fight') {
        if (!liteAltarInBoss()) return liteAltarStep(w, 'after');
        if (waited > F.pauseMs && !w.longSaid) { w.longSaid = true; liteAltarLog(w.name + '：打了 15 分钟还没结束，别的活先恢复。'); }
        if (waited > F.fightTimeoutMs) liteAltarFightLater(w, '打了 1 小时还没结束，不再盯着', F.retryMs);
        return;
    }
    var s = o && liteAltarStones(o.model).filter(function (x) { return x.id === w.id; })[0];
    if (w.kind === 'after') {
        if (s && s.joined) {
            a.fought++;
            liteAltarFightRecord(w.id).over = true;
            a.stones = liteAltarStones(o.model);
            var ready = s.readyAt - a.offsetMs;
            liteAltarSend('lite_altar_fight', { ref: s.id, stone: { id: s.id, slot: s.slot, owner: s.owner }, helper: w.who || '', readyAt: ready });
            liteAltarLog('打完了' + w.name + '的 Boss，' + w.with + (s.damage > 0 ? '，伤害 ' + s.damage : '') +
                (a.toast ? '，游戏提示：' + a.toast : '') + '；奖励 ' + liteAltarClock(ready) + ' 可领，' + liteAltarClock(liteAltarClaimAt(s)) + ' 自动领。');
            return liteAltarStep(w, 'back');
        }
        if (waited <= F.recordTimeoutMs) return;
        // 伤害可能已经报上去了，只是本地没更新：重新读一遍再决定要不要再打
        liteAltarLog(w.name + '：打完了，但祭坛里还没记上，重新读一遍再说' + (a.toast ? '（游戏提示：' + a.toast + '）' : '') + '。');
        var r = liteAltarFightRecord(w.id);
        r.nextAt = Date.now() + F.retryMs;
        r.over = r.tries >= F.maxTries;
        a.nextCheckAt = 0;
        return liteAltarStep(w, 'back');
    }
    if (!o) {
        if (waited > F.enterTimeoutMs) liteAltarFightLater(w, '祭坛数据读不到了', F.retryMs);
        return;
    }
    if (w.kind === 'entering') {
        if (liteAltarInBoss()) { a.toast = ''; return liteAltarStep(w, 'fight'); }
        var idle = o.presenter.add(0xb0).readU8() === 0;
        if (waited > F.enteringTimeoutMs || (idle && waited > (a.toast ? 5000 : 30000)))
            liteAltarFightLater(w, '没进去：' + (a.toast || '游戏没有给出原因'), F.retryMs);
        return;
    }
    if (!s || s.joined) { a.wait = null; a.stones = liteAltarStones(o.model); return liteAltarReport(); }
    if (w.kind === 'guild') return liteAltarFightGuild(o, w, waited, s.readyAt - a.offsetMs - Date.now());
    if (w.kind === 'help') return liteAltarFightHelp(o, w, waited, s.readyAt - a.offsetMs - Date.now());
    liteAltarFightEnter(o, w, waited, s);
}

// 游戏主线程执行；错误自己处理，不落进原版通用错误分支
function liteProcessAltar(item) {
    var a = g_liteAltar;
    a.queued = false;
    try {
        if (!g_running || !a.enabled) return;
        var o = liteAltarObjects();
        if (item.step === 'poll' && a.wait && a.wait.kind === 'sheet') return liteAltarPollSheet(o);
        if (item.step === 'poll' && a.wait && a.wait.kind === 'roster') return liteAltarPollRoster(o);
        // 进场、换关时界面对象可能暂时没有，打 Boss 的流程自己处理
        if (item.step === 'poll' && liteAltarFightWait()) return liteAltarFightPoll(o, a.wait);
        if (!o) {
            if (a.wait && Date.now() - a.wait.at < LITE_ALTAR.loadTimeoutMs) return;
            return liteAltarRetryCheck('祭坛还没加载好（可能在登录或换场景），5 分钟后再看', 5 * 60000);
        }
        if (item.step === 'poll') { if (a.wait) liteAltarPoll(o); }
        else if (item.step === 'load') liteAltarLoad(o);
        else if (item.step === 'fight') liteAltarFightStart(o);
        else if (item.step === 'roster') liteAltarRoster(o);
        else liteAltarClaim(o);
    } catch (e) {
        if (liteAltarClaiming()) liteAltarClaimFailed(a.wait, chineseError(e));
        else if (liteAltarFightWait()) liteAltarFightLater(a.wait, '自动打 Boss 出错：' + chineseError(e), 60 * 60000);
        else if (item.step === 'roster') a.wait = null;
        else if (item.step === 'fight') { a.fight = false; liteAltarLog('自动打 Boss 用不了，先关掉：' + chineseError(e) + '；领奖照常。'); }
        else liteAltarRetryCheck('检查祭坛出错：' + chineseError(e) + '；1 小时后再看', 60 * 60000);
    }
}

// 领奖会往背包里加东西，打 Boss 时在换关：这两段时间别的活先停
var liteAltarOrigCycleBusy = automationCycleBusy;
automationCycleBusy = function () { return liteAltarClaiming() || liteAltarFightHolding() || liteAltarOrigCycleBusy.apply(this, arguments); };
var liteAltarOrigBoxOpen = enqueueBoxOpen;
enqueueBoxOpen = function () { return liteAltarFightHolding() ? '正在打公会 Boss，打完再开' : liteAltarOrigBoxOpen.apply(this, arguments); };

var liteAltarOrigCyclePass = runAutomationCyclePass;
runAutomationCyclePass = function () {
    // 准备进场时手头的活没收尾，还得让它跑完；其余时候整轮跳过
    var skip = liteAltarFightHolding() && !(g_liteAltar.wait.kind === 'enter' && g_liteAltar.wait.othersBusy);
    var next = skip ? 2000 : liteAltarOrigCyclePass.apply(this, arguments);
    try { liteAltarPass(); }
    catch (e) { g_liteAltar.queued = false; liteAltarRetryCheck('检查祭坛出错：' + chineseError(e) + '；1 小时后再看', 60 * 60000); }
    return liteAltarDelay(next);
};

var liteAltarStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {}, a = g_liteAltar;
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    a.enabled = cfg.liteAltar === true && tbhNewBuild();
    a.intervalMs = Math.max(30, Math.min(720, parseInt(cfg.liteAltarIntervalMinutes, 10) || 90)) * 60000;
    a.queued = false;
    a.wait = null;
    a.noGuild = 0;
    a.stones = [];
    a.failures = {};
    a.fight = a.enabled && cfg.liteAltarFight === true;
    a.fights = {};
    a.want = Array.isArray(cfg.liteAltarHelpers) ? cfg.liteAltarHelpers : [];
    a.busy = cfg.liteAltarHelperBusy || 'wait';
    a.manual = null;
    a.members = '';
    a.roster = false;
    a.rosterAt = 0;
    a.last = '';
    a.said = '';
    a.nextCheckAt = Date.now() + LITE_ALTAR.firstCheckMs;
    return liteAltarStartLoop.apply(this, arguments);
};
"""

BOSS_JS = r"""
// ==== TBH Butler: 自动打灵魂石 Boss ====
// 默认关。灵魂石比“每种留 N 个”多就去打 3-10，打完回原来的关卡。
// 游戏的进场方法 ndu 自己不检查条件，调了就扣灵魂石，所以进场前把点关卡时的检查照做一遍；
// 没进去也算用掉了，隔很久才再试，最多两次。
var LITE_BOSS = {
    methods: {
        unlocked: { rva: 0x99d570, className: 'zn', methodName: 'neq', argCount: 1, result: 'System.Boolean', params: ['System.Int32'] },
        plagueUnlocked: { rva: 0x953990, className: 'PlaguelandsController', methodName: 'mga', argCount: 1, result: 'System.Boolean', params: ['StageCache'] },
        guarded: { rva: 0xf3bd70, className: 'StageBoxRequestAbuseGuard', methodName: 'jaa', argCount: 1, result: 'System.Boolean', params: ['System.Single'] },
        switching: { rva: 0x8b6710, className: 'StageManager', methodName: 'kof', argCount: 0, result: 'System.Boolean', params: [] }
    },
    checkMs: 60000, gapMs: 10000, fullCheckMs: 15000, laterMs: 5 * 60000, enterTimeoutMs: 3 * 60000, enteringTimeoutMs: 60000,
    failMs: 30 * 60000, noChestMs: 60 * 60000, pauseMs: 15 * 60000, fightTimeoutMs: 60 * 60000, chestMs: 5000
};
var g_liteBoss = { enabled: false, targets: [], keep: 0, queued: false, nextCheckAt: 0, wait: null, skip: {}, misses: {}, failures: 0,
    count: 0, last: '', asking: false, bridge: null };

function liteBossLog(text) { if (g_liteBoss.last !== text) channelLog('自动打Boss', text + '。'); g_liteBoss.last = text; }
function liteBossStageName(name) { return AUTO_BOSS_TARGETS[name].name + ' 3-10'; }

function liteBossBridge() {
    if (g_liteBoss.bridge) return g_liteBoss.bridge;
    var b = liteAltarResolve(LITE_BOSS.methods), zn = findClassByEnumeratedName('', 'zn'), plague = findClassByEnumeratedName('', 'Plaguelands');
    b.unlocked.fn = new NativeFunction(b.unlocked.ptr, 'bool', ['int', 'pointer']);
    b.plagueUnlocked.fn = new NativeFunction(b.plagueUnlocked.ptr, 'bool', ['pointer', 'pointer', 'pointer']);
    b.guarded.fn = new NativeFunction(b.guarded.ptr, 'bool', ['pointer', 'pointer', 'pointer']);
    b.switching.fn = new NativeFunction(b.switching.ptr, 'bool', ['pointer', 'pointer']);
    if (isBadPtr(zn) || runtimeClassFields(zn).fields.bxel !== 0x150 ||
        isBadPtr(plague) || runtimeClassFields(plague).fields[tbhName('birr')] !== 0x10) throw new Error('关卡切换标记和这版游戏对不上');
    b.changing = il2cpp.classGetStaticFieldData(zn).add(0x150);
    b.plague = il2cpp.classGetStaticFieldData(plague).add(0x10);
    g_liteBoss.bridge = b;
    return b;
}
function liteBossOnly(className) {
    var o = findObjectsOfType(classInfo('TaskbarHero', className).klass)[0];
    if (isBadPtr(o)) throw new Error('找不到游戏里的 ' + className);
    return o;
}
// 点关卡时游戏先看的三样：正在切关卡、换场景没完、宝箱请求太频繁被拦
function liteBossGameBusy() {
    var b = liteBossBridge();
    return b.changing.readU8() !== 0 || !!b.switching.fn(liteBossOnly('StageManager'), b.switching.mi) ||
        !!b.guarded.fn(liteBossOnly('StageBoxRequestAbuseGuard'), Memory.alloc(8), b.guarded.mi);
}
function liteBossUnlocked(t) {
    var b = liteBossBridge();
    if (t.stageType === 1) return !!b.unlocked.fn(t.stageKey, b.unlocked.mi);
    var controller = b.plague.readPointer();
    return !isBadPtr(controller) && !!b.plagueUnlocked.fn(controller, t.cache, b.plagueUnlocked.mi);
}

// 这一关吃哪种灵魂石以游戏自己的表为准：新版一格里写两种，不可交易的和可交易的
function liteBossTarget(name) {
    var want = AUTO_BOSS_TARGETS[name], bridge = resolveAutoBossStageBridge();
    var cache = bridge.cacheByKey.fn(want.stageKey, bridge.cacheByKey.mi), stage = readAutoBossStageInfo(cache);
    if (!autoBossStageMatches(stage, want)) throw new Error(want.name + ' 3-10 和这版游戏对不上');
    var keys = il2cppString(cache.add(0x10).readPointer().add(0x98).readPointer()).split(/\s+/).map(Number).filter(Boolean);
    if (keys.indexOf(want.itemKey) < 0 || stage.soulStoneAmount < 1) throw new Error(want.name + ' 3-10 用的灵魂石和这版游戏对不上');
    return { name: name, stageKey: want.stageKey, stageType: want.stageType, cache: cache, keys: keys, amount: stage.soulStoneAmount };
}
function liteBossRows() { return liteCraftScan(); }
function liteBossStones(rows, keys) {
    return rows.reduce(function (sum, row) {
        if (keys.indexOf(Number(row.itemKey)) < 0 || row.locked || row.serverPending || row.deletedInServer) return sum;
        return sum + (row.sources || []).reduce(function (n, s) {
            return ['背包', '仓库', '材料仓库'].indexOf(s.source) < 0 ? n : n + (Number(s.quantity) || 1);
        }, 0);
    }, 0);
}
// 下一个该打的：按设置的顺序，灵魂石有多、难度解锁了、没在停着
function liteBossPick() {
    var a = g_liteBoss, now = Date.now(), rows = null;
    for (var i = 0; i < a.targets.length; i++) {
        var name = a.targets[i];
        if (a.skip[name] > now) continue;
        var t = liteBossTarget(name);
        rows = rows || liteBossRows();
        t.stones = liteBossStones(rows, t.keys);
        if (t.stones - t.amount < a.keep) continue;
        if (!liteBossUnlocked(t)) {
            a.skip[name] = LITE_FOREVER;
            liteBossLog(liteBossStageName(name) + ' 还没解锁，跳过；解锁后点一次“开始”再看');
            continue;
        }
        return t;
    }
    return null;
}

// 章节首领宝箱：记下每个的编号和数量，多出来的就是新掉的
function liteBossChests() {
    var out = {};
    (scanBoxSnapshot().entries || []).forEach(function (e) {
        if (Number(e.type) === 2 && Number(e.quantity) > 0) out[e.contentType + ':' + e.uniqueId] = Number(e.quantity);
    });
    return out;
}
function liteBossCountChests(w) {
    var now = liteBossChests();
    Object.keys(now).forEach(function (id) {
        w.chests += Math.max(0, now[id] - (w.seen[id] || 0));
        w.seen[id] = Math.max(now[id], w.seen[id] || 0);
    });
}

function liteBossStep(w, kind) { w.kind = kind; w.at = Date.now(); }
// 从准备进场到打完，别的活都停；两次之间和等开箱时放开
function liteBossHolding() {
    var w = g_liteBoss.wait;
    return !!w && (w.kind === 'enter' ? !w.rest : w.kind === 'entering' || w.kind === 'after' ||
        (w.kind === 'fight' && Date.now() - w.at < LITE_BOSS.pauseMs));
}
function liteBossMapMoving() {
    return !!(g_autoPlagueUiRoute || g_autoPlagueSwitchQueued || g_autoPlagueAwaitingStage || g_autoPlaguePortalCloseQueued ||
        g_liteNormalRoute || g_liteNormalQueued || g_liteNormalAwait);
}
function liteBossOthersBusy() {
    g_liteBoss.asking = true;
    try { return !!(automationCycleBusy() || liteSynthesisBusy() || sharedGameActionWaiting() || bossReturnActionBusy()); }
    finally { g_liteBoss.asking = false; }
}
function liteBossLeave(w, text, ms) {
    g_liteBoss.nextCheckAt = Date.now() + ms;
    if (text) liteBossLog(text);
    if (w.fights) liteBossStep(w, 'back'); else g_liteBoss.wait = null;
}

function liteBossCheck() {
    var a = g_liteBoss, stage = liteAltarStage();
    a.nextCheckAt = Date.now() + LITE_BOSS.checkMs;
    if (!stage || (stage.stageType !== 0 && stage.stageType !== 2)) { a.last = '等你回到普通关卡或瘟疫之地'; return; }
    if (g_instantKillEnabled || g_godModeEnabled || g_waveLockEnabled) { a.last = '开着修改战斗的功能，不自动打'; return; }
    if (!liteBossPick()) { a.last = '现在没有多出来的灵魂石可用'; return; }
    a.wait = { kind: 'enter', at: Date.now(), origin: stage, fights: 0, rest: false, othersBusy: true, tryAt: 0 };
    liteBossEnter(a.wait, 0);
}
function liteBossEnter(w, waited) {
    var a = g_liteBoss, F = LITE_BOSS, now = Date.now();
    if (!a.enabled) return liteBossLeave(w, '', F.checkMs);
    if (now < w.tryAt) return;
    w.rest = false;
    w.othersBusy = liteBossOthersBusy();
    var busy = w.othersBusy ? '别的活一直没做完' : liteBossMapMoving() || mapSwitchMutationBusy() || now < liteMapSafeAt() || liteBossGameBusy() ?
        '游戏一直在切换关卡' : '';
    if (busy) {
        if (waited > F.enterTimeoutMs) liteBossLeave(w, busy + '，先不进场，5 分钟后再看', F.laterMs);
        return;
    }
    var stage = liteAltarStage();
    if (!stage || (stage.stageType !== 0 && stage.stageType !== 2)) return liteBossLeave(w, '现在不在普通关卡或瘟疫之地，先不打', F.laterMs);
    if (!w.fights || stage.stageKey !== w.landed) { w.origin = stage; w.landed = 0; }   // 两次之间你换了关卡，就回你换的那关
    var t = liteBossPick();
    if (!t) return liteBossLeave(w, w.fights ? '多出来的灵魂石用完了，这次打了 ' + w.fights + ' 次' : '', F.checkMs);
    var bridge = resolveAutoBossStageBridge(), code = bridge.validateEnter.fn(t.cache, bridge.validateEnter.mi) | 0;
    if (code === 3) {
        if (!g_autoOpenBoxes || waited > F.enterTimeoutMs) return liteBossLeave(w, '宝箱格子满了，进不了 Boss，开掉一些箱子再打', F.laterMs);
        w.rest = true;   // 让自动开箱先腾地方
        w.tryAt = now + F.fullCheckMs;
        return;
    }
    if (code !== 0) {
        a.skip[t.name] = now + F.failMs;
        return liteBossLog(liteBossStageName(t.name) + ' 现在进不去（游戏返回 ' + code + '），30 分钟后再看');
    }
    var callback = nativeAutoBossEntryCallback(bridge);
    w.target = t;
    w.chests = 0;
    w.seen = liteBossChests();
    if (w.said !== t.name) { w.said = t.name; liteBossLog('去打 ' + liteBossStageName(t.name) + '，有 ' + t.stones + ' 个灵魂石'); }
    recordMapSwitchDispatch();
    liteBossStep(w, 'entering');
    liteLoadoutWear();
    bridge.enterStage.fn(t.cache, callback, bridge.enterStage.mi);
    liteBossEntering(w, 0);
}
function liteBossInside(w) { var s = liteAltarStage(); return !!s && s.stageKey === w.target.stageKey; }
function liteBossEntering(w, waited) {
    var a = g_liteBoss;
    if (liteBossInside(w)) { a.failures = 0; return liteBossStep(w, 'fight'); }
    if (waited <= LITE_BOSS.enteringTimeoutMs) return;
    if (++a.failures >= 2) a.enabled = false;
    liteBossLeave(w, liteBossStageName(w.target.name) + ' 没进去' + (a.enabled ? '，30 分钟后再试' : '，已经连着 2 次，先不自动打了；要再试请点“开始”'), LITE_BOSS.failMs);
}
function liteBossFight(w, waited) {
    liteBossCountChests(w);
    if (liteAltarStage() && !liteBossInside(w)) return liteBossStep(w, 'after');
    if (waited > LITE_BOSS.fightTimeoutMs) {
        g_liteBoss.wait = null;
        g_liteBoss.nextCheckAt = Date.now() + LITE_BOSS.failMs;
        liteBossLog(liteBossStageName(w.target.name) + ' 打了 1 小时还没结束，不再盯着');
    }
}
function liteBossAfter(w, waited) {
    var a = g_liteBoss, t = w.target, stage = liteAltarStage(), now = Date.now();
    liteBossCountChests(w);
    if (!stage || (!w.chests && waited < LITE_BOSS.chestMs)) return;
    a.count++;
    w.fights++;
    w.landed = stage.stageKey;
    a.misses[t.name] = w.chests ? 0 : (a.misses[t.name] || 0) + 1;
    var text = '打完 ' + liteBossStageName(t.name) + '，' + (w.chests ? '掉了 ' + w.chests + ' 个章节首领宝箱' : '没掉章节首领宝箱') +
        '，还剩 ' + (t.stones - t.amount) + ' 个灵魂石';
    if (a.misses[t.name] >= 2) {
        a.misses[t.name] = 0;
        a.skip[t.name] = now + LITE_BOSS.noChestMs;
        text += '；连着 2 次没掉，可能打不过，这一种停 1 小时';
    }
    liteBossLog(text);
    w.rest = true;
    w.tryAt = now + LITE_BOSS.gapMs;
    liteBossStep(w, 'enter');
}
function liteBossPoll(w) {
    var waited = Date.now() - w.at;
    if (w.kind === 'enter') return liteBossEnter(w, waited);
    if (w.kind === 'entering') return liteBossEntering(w, waited);
    if (w.kind === 'fight') return liteBossFight(w, waited);
    if (w.kind === 'after') return liteBossAfter(w, waited);
    liteFightBack(w, waited, function (text) {
        g_liteBoss.wait = null;
        if (text) liteBossLog(text);
    }, liteBossLog);
}

// 游戏主线程执行；错误自己处理，不落进原版通用错误分支
function liteProcessBoss() {
    var a = g_liteBoss;
    a.queued = false;
    if (!g_running || (!a.enabled && !a.wait)) return;
    try { if (a.wait) liteBossPoll(a.wait); else liteBossCheck(); }
    catch (e) {
        a.wait = null;
        a.nextCheckAt = Date.now() + LITE_BOSS.failMs;
        if (++a.failures >= 2) a.enabled = false;
        liteBossLog('出错：' + chineseError(e) + (a.enabled ? '；30 分钟后再试' : '；先不自动打了，要再试请点“开始”'));
    }
}

// 脚本线程：只看时间、排任务
function liteBossPass() {
    var a = g_liteBoss;
    if (!g_running || a.queued || (!a.enabled && !a.wait)) return;
    if (!a.wait && (!a.targets.length || Date.now() < a.nextCheckAt || g_liteAltar.wait || liteCubeHold() || liteBossOthersBusy())) return;
    if (!ensureUpdateHook()) return;
    a.queued = true;
    g_queue.push({ action: 'liteBoss', at: Date.now() });
}

var liteBossOrigCycleBusy = automationCycleBusy;
automationCycleBusy = function () { return (!g_liteBoss.asking && liteBossHolding()) || liteBossOrigCycleBusy.apply(this, arguments); };
var liteBossOrigBoxOpen = enqueueBoxOpen;
enqueueBoxOpen = function () { return liteBossHolding() ? '正在打 Boss，打完再开' : liteBossOrigBoxOpen.apply(this, arguments); };
// 两次之间不切地图；已经切到一半的让它切完
var liteBossOrigMapPass = runAutoPlagueMapPass;
runAutoPlagueMapPass = function () {
    var w = g_liteBoss.wait;
    return w && w.kind !== 'back' && !liteBossMapMoving() ? false : liteBossOrigMapPass.apply(this, arguments);
};
// 祭坛 Boss 等这边打完再打
var liteBossOrigAltarNext = liteAltarFightNext;
liteAltarFightNext = function () { return g_liteBoss.wait ? null : liteBossOrigAltarNext.apply(this, arguments); };

var liteBossOrigCyclePass = runAutomationCyclePass;
runAutomationCyclePass = function () {
    var a = g_liteBoss, skip = liteBossHolding() && !(a.wait.kind === 'enter' && a.wait.othersBusy);
    var next = skip ? 2000 : liteBossOrigCyclePass.apply(this, arguments);
    liteBossPass();
    if (!g_running || (!a.enabled && !a.wait)) return next;
    if (a.wait || a.queued) return Math.min(next, 2000);
    var left = a.nextCheckAt - Date.now();
    return left > 0 ? Math.min(next, Math.max(500, left)) : next;
};

var liteBossStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {}, a = g_liteBoss;
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    a.enabled = cfg.liteBoss === true && tbhNewBuild();
    a.targets = (cfg.liteBossTargets || []).filter(function (name) { return AUTO_BOSS_TARGETS.hasOwnProperty(name); });
    a.keep = Math.max(0, parseInt(cfg.liteBossKeep, 10) || 0);
    // 正打着时改设置，这一次照样盯到打完、送回原来的关卡，所以不清 wait
    a.queued = false;
    a.skip = {};
    a.misses = {};
    a.failures = 0;
    a.last = '';
    a.nextCheckAt = Date.now() + 20000;
    return liteBossStartLoop.apply(this, arguments);
};
"""


LOADOUT_JS = r"""
// ==== TBH Butler: 打 Boss 换装 ====
// 进 Boss 前换上记下的那套圣物匣、圣物、装备（含饰品）和技能，打完换回来。自动打、自己点进去的都换：
// 点关卡（zn.ndu）和祭坛“挑战”（bgh.psg）都挂了钩子，在游戏真正进场之前换；没赶上就进场后再换。
// 圣物和装备走存仓那个移动入口（tc.kcy），装备只认“当前选中的英雄”，所以换谁先选中谁，换完选回来。技能用游戏自带的技能预设，做法和点预设按钮（SkillPreset.xxi）一样。
// 换之前先把原来那套写进文件，中途闪退、重启也换得回来。只有 2026-12-30 这版核对过。
var LITE_LOADOUT = {
    methods: {
        worn: { rva: 0x961990, className: 'Relic', methodName: 'mld', argCount: 2, result: 'System.UInt64', params: ['TaskbarHero.ESlotType', 'System.Int32'] },
        check: { rva: 0x8a8fc0, className: 'tc', methodName: 'kcz', argCount: 1, result: 'TaskbarHero.ValidationResult', params: ['TaskbarHero.MoveRequest'] },
        hero: { rva: 0x9345e0, className: 'xj', methodName: 'lpy', argCount: 1, result: 'zx', params: ['System.Int32'] },
        heroName: { rva: 0x9b0230, className: 'zx', methodName: 'noc', argCount: 0, result: 'System.String', params: [] },
        gearAt: { rva: 0x9b04e0, className: 'zx', methodName: 'noj', argCount: 1, result: 'System.UInt64', params: ['System.Int32'] },
        picked: { rva: 0x934650, className: 'xj', methodName: 'lpz', argCount: 0, result: 'zx', params: [] },
        pick: { rva: 0x934a60, className: 'xj', methodName: 'lqc', argCount: 1, result: 'System.Void', params: ['zx'] },
        presetIndex: { rva: 0x9b00f0, className: 'zx', methodName: 'nnx', argCount: 0, result: 'System.Int32', params: [] },
        setPresetIndex: { rva: 0x9b2b00, className: 'zx', methodName: 'npe', argCount: 1, result: 'System.Void', params: ['System.Int32'] },
        skillAt: { rva: 0x9b0330, className: 'zx', methodName: 'nog', argCount: 1, result: 'System.Int32', params: ['System.Int32'] },
        skillAttr: { rva: 0x9268e0, className: 'we', methodName: 'kzj', argCount: 2, result: 'TaskbarHero.AttributeCache', params: ['System.Int32', 'System.Int32'] },
        equipSkill: { rva: 0x9a04e0, className: 'AttributeCache', methodName: 'nle', argCount: 1, result: 'System.Boolean', params: ['System.Int32'] },
        takeSkill: { rva: 0x9a0560, className: 'AttributeCache', methodName: 'nlf', argCount: 0, result: 'System.Boolean', params: [] },
        findPreset: { rva: 0xce8e50, className: 'SkillPreset', methodName: 'xxu', argCount: 2, result: 'SkillPresetSaveData', params: ['System.Int32', 'System.Int32'] },
        savePreset: { rva: 0xce91f0, className: 'SkillPreset', methodName: 'xxw', argCount: 2, result: 'System.Void', params: ['zx', 'System.Int32'] },
        loadPreset: { rva: 0xce9520, className: 'SkillPreset', methodName: 'xxx', argCount: 2, result: 'System.Void', params: ['zx', 'System.Int32'] }
    },
    boxType: 7, relicType: 8, gearType: 5, boxes: 2, sockets: 8,
    gearNames: ['武器', '副手', '头盔', '铠甲', '手套', '鞋子', '项链', '耳环', '戒指', '护腕'],
    graceMs: 60000, outMs: 2000, retryMs: 60000, maxTries: 2
};
var g_liteLoadout = { enabled: false, sets: {}, account: '', boss: null, saved: null, after: null, on: false, hold: false, dir: '', file: '', loaded: false, keep: {}, queued: false, mover: null,
    wornAt: 0, seen: false, outAt: 0, retryAt: 0, tries: 0, triedAt: 0, count: 0, last: '', bridge: null, hooks: null, hookAt: 0 };

function liteLoadoutLog(text) { if (g_liteLoadout.last !== text) channelLog('Boss换装', text + '。'); g_liteLoadout.last = text; }

function liteLoadoutBridge() {
    if (g_liteLoadout.bridge) return g_liteLoadout.bridge;
    var b = liteAltarResolve(LITE_LOADOUT.methods);
    b.worn.fn = new NativeFunction(b.worn.ptr, 'uint64', ['int', 'int', 'pointer']);
    // 返回 16 字节的结构，第一个参数是放它的地方
    b.check.fn = new NativeFunction(b.check.ptr, 'pointer', ['pointer', 'pointer', 'pointer', 'pointer']);
    b.heroName.fn = new NativeFunction(b.heroName.ptr, 'pointer', ['pointer', 'pointer']);
    b.gearAt.fn = new NativeFunction(b.gearAt.ptr, 'uint64', ['pointer', 'int', 'pointer']);
    b.picked.fn = new NativeFunction(b.picked.ptr, 'pointer', ['pointer']);
    b.pick.fn = new NativeFunction(b.pick.ptr, 'void', ['pointer', 'pointer']);
    b.hero.fn = new NativeFunction(b.hero.ptr, 'pointer', ['int', 'pointer']);
    b.presetIndex.fn = new NativeFunction(b.presetIndex.ptr, 'int', ['pointer', 'pointer']);
    b.setPresetIndex.fn = new NativeFunction(b.setPresetIndex.ptr, 'void', ['pointer', 'int', 'pointer']);
    b.skillAt.fn = new NativeFunction(b.skillAt.ptr, 'int', ['pointer', 'int', 'pointer']);
    b.skillAttr.fn = new NativeFunction(b.skillAttr.ptr, 'pointer', ['int', 'int', 'pointer']);
    b.equipSkill.fn = new NativeFunction(b.equipSkill.ptr, 'bool', ['pointer', 'int', 'pointer']);
    b.takeSkill.fn = new NativeFunction(b.takeSkill.ptr, 'bool', ['pointer', 'pointer']);
    // 这三个是界面类的方法，但都不碰界面对象自己（逐条看过），所以第一个参数传空
    b.findPreset.fn = new NativeFunction(b.findPreset.ptr, 'pointer', ['pointer', 'int', 'int', 'pointer']);
    b.savePreset.fn = new NativeFunction(b.savePreset.ptr, 'void', ['pointer', 'pointer', 'int', 'pointer']);
    b.loadPreset.fn = new NativeFunction(b.loadPreset.ptr, 'void', ['pointer', 'pointer', 'int', 'pointer']);
    g_liteLoadout.bridge = b;
    return b;
}

function liteLoadoutWorn(type, index) { var m = liteLoadoutBridge().worn; return m.fn(type, index, m.mi).toString(); }
function liteLoadoutHero(key) {
    var m = liteLoadoutBridge().hero, zx = m.fn(key, m.mi);
    return isBadPtr(zx) ? null : zx;
}
function liteLoadoutHeroName(zx) { var m = liteLoadoutBridge().heroName; return il2cppString(m.fn(zx, m.mi)) || '有个英雄'; }
function liteLoadoutPicked() { var m = liteLoadoutBridge().picked, zx = m.fn(m.mi); return isBadPtr(zx) ? null : zx; }
function liteLoadoutPick(zx) { var m = liteLoadoutBridge().pick; m.fn(zx, m.mi); }
// 英雄身上的装备和饰品，按格子；空的是 '0'。前 10 格在用，后面的一直是空的，照样记
function liteLoadoutGear(zx) {
    var m = liteLoadoutBridge().gearAt, n = zx.add(0x148).readPointer().add(0x18).readS32(), out = [];
    if (n < 10 || n > 16) throw new Error('英雄的装备栏对不上');
    for (var i = 0; i < n; i++) out.push(m.fn(zx, i, m.mi).toString());
    return out;
}
function liteLoadoutPreset(zx) { var m = liteLoadoutBridge().presetIndex; return m.fn(zx, m.mi); }   // 没选过是 -1
// 身上装着的技能，按栏位；空的是 -1。存档里那份要等下次存档才更新，不能拿来核对
function liteLoadoutSkills(zx, count) {
    var m = liteLoadoutBridge().skillAt, slots = zx.add(0x158).readPointer().add(0x18).readS32(), out = [];
    if (slots < 1 || slots > 8) throw new Error('英雄的技能栏对不上');
    for (var i = 0; i < Math.min(slots, count || slots); i++) out.push(m.fn(zx, i, m.mi));
    return out;
}

// 现在身上这一套：{ boxes: 两个圣物匣, sockets: 每个匣子 8 个孔位里的圣物, presets: { 英雄: 第几套技能 }, skills: { 英雄: 装着的技能 }, gear: { 英雄: 每格的装备 } }
function liteLoadoutRead() {
    var T = LITE_LOADOUT, set = { boxes: [], sockets: [], presets: {}, skills: {}, gear: {} };
    for (var i = 0; i < T.boxes; i++) {
        var row = [];
        for (var p = 0; p < T.sockets; p++) row.push(liteLoadoutWorn(T.relicType, i * T.sockets + p));
        set.boxes.push(liteLoadoutWorn(T.boxType, i));
        set.sockets.push(row);
    }
    liteAltarParty().keys.forEach(function (key) {
        var zx = key > 0 ? liteLoadoutHero(key) : null;
        if (!zx) return;
        set.presets[key] = liteLoadoutPreset(zx);
        set.skills[key] = liteLoadoutSkills(zx);
        set.gear[key] = liteLoadoutGear(zx);
    });
    return set;
}
// 两个匣子谁在前谁在后不算不一样
function liteLoadoutRelicKey(set) {
    return set.boxes.map(function (uid, i) { return uid === '0' ? '' : uid + ':' + set.sockets[i].join(','); }).filter(Boolean).sort().join('|');
}
// 这个英雄的技能一不一样。1.0.27 以前记的没有具体技能，只比第几套
function liteLoadoutSameHero(a, b, key) {
    if (a.presets[key] == null || b.presets[key] == null) return true;
    return a.presets[key] === b.presets[key] && (!a.skills[key] || !b.skills[key] || a.skills[key].join() === b.skills[key].join());
}
// 1.0.28 以前记的没有装备，不比
function liteLoadoutSameGear(a, b, key) { return !a.gear[key] || !b.gear[key] || a.gear[key].join() === b.gear[key].join(); }
function liteLoadoutSame(now, target) {
    return liteLoadoutRelicKey(now) === liteLoadoutRelicKey(target) &&
        Object.keys(now.presets).every(function (key) { return liteLoadoutSameHero(now, target, key) && liteLoadoutSameGear(now, target, key); });
}
// 从文件、设置里读回来的，形状不对就当没有
function liteLoadoutParse(set) {
    var T = LITE_LOADOUT, uid = function (x) { return /^\d+$/.test(String(x)) ? String(x) : null; };
    if (!set || !Array.isArray(set.boxes) || !Array.isArray(set.sockets) || set.boxes.length !== T.boxes || set.sockets.length !== T.boxes) return null;
    var out = { boxes: set.boxes.map(uid), sockets: set.sockets.map(function (row) { return Array.isArray(row) && row.length === T.sockets ? row.map(uid) : [null]; }), presets: {}, skills: {}, gear: {} };
    if (out.boxes.concat(out.sockets[0], out.sockets[1]).some(function (x) { return x === null; })) return null;
    Object.keys(set.presets || {}).forEach(function (key) {
        var n = parseInt(set.presets[key], 10);
        if (Number(key) > 0 && n >= -1) out.presets[key] = n;
        var keys = (set.skills || {})[key];
        if (Array.isArray(keys) && keys.length && keys.length <= 8 && keys.every(Number.isInteger)) out.skills[key] = keys.slice();
        var gear = (set.gear || {})[key];
        if (Array.isArray(gear) && gear.length >= 10 && gear.length <= 16 && gear.every(function (x) { return uid(x) !== null; })) out.gear[key] = gear.map(uid);
    });
    if (set.home) out.home = set.home;
    return out;
}

// 两套里的东西不管穿没穿着，都当锁定的：不合成、不腐蚀、不上交易船、不拿去制作。没认出账号前，设置里记过的都算
function liteLoadoutKeepRefresh() {
    var a = g_liteLoadout, keep = {};
    [a.boss, a.saved, a.after].concat(a.loaded ? [] : Object.keys(a.sets).map(function (k) { return liteLoadoutParse(a.sets[k]); })).forEach(function (set) {
        if (set) liteLoadoutUids(set).forEach(function (uid) { keep[uid] = true; });
    });
    a.keep = keep;
}
function liteLoadoutKept(uid) { return g_liteLoadout.keep[String(uid)] === true; }
var liteLoadoutOrigCorrosion = corrosionCandidate;
corrosionCandidate = function (row) {
    return row && g_liteLoadout.keep[String(row.uid)] === true ? false : liteLoadoutOrigCorrosion.apply(this, arguments);
};
var liteLoadoutOrigTrade = autoTradeShipBaseEligible;
autoTradeShipBaseEligible = function (row) {
    return row && g_liteLoadout.keep[String(row.uid)] === true ? false : liteLoadoutOrigTrade.apply(this, arguments);
};

// 换下来的平时那套过会儿就穿回去，先不存仓：一件件存要十几秒，换回得等它存完
function liteLoadoutStay(row) { return !!row && !!g_liteLoadout.saved && liteLoadoutKept(row.uid); }
var liteLoadoutOrigDeposit = autoDepositCandidate;
autoDepositCandidate = function (row) { return liteLoadoutStay(row) ? false : liteLoadoutOrigDeposit.apply(this, arguments); };
var liteLoadoutOrigFullDeposit = currentFullBackpackDepositCandidate;
currentFullBackpackDepositCandidate = function (row) { return liteLoadoutStay(row) ? false : liteLoadoutOrigFullDeposit.apply(this, arguments); };

// 哪个号的：记的那套按账号分开放，换之前的那套也各存各的文件。账号还读不到就先不换
function liteLoadoutLoad() {
    var a = g_liteLoadout;
    if (a.loaded) return true;
    var m = /^steam:(\d+)$/.exec(tradeShipAccountKey()), left = null;
    if (!m || !a.dir) return false;
    a.account = m[0];
    a.file = a.dir + 'tbh_butler_worn_' + m[1] + '.json';
    a.boss = liteLoadoutParse(a.sets[a.account]);
    try { left = JSON.parse(File.readAllText(a.file).split('\n')[0]); } catch (e) {}   // 没换过装就没有这个文件
    a.saved = liteLoadoutParse(left && left.saved);
    a.after = a.saved && liteLoadoutParse(left.after);
    a.on = !!a.after;
    a.hold = !!a.saved && left.hold === true;
    a.seen = !!a.saved;
    a.loaded = true;
    liteLoadoutKeepRefresh();
    if (a.saved) liteLoadoutLog(a.hold ? '现在穿着 Boss 套，记下或点“换回平时的”后换回' : '上次还穿着 Boss 套就断开了，不在 Boss 里就换回原来那套');
    return true;
}

// 写盘。writeAllText 不会截短旧文件，所以末尾加换行，读的人只看第一行
function liteLoadoutStore() {
    var a = g_liteLoadout;
    if (!a.file) throw new Error('没有存放原来那套的文件');
    File.writeAllText(a.file, JSON.stringify(a.saved ? { saved: a.saved, after: a.after, hold: a.hold, at: Date.now() } : null) + '\n');
    liteLoadoutKeepRefresh();
}
function liteLoadoutForget() {
    var a = g_liteLoadout;
    a.saved = null;
    a.after = null;
    a.on = false;
    a.hold = false;
    a.retryAt = 0;
    liteLoadoutStore();
}

// 背包和已解锁仓库的每一格
function liteLoadoutSlots() {
    var player = findPlayerSaveData(), info = classInfo('TaskbarHero', 'PlayerSaveData'), out = [];
    if (isObviouslyInvalidPtr(player)) throw new Error('读不到背包');
    var stash = Math.max(1, g_liteStashPages.count) * STASH_PAGE_SIZE;
    [['inventorySaveDatas', 'InventorySaveData', 1], ['stashSaveDatas', 'StashSaveData', 2]].forEach(function (row) {
        var f = classInfo('TaskbarHero.EasySaveData', row[1]).fields, open = f.IsUnlock != null ? f.IsUnlock : f.IsUnLock;   // 背包和仓库这个字段大小写不一样
        if (info.fields[row[0]] == null || f.Index == null || f.ItemUniqueId == null || open == null) throw new Error('背包的字段和这版游戏对不上');
        readListObjects(player.add(info.fields[row[0]]).readPointer()).forEach(function (o) {
            if (isObviouslyInvalidPtr(o)) return;
            var index = o.add(f.Index).readS32(), uid = readU64Text(o.add(f.ItemUniqueId));
            out.push({ type: row[2], index: index, uid: uid, open: o.add(open).readU8() !== 0 && (row[2] === 1 || index < stash) });
        });
    });
    return out;
}

function liteLoadoutUids(set) {
    return Object.keys(set.gear).reduce(function (all, key) { return all.concat(set.gear[key]); }, set.boxes.concat(set.sockets[0], set.sockets[1])).filter(function (uid) { return uid !== '0'; });
}
// Boss 套平时放在哪一格：{ 编号: [背包 1 / 仓库 2, 第几格] }，换回后照着放
function liteLoadoutHomes(set) {
    var uids = liteLoadoutUids(set), home = {};
    liteLoadoutSlots().forEach(function (s) { if (uids.indexOf(s.uid) >= 0) home[s.uid] = [s.type, s.index]; });
    return home;
}
// 放回原来那格，锁跟着东西走。那格被别的占了，游戏会把两件对调。返回没放回去的件数
function liteLoadoutGoHome(home) {
    var left = 0;
    Object.keys(home || {}).forEach(function (uid) {
        var slots = liteLoadoutSlots(), to = home[uid], m = g_liteLoadout.mover;
        function at() { return slots.filter(function (s) { return s.uid === uid; })[0]; }
        var s = at();
        if (!s || (s.type === to[0] && s.index === to[1])) return;   // 还穿着的不管
        if (m) m.move.fn(m.manager, createNativeMoveRequest({ slotType: s.type, index: s.index, quantity: 1 }, to[0], to[1], 1), m.callback, m.move.mi);
        slots = liteLoadoutSlots();
        s = at();
        if (!s || s.type !== to[0] || s.index !== to[1]) left++;
    });
    return left;
}

// 挪一件。返回空串是游戏答应了，否则是原因；到没到位由调用的人再看
function liteLoadoutMove(fromType, fromIndex, toType, toIndex) {
    var b = liteLoadoutBridge(), out = Memory.alloc(16), source = { slotType: fromType, index: fromIndex, quantity: 1 };
    out.writeByteArray([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
    b.check.fn(out, g_liteLoadout.mover.manager, createNativeMoveRequest(source, toType, toIndex, 1), b.check.mi);
    if (out.readU8() === 0) return '游戏不让换' + (function (s) { return s && s !== 'Toast_Item_CannotMove' ? '（' + s + '）' : ''; })(il2cppString(out.add(8).readPointer()));
    var m = g_liteLoadout.mover;
    m.move.fn(m.manager, createNativeMoveRequest(source, toType, toIndex, 1), m.callback, m.move.mi);
    return '';
}

// 穿上、取下用的一双手：没换成的原因都记进 bad。worn(type, index) 是现在那格上的东西
function liteLoadoutHands(worn) {
    var bad = [], slots = liteLoadoutSlots(), sj = tbhName('sj');
    // 找回调要翻一遍所有类，一次换装只找一回
    g_liteLoadout.mover = { move: resolveAutoDepositBridge().moveRequest, manager: findStaticSingleton(classInfo('', sj).klass, sj), callback: resolveMoveResultCallback() };
    if (isBadPtr(g_liteLoadout.mover.manager)) bad.push('物品移动还没准备好');
    function bagSlot(uid) { return slots.filter(function (s) { return s.uid === uid; })[0]; }
    function takeOff(type, index, name) {
        var free = slots.filter(function (s) { return s.uid === '0' && s.open; })[0], uid = worn(type, index);
        var why = free ? liteLoadoutMove(type, index, free.type, free.index) : '背包和仓库都没有空格';
        if (!why && worn(type, index) !== '0') why = '没有取下来';
        if (why) { bad.push(name + '：' + why); return false; }
        free.uid = uid;
        return true;
    }
    function putOn(uid, type, index, name) {
        var s = bagSlot(uid), old = worn(type, index);
        var why = s ? liteLoadoutMove(s.type, s.index, type, index) : '背包和仓库里找不到';
        if (!why && worn(type, index) !== uid) why = '没有换上';
        if (why) { bad.push(name + '：' + why); return false; }
        s.uid = old;
        return true;
    }
    return { bad: bad, takeOff: takeOff, putOn: putOn, reread: function () { slots = liteLoadoutSlots(); } };
}

// 把身上的圣物匣和圣物换成 target。返回没换成的原因，全换好是空的
function liteLoadoutApplyRelics(target) {
    var T = LITE_LOADOUT, worn = liteLoadoutWorn, hands = liteLoadoutHands(worn), bad = hands.bad, takeOff = hands.takeOff, putOn = hands.putOn, place = [], used = {};
    if (bad.length) return bad;
    // 已经穿着的匣子留在原位，别的补到剩下的位置
    target.boxes.forEach(function (uid, i) {
        var at = uid === '0' ? -1 : [0, 1].filter(function (k) { return worn(T.boxType, k) === uid; })[0];
        if (at >= 0) { place[i] = at; used[at] = true; }
    });
    target.boxes.forEach(function (uid, i) {
        if (place[i] != null) return;
        var at = used[i] ? 1 - i : i, name = '第 ' + (at + 1) + ' 个圣物匣', cur = worn(T.boxType, at);
        used[at] = true;
        place[i] = -1;
        if (uid === '0') { if (cur !== '0') takeOff(T.boxType, at, name); }
        else if (putOn(uid, T.boxType, at, name)) place[i] = at;
        hands.reread();   // 换下来的匣子会把里面的圣物倒进空格
    });
    if (bad.length) return bad;
    // 要用的圣物还装在别的孔里，先取下来
    var want = {};
    place.forEach(function (at, i) { if (at >= 0) target.sockets[i].forEach(function (uid, p) { want[at * T.sockets + p] = uid; }); });
    var needed = Object.keys(want).map(function (k) { return want[k]; }).filter(function (uid) { return uid !== '0'; });
    Object.keys(want).forEach(function (k) {
        var cur = worn(T.relicType, Number(k));
        if (cur !== '0' && cur !== want[k] && (want[k] === '0' || needed.indexOf(cur) >= 0)) takeOff(T.relicType, Number(k), '圣物');
    });
    Object.keys(want).forEach(function (k) {
        if (want[k] !== '0' && worn(T.relicType, Number(k)) !== want[k])
            putOn(want[k], T.relicType, Number(k), '第 ' + (Math.floor(k / T.sockets) + 1) + ' 个匣子的圣物');
    });
    return bad;
}

// 把英雄身上的装备和饰品换成 target，只动不一样的那几件。skip(英雄) 为真的不碰。返回没换成的原因，全换好是空的
function liteLoadoutApplyGear(target, skip) {
    var T = LITE_LOADOUT, jobs = [], needed = {};
    Object.keys(target.gear).forEach(function (key) {
        var zx = skip && skip(key) ? null : liteLoadoutHero(Number(key));
        if (!zx) return;
        var now = liteLoadoutGear(zx);
        target.gear[key].forEach(function (uid, i) {
            if (now[i] === undefined || now[i] === uid) return;
            jobs.push({ zx: zx, index: i, uid: uid, old: now[i], name: liteLoadoutHeroName(zx) + '的' + (T.gearNames[i] || '装备') });
            if (uid !== '0') needed[uid] = true;
        });
    });
    if (!jobs.length) return [];
    var home = liteLoadoutPicked(), on = null;
    var hands = liteLoadoutHands(function (type, index) { return liteLoadoutGear(on)[index]; });
    if (hands.bad.length) return hands.bad;
    function pick(zx) {
        if (on && on.equals(zx)) return;
        liteLoadoutPick(zx);
        on = liteLoadoutPicked();
        if (!on || !on.equals(zx)) throw new Error('选不中要换装备的英雄');   // 选错了会穿到别人身上
    }
    try {
        // 要空着的、要给别的格子用的，先取下来；别的直接对换，不占空格
        jobs.forEach(function (j) { if (j.old !== '0' && (j.uid === '0' || needed[j.old])) { pick(j.zx); hands.takeOff(T.gearType, j.index, j.name); } });
        hands.reread();
        jobs.forEach(function (j) { if (j.uid !== '0' && !hands.bad.length) { pick(j.zx); hands.putOn(j.uid, T.gearType, j.index, j.name); } });
    } finally { if (home && on && !on.equals(home)) liteLoadoutPick(home); }
    return hands.bad;
}

// 把英雄身上的技能换成 keys（按栏位的顺序）。走技能面板装上、取下的同一对方法，没学的游戏自己会拒绝。返回还差几个
function liteLoadoutSetSkills(zx, hero, keys) {
    var b = liteLoadoutBridge(), now = liteLoadoutSkills(zx, keys.length);
    function call(m, key, arg) {
        var attr = b.skillAttr.fn(hero, key, b.skillAttr.mi);
        if (isBadPtr(attr)) return;
        if (arg == null) m.fn(attr, m.mi); else m.fn(attr, arg, m.mi);
    }
    // 从第一个不一样的栏位起全取下，再照顺序装回，位置才对
    var from = keys.findIndex(function (k, i) { return k !== now[i]; });
    if (from < 0) return 0;
    from = Math.max(1, from);   // 第 1 格是普攻，不动
    now.slice(from).forEach(function (k) { if (k > 0) call(b.takeSkill, k); });
    keys.slice(from).forEach(function (k, i) { if (k > 0) call(b.equipSkill, k, from + i); });
    now = liteLoadoutSkills(zx, keys.length);
    return keys.filter(function (k) { return k > 0 && now.indexOf(k) < 0; }).length;
}
function liteLoadoutPresetKeys(row) {
    var list = row.add(0x20).readPointer(), n = list.add(0x18).readS32(), keys = [];
    if (n < 0 || n > 8) throw new Error('技能预设的内容不对');
    for (var i = 0; i < n; i++) keys.push(list.add(0x20 + i * 4).readS32());
    return keys;
}

// 换技能：预设不一样先换预设（先把现在这套存进原来的位置，再读要换的那套，最后改“第几套”），
// 再照记下的把技能一个个装对。游戏读预设会漏装：没点“技能栏位”天赋的英雄，除了普攻只装回 1 个。返回没换成的说明
function liteLoadoutApplySkills(set, skip) {
    var b = liteLoadoutBridge(), said = [];
    Object.keys(set.presets).forEach(function (key) {
        var zx = liteLoadoutHero(Number(key)), want = set.presets[key], keys = set.skills[key];
        if (!zx || (skip && skip(key))) return;
        var cur = liteLoadoutPreset(zx);
        if (cur !== want) {
            if (cur < 0 || want < 0) { said.push('有个英雄没选技能预设，技能没换'); return; }   // 换了就回不来
            var row = b.findPreset.fn(ptr(0), Number(key), want, b.findPreset.mi);
            if (isBadPtr(row) || isBadPtr(row.add(0x18).readPointer()) || isBadPtr(row.add(0x20).readPointer())) {
                said.push('有个英雄的第 ' + (want + 1) + ' 套技能是空的，技能没换');
                return;
            }
            keys = keys || liteLoadoutPresetKeys(row);
            b.savePreset.fn(ptr(0), zx, cur, b.savePreset.mi);
            try { b.loadPreset.fn(ptr(0), zx, want, b.loadPreset.mi); }
            finally { b.setPresetIndex.fn(zx, want, b.setPresetIndex.mi); }
        }
        var left = keys ? liteLoadoutSetSkills(zx, Number(key), keys) : 0;
        if (left) said.push('有个英雄少装了 ' + left + ' 个技能，请看一下');
    });
    return said;
}

// 换上 Boss 套。在游戏主线程里调用；出什么错都不往外抛，不耽误进场
function liteLoadoutWear() {
    var a = g_liteLoadout, now = Date.now();
    if (!a.enabled || !g_running) return;
    try {
        if (!liteLoadoutLoad() || !a.boss) return;
        a.wornAt = now;
        a.seen = false;
        a.outAt = 0;
        // 自己打的会走到这里两次（进场前一次，进场那个钩子又一次），刚试过就不再试
        if (a.on || a.tries >= LITE_LOADOUT.maxTries || (a.tries && now - a.triedAt < 5000)) return;
        var set = liteLoadoutRead();
        if (liteLoadoutSame(set, a.boss)) { a.on = !!a.saved; return; }
        a.tries++;
        a.triedAt = now;
        if (!a.saved) {
            set.home = liteLoadoutHomes(a.boss);
            a.saved = set;
            a.after = null;
            try { liteLoadoutStore(); }
            catch (e) { a.saved = null; throw new Error('原来那套存不下来，先不换（' + chineseError(e) + '）'); }
        }
        // 记 Boss 套时在队里、现在不在的英雄不碰：没存他原来的，换了就回不去
        var away = function (key) { return a.saved.presets[key] == null; }, both = function (target) {
            var bad = liteLoadoutApplyRelics(target);
            return bad.length ? bad : liteLoadoutApplyGear(target, away);
        };
        var bad = both(a.boss);
        if (bad.length) {
            var back = both(a.saved);
            if (back.length) { a.after = null; liteLoadoutStore(); } else { liteLoadoutGoHome(a.saved.home); liteLoadoutForget(); }
            return liteLoadoutLog('Boss 套没换上：' + bad[0] + (back.length ? '；原来那套也没全换回去（' + back[0] + '），打完再试' : '；已经换回原样，这次用原来的打'));
        }
        var said = liteLoadoutApplySkills(a.boss, away);
        a.on = true;
        a.after = liteLoadoutRead();
        liteLoadoutStore();
        a.count++;
        a.last = '';
        liteLoadoutLog('换上 Boss 套了' + (said.length ? '；' + said.join('；') : '') + '，用时 ' + (Date.now() - now) + ' 毫秒');
    } catch (e) {
        liteLoadoutLog('换 Boss 套出错：' + chineseError(e) + (a.saved ? '；打完会换回原来那套' : ''));
    }
}

// 换回原来那套。打的时候你自己动过的部分不碰
function liteLoadoutRestore() {
    var a = g_liteLoadout, now = liteLoadoutRead(), after = a.after, said = [], bad = [], left = 0;
    if (!a.saved) return;
    if (liteLoadoutRelicKey(now) !== liteLoadoutRelicKey(a.saved)) {
        if (!after || liteLoadoutRelicKey(now) === liteLoadoutRelicKey(after)) bad = liteLoadoutApplyRelics(a.saved);
        else said.push('圣物你自己换过，没动');
    }
    var gearMine = false;
    if (!bad.length) bad = liteLoadoutApplyGear(a.saved, function (key) {
        var changed = !!after && !liteLoadoutSameGear(now, after, key) && !liteLoadoutSameGear(now, a.saved, key);
        gearMine = gearMine || changed;
        return changed;
    });
    if (gearMine) said.push('有英雄的装备你自己换过，没动');
    if (!bad.length && !said.length) left = liteLoadoutGoHome(a.saved.home);
    if (left) said.push('有 ' + left + ' 件没放回原来那格，在背包或仓库的空格里');
    var mine = false;
    said = said.concat(liteLoadoutApplySkills(a.saved, function (key) {
        var changed = !!after && !liteLoadoutSameHero(now, after, key) && !liteLoadoutSameHero(now, a.saved, key);
        mine = mine || changed;
        return changed;
    }));
    if (mine) said.push('有英雄的技能你自己换过，没动');
    if (bad.length) {
        a.on = false;
        a.after = null;   // 换到一半，下次不管现在什么样都接着换
        a.retryAt = Date.now() + LITE_LOADOUT.retryMs;
        liteLoadoutStore();
        return liteLoadoutLog('原来那套没全换回去：' + bad[0] + '，过 1 分钟再试');
    }
    liteLoadoutForget();
    a.last = '';
    liteLoadoutLog('换回原来那套了' + (said.length ? '；' + said.join('；') : ''));
}

function liteLoadoutCapture() {
    var a = g_liteLoadout;
    if (!liteLoadoutLoad()) return liteLoadoutLog('还读不到是哪个 Steam 账号，等一下再记');
    var set = liteLoadoutRead();
    if (!liteLoadoutUids(set).length) return liteLoadoutLog('身上没有圣物匣，也没有装备，没记');
    a.boss = a.sets[a.account] = set;
    var back = a.hold;
    if (back) liteLoadoutRelease();
    if (a.saved) { a.after = set; liteLoadoutStore(); }
    liteLoadoutKeepRefresh();
    send({ type: 'lite_loadout_boss', account: a.account, boss: set, back: back });
}

// 点按钮先穿上 Boss 套，改好了再记，省得一件件找。这期间不自己换回；记下，或点“换回平时的”，过几秒就换回
function liteLoadoutHold() {
    var a = g_liteLoadout;
    if (!liteLoadoutLoad()) return liteLoadoutLog('还读不到是哪个 Steam 账号，等一下再点');
    if (!a.boss) return liteLoadoutLog('还没记过 Boss 套，先自己穿好，再点“把现在穿的记成 Boss 套”');
    if (!a.saved) {
        a.tries = 0;
        a.triedAt = 0;
        liteLoadoutWear();
        if (!a.on) { if (liteLoadoutSame(liteLoadoutRead(), a.boss)) liteLoadoutLog('现在穿的就是 Boss 套'); return; }
    }
    a.hold = true;
    liteLoadoutStore();
}
function liteLoadoutRelease() {
    var a = g_liteLoadout;
    a.hold = false;
    a.seen = true;   // 不用等进场那 1 分钟
    a.outAt = 0;
    if (a.saved) liteLoadoutStore(); else liteLoadoutLog('现在穿的就是平时的，不用换回');
}

// 游戏主线程执行；错误自己处理，不落进原版通用错误分支
function liteProcessLoadout(item) {
    var a = g_liteLoadout;
    a.queued = false;
    if (item.step === 'wear') return liteLoadoutWear();
    try { ({ capture: liteLoadoutCapture, hold: liteLoadoutHold, release: liteLoadoutRelease, restore: liteLoadoutRestore })[item.step](); }
    catch (e) {
        a.retryAt = Date.now() + LITE_LOADOUT.retryMs;
        liteLoadoutLog(({ capture: '记 Boss 套出错：', hold: '穿 Boss 套出错：' }[item.step] || '换回原来那套出错：') + chineseError(e) + (a.saved ? '，过 1 分钟再试' : ''));
    }
}
function liteLoadoutQueue(step) {
    if (!ensureUpdateHook()) return false;
    g_liteLoadout.queued = true;
    g_queue.push({ action: 'liteLoadout', step: step, at: Date.now() });
    return true;
}

function liteLoadoutIsBoss(stage) {
    return !!stage && Object.keys(AUTO_BOSS_TARGETS).some(function (name) {
        return AUTO_BOSS_TARGETS[name].stageKey === stage.stageKey && AUTO_BOSS_TARGETS[name].stageType === stage.stageType;
    });
}
function liteLoadoutInBoss() { return liteLoadoutIsBoss(liteAltarStage()) || liteAltarInBoss(); }
// 自己打的那几次之间不换来换去
function liteLoadoutFighting() {
    var b = g_liteBoss.wait, w = liteAltarFightWait();
    return !!(b && b.kind !== 'back') || !!(w && (w.kind === 'entering' || w.kind === 'fight'));
}

// 进场那一下的两个入口。切关卡才走到，平时不占游戏时间
function liteLoadoutWatch() {
    var a = g_liteLoadout;
    if (a.hooks || Date.now() < a.hookAt) return;
    a.hookAt = Date.now() + 60000;
    var enter = resolveAutoBossStageBridge().enterStage.ptr, challenge = liteAltarFightBridge().challenge.ptr;
    liteLoadoutBridge();
    a.hooks = [
        Interceptor.attach(enter, { onEnter: function (args) {
            if (!a.enabled || !g_running) return;
            var stage = null;
            try { stage = readAutoBossStageInfo(args[0]); } catch (e) {}
            if (liteLoadoutIsBoss(stage)) liteLoadoutWear();
            else if (stage && a.on && a.saved && !a.hold && !liteLoadoutFighting() && !liteLoadoutBusy()) liteProcessLoadout({ step: 'restore' });   // 打完点去别的关，当场换回
        } }),
        Interceptor.attach(challenge, { onEnter: function () { liteLoadoutWear(); } })
    ];
}

// 手头有正要挪东西的活就等一下。腐蚀交上去、等游戏结算的那一两分钟不算：东西已经在魔方里，存仓这时候也照样挪
function liteLoadoutBusy() {
    var pending = g_corrosionPending;
    g_corrosionPending = null;
    try { return mapSwitchMutationBusy(); } finally { g_corrosionPending = pending; }
}

// 脚本线程：只看在不在 Boss 里、到没到时间，排任务
function liteLoadoutPass() {
    var a = g_liteLoadout, T = LITE_LOADOUT, now = Date.now();
    if (!tbhNewBuild() || !g_running || a.queued || !liteLoadoutLoad()) return;
    var wants = a.enabled && !!a.boss;
    if (!wants && !a.saved) return;
    if (wants) {
        try { liteLoadoutWatch(); }
        catch (e) { liteLoadoutLog('进场的入口认不出来，只能进场后再换：' + chineseError(e)); }
    }
    if (liteLoadoutInBoss()) {
        a.seen = true;
        a.outAt = 0;
        if (wants && !a.on && a.tries < T.maxTries) liteLoadoutQueue('wear');
        return;
    }
    if (now - a.triedAt > T.graceMs) a.tries = 0;
    if (a.hold) { a.outAt = 0; return; }
    if (!a.saved || (!a.seen && now - a.wornAt < T.graceMs) || liteLoadoutFighting() || !liteAltarStage()) { a.outAt = 0; return; }
    if (!a.outAt) a.outAt = now;
    if (now - a.outAt >= T.outMs && now >= a.retryAt && !liteLoadoutBusy()) liteLoadoutQueue('restore');
}

rpc.exports.liteloadout = function (step) {
    if (!tbhNewBuild()) return '这版游戏还没适配换装';
    if (!g_running) return '还没开始，先点“开始”';
    if (g_liteLoadout.queued) return '正在换装，等一下再点';
    if (step === 'hold' && !g_liteLoadout.enabled) return '先勾选“进 Boss 前换上 Boss 套，打完换回”，点“保存并应用设置”';
    return liteLoadoutQueue(step) ? '' : '游戏还没准备好，等一下再点';
};

var liteLoadoutOrigCyclePass = runAutomationCyclePass;
runAutomationCyclePass = function () {
    var a = g_liteLoadout;
    if (tbhNewBuild() && g_running) try { liteLoadoutLoad(); } catch (e) {}   // 先认出两套里有什么，合成、腐蚀才不会碰
    var next = liteLoadoutOrigCyclePass.apply(this, arguments);
    try { liteLoadoutPass(); } catch (e) { a.retryAt = Date.now() + LITE_LOADOUT.retryMs; liteLoadoutLog('看换装时出错：' + chineseError(e)); }
    return a.saved || a.queued ? Math.min(next, a.outAt ? 1000 : 2000) : next;
};

var liteLoadoutStartLoop = startLoop;
startLoop = function (configJson) {
    var cfg = {}, a = g_liteLoadout;
    try { cfg = JSON.parse(configJson || '{}') || {}; } catch (e) {}
    a.enabled = cfg.liteLoadout === true && tbhNewBuild();
    a.sets = cfg.bossLoadouts || {};
    a.dir = String(cfg.liteLoadoutDir || '');
    if (a.loaded) a.boss = liteLoadoutParse(a.sets[a.account]);
    a.queued = false;
    a.tries = 0;
    a.retryAt = 0;
    a.hookAt = 0;
    a.last = '';
    liteLoadoutKeepRefresh();
    return liteLoadoutStartLoop.apply(this, arguments);
};
var liteLoadoutStopLoop = stopLoop;
stopLoop = function () {
    if (g_running && g_liteLoadout.saved) liteLoadoutLog('现在还穿着 Boss 套，下次点“开始”后换回');
    g_liteLoadout.queued = false;
    return liteLoadoutStopLoop.apply(this, arguments);
};
"""


# ---------------------------------------------------------------------------
# 新版游戏兼容。混淆名每次更新都会整体换一套，还有同签名的假方法，所以名字、RVA、字段偏移都按版本写死并逐个核对。
# 2026-12-17 版（载入大小 127385600）首次适配；2026-12-21 17:33 更新（载入大小 120930304，Steam build 27565965）
# 类名基本没变，方法名、字段名整体平移了 0~45 位，下面的表按新版逐个对过签名和字段类型。
# 2026-12-24 更新（载入大小 120963072，Steam build 27620430）：名字和字段偏移都没变，只有一部分方法地址挪了。
# 2026-12-30 更新（载入大小 121319424，Steam build 27757818）：用到的名字都没变，方法地址全挪了；
# 魔方 Cube 的静态字段从 0x1b0 起整体后移 8；仓库每格能叠几个改成按物品算。
# 交易船在新版里仍强制关闭。旧版（114753536）走原来的名字，不受影响。
NEW_BUILD_JS = r"""
var TBH_NEW_BUILD_SIZE = 121319424;
function tbhNewBuild() { try { return GA.size === TBH_NEW_BUILD_SIZE; } catch (e) { return false; } }
var TBH_NEW_NAMES = {
    sj: 'tc', '<>9__19_0': '<>9__21_0', vq: 'xl', binj: 'bwqe', zc: 'bco',
    bjkb: 'bxut', bjkf: 'bxuy', bjkg: 'bxuz', bknd: 'cdjk', bknf: 'cdjm', bkmy: 'cdjf',
    xp: 'zu', vs: 'xo', lel: 'nlt', bike: 'bwmk', bikg: 'bwmm', bikk: 'bwmq',
    bjcd: 'bxgw', blby: 'cehx', birr: 'bwue', biry: 'bwul', vu: 'xr',
    jjt: 'lgr', jjk: 'lfh', jmg: 'ljy', jiw: 'leo',
    xi: 'zn', bizd: 'bxdt', bizp: 'bxeg', bizo: 'bxee', bizw: 'bxeo', bgoq: 'btlb', bksa: 'cduq',
    iko: 'jtd', iku: 'jte'
};
var TBH_NEW_TYPES = { "xo.StageCache": "zt.StageCache" };
function tbhType(t) { return tbhNewBuild() && TBH_NEW_TYPES.hasOwnProperty(t) ? TBH_NEW_TYPES[t] : t; }
var TBH_NEW_STAGE = {
    validateEnter: { rva: 0x99a630, className: 'zn', methodName: 'nds', argCount: 1 },
    enterStage: { rva: 0x99aa10, className: 'zn', methodName: 'ndu', argCount: 2 },
    validatePlague: { rva: 0x99a790, className: 'zn', methodName: 'ndt', argCount: 1 },
    returnScene: { rva: 0x99c1d0, className: 'zn', methodName: 'neg', argCount: 2 }
};
function tbhName(n) { return tbhNewBuild() && TBH_NEW_NAMES.hasOwnProperty(n) ? TBH_NEW_NAMES[n] : n; }
function tbhExchangeOwner() {
    return tbhNewBuild() ? classInfo('TaskbarHero', 'SteamInventoryAdapter') : classInfo('', 'zw');
}
var TBH_NEW_ANCHORS = [
    {ns:'', owner:'tc', name:'kcy', argc:2, rva:0x8a8ce0, result:'System.Void'},
    {ns:'TaskbarHero.UI', owner:'StageBox', name:'ykh', argc:1, rva:0xd19be0, result:'System.Void'},
    {ns:'', owner:'xy', name:'mbw', argc:0, rva:0x978620, result:'System.Boolean'}
];
var TBH_NEW_MOVE_REQUEST = {rva:0x8a8ce0, className:'tc', methodName:'kcy', argCount:2};
var TBH_NEW_DEPOSIT_ALL = {rva:0x8ac560, className:'tc', methodName:'kdo', argCount:2};
// 新版魔方接口（Cube 全是静态方法），按声明顺序和签名逐个核对过
var TBH_NEW_SYNTHESIS = {
    selectRecipe: { rva: 0x8fdfa0, methodName: 'lhm', argCount: 1 },
    selectSpecificRecipe: { rva: 0x8fe230, methodName: 'lhn', argCount: 1 },
    selectSynthesisType: { rva: 0x8fc3b0, methodName: 'lgt', argCount: 1 },
    reset: { rva: 0x911320, methodName: 'lmg', argCount: 0 },
    addSlot: { rva: 0x907ab0, methodName: 'lkc', argCount: 2 },
    executeBackend: { rva: 0x90a810, methodName: 'lko', argCount: 0 },
    triggerRecipe: { rva: 0x902f60, methodName: 'liw', argCount: 1 },
    refreshRecipe: { rva: 0x8ffa70, methodName: 'lhy', argCount: 1 },
    busy: { rva: 0x8f7fe0, methodName: 'lep', argCount: 0 },
    getSlotList: { rva: 0x8f7f40, methodName: 'len', argCount: 0 },
    getSlotUid: { rva: 0x9a0720, namespace: 'TaskbarHero', className: 'CubeInData', methodName: 'nmi', argCount: 0 },
    getSlotItem: { rva: 0x907d50, methodName: 'lkd', argCount: 2 },
    getItemUid: { rva: 0x941560, className: 'xo', methodName: 'lvo', argCount: 0 },
    getItemTier: { rva: 0x941730, className: 'xo', methodName: 'lvz', argCount: 0 }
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
var TBH_NEW_OBSCURED_LONG_DECRYPT = 0x7510e0;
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
// ==== TBH Butler: 卡住的任务自己松开 ====
// 每项任务排队时都立一个“已排队”的标记，做完才放下。任务要是从队列里丢了，标记放不下来，
// 这一项和等它的几项就一直停着，要重开小管家才好。这里每分钟对一次：标记立着、队列里却没有它，
// 连续两次都这样（至少隔 45 秒）就放下标记，让它重新排。
var LITE_ORPHANS = [
    { name: '制作', actions: ['liteCraft'], on: function () { return g_liteCraft.queued; }, clear: function () { g_liteCraft.queued = false; } },
    { name: '公会祭坛', actions: ['liteAltar'], on: function () { return g_liteAltar.queued; }, clear: function () { g_liteAltar.queued = false; } },
    { name: '自动打 Boss', actions: ['liteBoss'], on: function () { return g_liteBoss.queued; }, clear: function () { g_liteBoss.queued = false; } },
    { name: 'Boss 换装', actions: ['liteLoadout'], on: function () { return g_liteLoadout.queued; }, clear: function () { g_liteLoadout.queued = false; } },
    { name: '材料箱', actions: ['liteMaterialSweep'], on: function () { return g_liteSweep.queued; }, clear: function () { g_liteSweep.queued = false; } },
    { name: '回普通图', actions: ['liteNormalStageSwitch'], on: function () { return g_liteNormalQueued; }, clear: function () { g_liteNormalQueued = false; } },
    { name: '传送门操作', actions: ['liteNormalUiRoute'], on: function () { return g_liteNormalRoute; }, clear: function () { liteCancelNormalRoute(); } },
    { name: '腐蚀', actions: ['corrosionBatch'], on: function () { return g_corrosionQueued; }, clear: function () { g_corrosionQueued = false; } },
    { name: '腐蚀结算', actions: ['corrosionFinish'], on: function () { return g_corrosionFinishQueued; }, clear: function () { g_corrosionFinishQueued = false; } },
    { name: '存仓', actions: ['depositItem', 'depositVerify', 'fullBackpackDeposit'], on: function () { return g_depositQueued || g_depositPending; },
        clear: function () { g_depositQueued = false; g_depositPending = null; } }
];

// 回普通图做到一半被打断（保存设置、停止、任务丢了）：排一个收尾，关传送门、恢复显示、放开切图
function liteCancelNormalRoute() {
    var context = g_liteNormalRoute;
    if (!context) return;
    context.cancelled = true;
    liteQueueNormalRoute(context, 'finalize', 0);
    ensureUpdateHook();
}

function liteReleaseOrphans() {
    if (!g_running || g_activeAutomationAction) return [];
    var now = Date.now();
    return LITE_ORPHANS.filter(function (o) {
        var lost = !!o.on() && !g_queue.some(function (item) { return o.actions.indexOf(item.action) >= 0; });
        if (!lost) { o.since = 0; return false; }
        if (!o.since) { o.since = now; return false; }
        if (now - o.since < 45000) return false;
        o.since = 0;
        o.clear();
        return true;
    }).map(function (o) { return o.name; });
}

var liteOrphanOrigRepair = repairAutomationProgress;
repairAutomationProgress = function () {
    var released = liteReleaseOrphans();
    if (released.length) cycleLog('这几项的任务丢了，已经松开重新排：' + released.join('、') + '。');
    return liteOrphanOrigRepair.apply(this, arguments);
};

// 存仓失败后最长隔 5 分钟才重试，原版在这段时间里腐蚀、制作、领祭坛奖励也跟着等。它们不靠存仓，不用等
var liteOrphanOrigCycleBusy = automationCycleBusy;
automationCycleBusy = function () {
    var one = g_depositRetryAt, bag = g_fullBackpackDepositRetryAt;
    g_depositRetryAt = 0;
    g_fullBackpackDepositRetryAt = 0;
    try { return liteOrphanOrigCycleBusy.apply(this, arguments); }
    finally { g_depositRetryAt = one; g_fullBackpackDepositRetryAt = bag; }
};

// 保存设置和停止都会清空队列，回普通图正做到一半的要收尾，不然以后再也不切图
var liteOrphanStartLoop = startLoop;
startLoop = function () {
    var result = liteOrphanStartLoop.apply(this, arguments);
    LITE_ORPHANS.forEach(function (o) { o.since = 0; });
    liteCancelNormalRoute();
    return result;
};
var liteOrphanStopLoop = stopLoop;
stopLoop = function () {
    var result = liteOrphanStopLoop.apply(this, arguments);
    liteCancelNormalRoute();
    return result;
};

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

// ==== TBH Butler: 魔方腐蚀页选的类别不挡自动腐蚀 ====
// 游戏的腐蚀页有个类别下拉（全部、装备、首饰、材料……），记在 Cube 的静态字段里，关了窗口也还在。
// 选了“材料”，往魔方放装备就返回 29（NotMatchAutoFillCategory），一件都放不进（2026-12-28 晚上就这样停着）。
// 自动腐蚀按小管家自己的规则挑，所以放东西、提交的那一下当成“全部”，做完马上还原，玩家选的不变。
var LITE_CORROSION_CATEGORY = { name: 'bwjz', offset: 8 };
var g_liteCorrosionCategory = { ptr: null, failed: false, said: {} };

function liteCorrosionCategoryPtr() {
    var s = g_liteCorrosionCategory;
    if (s.ptr || s.failed || !tbhNewBuild()) return s.ptr;
    try {
        var klass = findClassByEnumeratedName('', 'Cube'), info = runtimeClassFields(klass);
        var field = info.fieldInfos[LITE_CORROSION_CATEGORY.name];
        if (!field || info.fields[LITE_CORROSION_CATEGORY.name] !== LITE_CORROSION_CATEGORY.offset ||
                !/EAutoFillCategory$/.test(cstr(il2cpp.typeGetName(il2cpp.fieldGetType(field))))) throw new Error('字段对不上');
        var data = il2cpp.classGetStaticFieldData(klass);
        if (isBadPtr(data)) return null;   // 魔方还没初始化，下次再看
        s.ptr = data.add(LITE_CORROSION_CATEGORY.offset);
    } catch (e) {
        s.failed = true;
        corrosionLog('读不到魔方腐蚀页选的类别（' + chineseError(e) + '），请在游戏的腐蚀页选“全部”。');
    }
    return s.ptr;
}

var liteCategoryOrigCorrosionBatch = processCorrosionBatch;
processCorrosionBatch = function () {
    var at = liteCorrosionCategoryPtr(), chosen = at ? at.readS32() : 0;
    if (!chosen) return liteCategoryOrigCorrosionBatch.apply(this, arguments);
    at.writeS32(0);
    try { return liteCategoryOrigCorrosionBatch.apply(this, arguments); }
    finally { at.writeS32(chosen); }
};

// 放不进魔方以前一声不吭，看着就像没在干活。同一种原因 30 分钟说一次
var LITE_CUBE_REFUSAL = { 14: '物品无效', 15: '腐蚀配方没选上', 17: '物品锁着', 19: '物品还在等服务器', 24: '魔方正忙',
    25: '魔方等级不够', 27: '圣物匣里还装着圣物', 29: '腐蚀页选的类别不对' };
function liteCorrosionRefused(row, result) {
    var why = typeof result === 'number' ? (LITE_CUBE_REFUSAL[result] || '游戏不收') + '，代码 ' + result : String(result);
    rejectCorrosionUid(row.uid, why);
    g_corrosionLastResult = '放不进魔方：' + (row.grade || '') + (row.category || '物品') + ' ' + row.itemKey + '（' + why + '）';
    var key = typeof result === 'number' ? result : 'place', said = g_liteCorrosionCategory.said;
    if (said[key] > Date.now()) return;
    said[key] = Date.now() + 30 * 60000;
    corrosionLog(g_corrosionLastResult + '，先跳过。同样的原因 30 分钟内不再写。');
}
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
        "            ? { rva: 0x9a6aa0, className: 'Stash', methodName: 'nhy', argCount: 0 } : LITE_STASH_PAGES);\n"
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
        "    if (tbhNewBuild() && !methodPtr(mi).equals(B.add(0x978620))) throw new Error('材料箱开关接口地址不对');")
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
        "    var recipe = staticData.add(bridge.current ? (tbhNewBuild() ? 0x1e0 : 0x128) : 0x140).readPointer();\n"
        "    var actualType = staticData.add(bridge.current ? (tbhNewBuild() ? 0x308 : 0x244) : 0x254).readS32();")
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
        "    bridge.busy = tbhNewBuild() ? method('', 'Cube', 'lep', 0x8f7fe0, 'bool', ['pointer']) :\n"
        "        method('', 'Cube', 'jix', 0x962470, 'bool', ['pointer']);")
    rep("'CorrosionFunctionResult', 'Initialize', 0xaaafd0,", "'CorrosionFunctionResult', 'Initialize', tbhNewBuild() ? 0x9f3b80 : 0xaaafd0,")
    rep("'CorrosionFunctionResult', 'get_IsSuccess', 0xaab660,", "'CorrosionFunctionResult', 'get_IsSuccess', tbhNewBuild() ? 0x9f4210 : 0xaab660,")
    rep("'CorrosionFunctionResult', 'get_Error', 0xaaac80,", "'CorrosionFunctionResult', 'get_Error', tbhNewBuild() ? 0x9ba210 : 0xaaac80,")
    rep("'CorrosionFunctionResult', 'get_PollutionValue', 0xaab690,", "'CorrosionFunctionResult', 'get_PollutionValue', tbhNewBuild() ? 0x7b94e0 : 0xaab690,")
    rep("    bridge.progress = method('', 'wh', 'khk', 0xa36230, 'int64', ['pointer', 'pointer']);\n"
        "    bridge.recipeType = method('', 'xp', 'lel', 0xa86a40, 'int', ['pointer', 'pointer']);",
        "    bridge.progress = tbhNewBuild() ? tbhNewPollutionReader() : method('', 'wh', 'khk', 0xa36230, 'int64', ['pointer', 'pointer']);\n"
        "    bridge.recipeType = tbhNewBuild() ? method('', 'zu', 'nlt', 0x9ad370, 'int', ['pointer', 'pointer']) :\n"
        "        method('', 'xp', 'lel', 0xa86a40, 'int', ['pointer', 'pointer']);")
    rep("    var controllerField = fields.birr;", "    var controllerField = fields[tbhName('birr')];")
    rep("    var progressField = controllerFields.biry;", "    var progressField = controllerFields[tbhName('biry')];")
    # 后台选腐蚀配方：新版配方目录 bwln / 当前配方 bwlr
    rep("    if (info.fields.bikg !== 0x108 || info.fields.bikk !== 0x128 ||",
        "    if (info.fields[tbhName('bikg')] !== (tbhNewBuild() ? 0x1c0 : 0x108) ||\n"
        "            info.fields[tbhName('bikk')] !== (tbhNewBuild() ? 0x1e0 : 0x128) ||")
    n = src.count("info.fieldInfos.bikg")
    rep("info.fieldInfos.bikg", "info.fieldInfos[tbhName('bikg')]", n)
    n = src.count("info.fieldInfos.bikk")
    rep("info.fieldInfos.bikk", "info.fieldInfos[tbhName('bikk')]", n)
    rep("                'System.Collections.Generic.Dictionary<TaskbarHero.Data.ERecipeType,xp>' ||",
        "                'System.Collections.Generic.Dictionary<TaskbarHero.Data.ERecipeType,' + tbhName('xp') + '>' ||")
    rep("info.fieldInfos[tbhName('bikk')]))) !== 'xp') {", "info.fieldInfos[tbhName('bikk')]))) !== tbhName('xp')) {")
    rep("managedType(recipeRow.value) !== 'xp') {", "managedType(recipeRow.value) !== tbhName('xp')) {")

    # 魔方窗口让开：新版不走制作桥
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
    rep("    if (fields.fields.bizp !== 0xa8 ||", "    if (fields.fields.bizp !== (tbhNewBuild() ? 0x128 : 0xa8) ||")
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
        "    var row = resolveCubeBridgeMethod(tbhNewBuild() ? {className:'zn', methodName:'nci', argCount:3, rva:0x995b50} :\n"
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
        "        methodName: tbhName('iko'), argCount: 0, rva: tbhNewBuild() ? 0xf7fe60 : 0x8fe860});")
    rep("findMethodInfo('TaskbarHero', 'StageNode', 'iku', 1);", "findMethodInfo('TaskbarHero', 'StageNode', tbhName('iku'), 1);")
    rep("cstr(il2cpp.methodGetName(currentCallbackMethod)) !== 'iku' ||", "cstr(il2cpp.methodGetName(currentCallbackMethod)) !== tbhName('iku') ||")

    # 新版 StageManager 不再持有当前关卡缓存，改读 zn 的当前关卡字段（12-17 版叫 bxdg，12-21 版叫 bxeg@0x128。
    # 12-21 适配时错对成前一个 bxef@0x120：那是进裂隙、地下城、祭坛 Boss 时记的“从哪进来的”，平时是空的，当前关卡就一直读不到；12-24 对照 zn.nda 改正）。2026-12-20 实测：人在瘟疫 20 层时它就是那一关，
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
    # 脚本线程不碰引擎的对象锁（见 GATE_JS 里“不调用引擎，直接看界面开没开”）
    rep("        var rows = findObjectsOfType(stageClass);\n        if (!rows.length) return false;",
        "        var rows = liteStageUi();\n        if (!rows.length) return false;")
    rep("            var healthClass = il2cpp.objectGetClass(health);\n"
        "            var alphaMethod = il2cpp.classGetMethod(healthClass, Memory.allocUtf8String('get_alpha'), 0);\n"
        "            var alphaPtr = methodPtr(alphaMethod);\n"
        "            if (isBadPtr(alphaPtr)) continue;\n"
        "            var alpha = new NativeFunction(alphaPtr, 'float', ['pointer', 'pointer'])(health, alphaMethod);\n",
        "            var alpha = liteCanvasAlpha(health);\n")
    rep("    var objectClass = klass('UnityEngine', 'Object', 'UnityEngine.CoreModule.dll');\n",
        "    if (!g_liteMainThread || Process.getCurrentThreadId() !== g_liteMainThread) return [];   // 只许在游戏主线程找\n"
        "    var objectClass = klass('UnityEngine', 'Object', 'UnityEngine.CoreModule.dll');\n")
    # 记录管理器由游戏记日志时顺手记下，不再每 10 秒满场景找一遍
    rep("        var managers = findObjectsOfType(info.klass);\n"
        "        if (managers.length > 0 && setBoxLogHistoryManager(managers[0])) return managers[0];\n", "")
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
    # 游戏里的锁记在格子上（挪东西时跟着走），物品自己的 IsBlocked 一直是空的，原版读的是后者，等于不认锁
    rep("                    sources[uid].push({ source: sourceName, index: index, quantity: quantity });",
        "                    sources[uid].push({ source: sourceName, index: index, quantity: quantity,\n"
        "                        locked: lockField != null && row.add(lockField).readU8() !== 0 });")
    rep("            counts.fields[fieldName].uidField = uidField;\n",
        "            counts.fields[fieldName].uidField = uidField;\n"
        "            var lockField = firstFieldOffset(info.fields, ['IsBlocked', 'isBlocked']);\n")
    rep("                locked: blocked,\n", "                locked: blocked || liteSlotLocked(placed) || liteLoadoutKept(uid),\n")
    rep("        locked: false,\n        lockStateKnown: false,\n",
        "        locked: liteSlotLocked(g_lastPlacedSourcesByUid[uid]) || liteLoadoutKept(uid),\n        lockStateKnown: false,\n")
    # 腐蚀原版根本不看锁
    rep("    if (!row || !row.runtimeInfo || !row.placed || row.equipped ||\n            row.serverPending ||",
        "    if (!row || !row.runtimeInfo || !row.placed || row.equipped || row.locked ||\n            row.serverPending ||")
    # 80 和 90 级一起合成
    rep("    var groups = Object.keys(map).map(function (k) {\n        var g = map[k];\n        var gradeNames",
        "    if (currentBuild) liteMergeTopLevels(map, threshold);\n    var groups = Object.keys(map).map(function (k) {\n        var g = map[k];\n        var gradeNames")
    rep("if (g_sameLevelSynthesis && level !== Number(batch.level || 0)) return", "if (g_sameLevelSynthesis && !liteSameLevel(level, batch)) return")
    rep("if (g_sameLevelSynthesis && selectedLevel !== Number(batch.level || 0)) {", "if (g_sameLevelSynthesis && !liteSameLevel(selectedLevel, batch)) {")
    rep("(g_sameLevelSynthesis && Number(selected.level || 0) !== Number(batch.level || 0))", "(g_sameLevelSynthesis && !liteSameLevel(selected.level, batch))")
    # 合成等确认超时，原版把队列里别的任务也一起丢掉，它们的“已排队”标记就放不下来；只丢合成自己的
    rep("            return item.action === 'boxOpen' || item.action === 'bossStageEnter';", "            return item.action !== 'synthesisBatch' && item.action !== 'synthesisCleanup';")
    # 材料箱的“位置”是物品编号，不是第几格。原版按第几格去取，材料箱里的一直被当成“为空”，从来没腐蚀成过
    rep("                out.push({ slotType: 6, source: '材料仓库', index: source.index | 0 });",
        "                out.push({ slotType: 6, source: '材料仓库', index: Number(item.itemKey) || 0 });")
    rep("            observed.push(source.source + '第' + source.index + '格为空');",
        "            observed.push(source.slotType === 6 ? '材料箱里没找到' : source.source + '第' + source.index + '格为空');")
    rep("            observed.push(source.source + '第' + source.index + '格现为唯一编号' + (runtimeUid || '未知'));",
        "            observed.push((source.slotType === 6 ? '材料箱里的' : source.source + '第' + source.index + '格') + '现为唯一编号' + (runtimeUid || '未知'));")
    # 放不进魔方要说出来
    rep("if (!verified.ok) { rejectCorrosionUid(row.uid, verified.reason); return; }",
        "if (!verified.ok) { liteCorrosionRefused(row, verified.reason); return; }")
    rep("if (result !== 0) { rejectCorrosionUid(row.uid, '腐蚀槽位添加结果 ' + result); return; }",
        "if (result !== 0) { liteCorrosionRefused(row, result); return; }")
    # 腐蚀有了回包、收尾却一直出错时，原版没有超时，会一直占着；3 分钟后也放开
    rep("    if (!g_corrosionPending || g_corrosionPending.response) return;\n    var pendingAge",
        "    if (!g_corrosionPending || (g_corrosionPending.response && Date.now() - g_corrosionPending.at < 180000)) return;\n    var pendingAge")
    # 开始时那行日志按类别写腐蚀范围，原版写的是没在用的统一品级
    rep("gradeZh(g_corrosionMaxGrade) + '及以下，'", "liteCorrosionRuleText() + '，'")
    rep("'，自动打Boss=' + (g_autoBossEnabled ?", "'，自动打Boss=' + (g_liteBoss.enabled ?")
    rep("    batch.items = item.selectedItems.slice(0, g_threshold);\n",
        "    batch.items = item.selectedItems.slice(0, g_threshold);\n"
        "    if (batch.levelKey === LITE_TOP.key && liteTopHighs(batch.items) < LITE_TOP.need) {\n"
        "        g_synthesisAutoFillRejectedGroups[batch.key] = { reason: '80-90 混合没放够 90 级', at: Date.now(), retryAt: Date.now() + 10 * 60000 };\n"
        "        finishRecoverableSynthesisBatch(bridge, item, '80-90 混合：放进去的 90 级不到 ' + LITE_TOP.need + ' 件，不合');\n"
        "        return;\n"
        "    }\n")
    rep("label += '/Lv.' + (g.level || g.levelKey);", "label += '/Lv.' + (g.levelKey === LITE_TOP.key ? '80~90' : g.level || g.levelKey);")
    # 存仓能叠就叠：挑格子时带上物品，只挪叠得下的数量，叠不上去就改放空格
    rep("    var target = orderedStashTarget(bridge);\n", "    var target = orderedStashTarget(bridge, row, source);\n")
    rep("    var pageIndex = target.pageIndex;\n    item.failureContext.sourceIndex",
        "    var pageIndex = target.pageIndex;\n"
        "    if (target.room) source.quantity = Math.min(source.quantity, target.room);\n"
        "    item.failureContext.sourceIndex")
    rep("        stashKind:'stash',\n", "        stashKind:'stash',stacked:!!target.room,\n")
    rep("            g_depositPending=null;\n            throw new Error(pending.requestError||('存仓未确认",
        "            if (pending.stacked) { liteStackRefused(pending); return; }\n"
        "            g_depositPending=null;\n            throw new Error(pending.requestError||('存仓未确认")
    rep("            : ('仓库 ' + (pageIndex + 1) + ' 第 ' + ((flatIndex % STASH_PAGE_SIZE) + 1) + ' 格。')));",
        "            : ('仓库 ' + (pageIndex + 1) + ' 第 ' + ((flatIndex % STASH_PAGE_SIZE) + 1) + ' 格' + (pending.stacked ? '，叠在原有的上面。' : '。'))));")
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
        "                    } else if (item.action === 'liteAltar') {\n"
        "                        liteProcessAltar(item);\n"
        "                    } else if (item.action === 'liteBoss') {\n"
        "                        liteProcessBoss();\n"
        "                    } else if (item.action === 'liteLoadout') {\n"
        "                        liteProcessLoadout(item);\n"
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
    out = GATE_JS + '\n' + NEW_BUILD_JS + '\n' + src + '\n' + FOOTER_JS + '\n' + ALTAR_JS + '\n' + BOSS_JS + '\n' + LOADOUT_JS + '\n' + NEW_BUILD_FOOTER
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
