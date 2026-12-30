// 运行：node --test test_material_stacking.js
// 取 tbh_butler.js 的真代码。假游戏照 tc.kee 的行为写：目标格同编号就合并，每格最多 5 个（灵魂石碎片 50 个），满了不动，编号不同则对调。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8').replace(/\r\n/g, '\n');
const cut = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i >= 0 && j > i, a); return src.slice(i, j); };
const fn = n => { const i = src.indexOf('\nfunction ' + n + '('); assert.ok(i >= 0, n); return src.slice(i, src.indexOf('\n}\n', i) + 3); };
const code = cut('var STASH_PAGE_SIZE = 49;', 'function backpackCapacityState') +
    ['orderedStashTarget', 'backpackSourceForDeposit', 'processAutoDepositQueueItem', 'placementQuantity', 'depositMovementConfirmed', 'verifyAutoDepositPending', 'stashSideQuantity'].map(fn).join('') +
    cut('// ==== TBH Butler: 只存进已解锁的仓库 ====', '// ==== TBH Butler: 按污染度切图 ====') +
    cut('// ==== TBH Butler: 材料先放材料箱 ====', 'var liteOrigDepositPass').replace(/var liteCandBeforeMaterial[\s\S]*?\nfunction liteSweepLog/, 'function liteSweepLog');

// bag / stash：{ 格子: [编号, 物品键, 数量, 锁] }；box：{ 编号: 数量 }；answers：游戏对各物品键的答复
function rig({ bag = {}, stash = {}, box = {}, pages = 1, cap = 5, answers = {}, sweepTakes = () => true, newBuild = true, afterSweep, limits = {}, limitFails = false }) {
    const w = { bag, stash, box, logs: [], moves: [], now: 1e12, sweeps: 0, asked: [] };
    const places = () => {
        const by = {};
        const add = (src, i, s) => (by[s[0]] = by[s[0]] || { uid: s[0], itemKey: s[1], category: s[4] || '', sources: [] }).sources.push({ source: src, index: +i, quantity: s[2], locked: !!s[3] });
        Object.entries(w.bag).forEach(([i, s]) => add('背包', i, s));
        Object.entries(w.stash).forEach(([i, s]) => add('仓库', i, s));
        Object.entries(w.box).forEach(([uid, s]) => add('材料仓库', 0, [uid, s[0], s[1]]));
        return Object.values(by);
    };
    const c = vm.createContext({ console, Number, Date: class extends Date { static now() { return w.now; } }, ptr: x => x,
        g_depositRetryAt: 0, g_depositCount: 0, g_queue: [], g_running: true, g_autoDepositAllItems: true, g_autoDepositUnsynthable: true,
        g_materialStashLastResult: '', MATERIAL_STASH_DEPOSIT_ENABLED: false, MATERIAL_STASH_SOURCE: '材料仓库', MATERIAL_STASH_SLOT_TYPE: 6, g_lastDepositFullLogAt: 0, g_depositCooldownMs: 1,
        g_lastSourceCounts: {}, g_lastDepositAt: 0, g_depositBatchActive: true, g_tradeShipPending: null, g_tradeShipQueued: false, g_synthesisBatchQueued: false,
        g_synthesisCleanupQueued: false, g_pendingSynthesisSignature: null, g_boxOpenInFlight: false, g_currentFullBagClearing: false,
        File: { writeAllText() {} }, dumpMaterialStashDecompile() {}, hasMaterialStash: () => false,
        depositLog: t => w.logs.push(t), emit() {}, chineseError: e => e.message, autoDepositItemLabel: r => String(r.itemKey), autoDepositReason: () => '',
        tbhNewBuild: () => newBuild, tbhName: n => n, isBadPtr: p => !p, isObviouslyInvalidPtr: p => !p, uint64: String,
        classInfo: () => ({ klass: { isNull: () => false } }), findStaticSingleton: () => ({}), resolveMoveResultCallback: () => null,
        liteTradeHoldRow: () => false, liteSynthesisHeldUid: () => false, liteSynthesisBusy: () => false, ensureUpdateHook: () => true,
        liteCandBeforeMaterial: () => true, liteFullCandBeforeMaterial: () => true,
        Memory: { alloc: () => ({ writeS32() {} }) }, verifyManagedMethodShape() {},
        resolveCubeBridgeMethod: r => { if (limitFails && r.methodName === 'cwix') throw new Error('接口没找到'); return { ptr: r.methodName, mi: 0 }; },
        NativeFunction: function (name) { return name === 'mby' ? (key, uid, qty) => { w.asked.push([key, uid, qty]); return answers[key] || 0; } : name === 'cwix' ? key => limits[key] || 5 : () => pages; },
        createNativeMoveRequest: (s, type, index, how) => ({ from: s.index, to: index, qty: s.quantity }),
        scanInventory() {
            c.g_lastPlacedRows = places();
            const used = Object.keys(w.stash).map(Number); let i = 0; while (used.includes(i)) i++;
            c.g_lastSourceCounts = { firstEmptyStashIndex: i < 343 ? i : -1 };
        },
        currentPlacementSources: uid => (places().find(r => r.uid === String(uid)) || { sources: [] }).sources,
        resolveAutoDepositBridge: () => ({ current: true, moveRequest: { fn(m, q) {
            w.moves.push([q.from, q.to, q.qty]);
            const s = w.bag[q.from], t = w.stash[q.to];
            if (!t) { w.stash[q.to] = s; delete w.bag[q.from]; return; }
            if (t[0] !== s[0]) { w.stash[q.to] = s; w.bag[q.from] = t; return; }
            const n = Math.min(q.qty, cap - t[2]); if (n <= 0) return;
            t[2] += n; s[2] -= n; if (!s[2]) delete w.bag[q.from];
        } } }),
        resolveFullBackpackDepositBridge: () => ({ current: true, depositAll: { fn() {
            w.sweeps++;
            Object.entries(w.bag).forEach(([i, s]) => { if (sweepTakes(s)) { w.box[s[0]] = [s[1], (w.box[s[0]] || [0, 0])[1] + s[2]]; delete w.bag[i]; } });
            if (afterSweep) afterSweep(w);
        } } }) });
    vm.runInContext('var g_depositPending=null,g_depositQueued=false,g_depositConsecutiveFailures=0,g_lastDepositResult="",g_lastPlacedRows=[];' + code, c);
    c.liteMaterialStashUnlocked = () => true;
    w.c = c;
    w.deposit = () => { c.scanInventory(); const i = Math.min(...Object.keys(w.bag).map(Number)); c.processAutoDepositQueueItem({ row: c.g_lastPlacedRows.find(r => r.sources.some(p => p.source === '背包' && p.index === i)) }); };
    w.sweep = () => { const r = c.liteMaterialSweepPass(); const q = c.g_queue.shift(); if (q) c.liteProcessMaterialSweep(q); return r; };
    return w;
}
const A = 162003;

test('仓库里有没满的同种：叠上去，不占新格子', () => {
    const w = rig({ bag: { 0: ['a', A, 1] }, stash: { 0: ['x', 341171, 1], 7: ['a', A, 3] } });
    w.deposit();
    assert.equal(w.stash[7][2], 4); assert.deepEqual(Object.keys(w.stash), ['0', '7']); assert.deepEqual(w.bag, {});
    assert.equal(w.c.g_depositPending, null); assert.match(w.logs.at(-1), /第 8 格，叠在原有的上面/);
});
test('连着存 7 个单个的：两格，5 + 2', () => {
    const w = rig({});
    for (let i = 0; i < 7; i++) { w.bag[0] = ['a', A, 1]; w.deposit(); }
    assert.deepEqual(Object.values(w.stash).map(s => s[2]), [5, 2]);
});
test('叠得下就挑最满的；叠不完又有空格就整堆放空格', () => {
    const w = rig({ bag: { 0: ['a', A, 2] }, stash: { 0: ['a', A, 1], 1: ['a', A, 3], 2: ['a', A, 4] } });
    w.deposit(); assert.deepEqual(w.moves, [[0, 1, 2]]);
    const b = rig({ bag: { 0: ['a', A, 4] }, stash: { 0: ['a', A, 3] } });
    b.deposit(); assert.equal(b.stash[1][2], 4); assert.equal(b.stash[0][2], 3);
});
test('仓库没有空格：能叠几个叠几个，剩下的留在背包', () => {
    const stash = {}; for (let i = 0; i < 49; i++) stash[i] = ['x' + i, 341171, 1]; stash[9] = ['a', A, 3];
    const w = rig({ bag: { 0: ['a', A, 4] }, stash });
    w.deposit(); assert.equal(stash[9][2], 5); assert.equal(w.bag[0][2], 2); assert.equal(w.c.g_depositPending, null);
    w.deposit(); assert.equal(w.moves.length, 1); assert.match(w.c.g_lastDepositResult, /都满了/);
});
test('每格能叠几个听游戏的：灵魂石碎片 50 个；问不到按 5 个，只说一次', () => {
    const F = 191101, w = rig({ bag: { 0: ['f', F, 3] }, stash: { 0: ['f', F, 48], 1: ['f', F, 40] }, cap: 50, limits: { [F]: 50 } });
    w.deposit(); assert.deepEqual(w.moves, [[0, 1, 3]]); assert.equal(w.stash[1][2], 43);
    const b = rig({ bag: { 0: ['f', F, 1] }, stash: { 0: ['f', F, 5] }, limitFails: true });
    b.deposit(); assert.equal(b.stash[1][2], 1);
    b.bag[0] = ['f', F, 1]; b.deposit(); assert.equal(b.stash[1][2], 2);
    assert.equal(b.logs.filter(t => /问不到/.test(t)).length, 1);
});
test('编号不同、锁的状态不同、没解锁的页、装备：都不叠', () => {
    for (const stash of [{ 5: ['b', A, 1] }, { 5: ['a', A, 1, true] }, { 60: ['a', A, 1] }]) {
        const w = rig({ bag: { 0: ['a', A, 1] }, stash }); w.deposit(); assert.equal(w.moves[0][1], 0);
    }
    const gear = rig({ bag: { 0: ['g', 341171, 1] }, stash: { 5: ['g', 341171, 1] } }); gear.deposit(); assert.equal(gear.moves[0][1], 0);
});
test('游戏不让叠：不拉黑这件，10 秒后改放空格，30 分钟后再试', () => {
    const w = rig({ bag: { 0: ['a', A, 1] }, stash: { 0: ['a', A, 1] }, cap: 1 });
    w.deposit(); assert.ok(w.c.g_depositPending);
    w.now += 10001; w.c.verifyAutoDepositPending(); assert.equal(w.c.g_depositPending, null); assert.equal(w.c.g_depositQueued, false);
    w.deposit(); assert.equal(w.stash[1][2], 1); assert.deepEqual(w.bag, {});
    w.now += 31 * 60000; w.bag[0] = ['a', A, 1]; w.deposit(); assert.equal(w.moves.at(-1)[1], 0);
});

const S = 190004;
test('放进材料箱的同时又掉了一个同样的：不再当成“不收”', () => {
    const w = rig({ bag: { 0: ['s', S, 1] }, afterSweep: w => { w.bag[1] = ['s', S, 1]; } });
    w.sweep();
    assert.equal(w.box.s[1], 1); assert.equal(w.c.g_liteSweep.await, null); assert.deepEqual(Object.keys(w.c.g_liteSweep.ineligible), []);
    assert.match(w.logs.at(-1), /放入 1 格/);
    w.c.scanInventory(); assert.equal(w.c.liteSweepRow(w.c.g_lastPlacedRows[0]), true);
});
test('没有格子的先问出来，一直存普通仓库；别的照进', () => {
    const w = rig({ bag: { 0: ['a', A, 1], 1: ['s', S, 2] }, answers: { [A]: 2 }, sweepTakes: s => s[1] === S });
    w.sweep();
    assert.equal(w.c.g_liteSweep.ineligible[A], w.c.LITE_FOREVER); assert.ok(Number.isSafeInteger(w.c.LITE_FOREVER)); assert.equal(w.box.s[1], 2); assert.equal(w.c.g_liteSweep.await, null);
    assert.match(w.logs[0], /162003（游戏的材料箱里没有它的格子）/); assert.deepEqual(w.asked, [[A, 'a', 1], [S, 's', 2]]);
    const only = rig({ bag: { 0: ['a', A, 1] }, answers: { [A]: 2 } });
    only.sweep(); assert.equal(only.sweep(), ''); assert.equal(only.logs.length, 1); assert.equal(only.sweeps, 0); assert.equal(only.c.g_liteSweep.backoffUntil, 0);
});
test('放满了、说能放却没进：都只停 30 分钟，不连累别的材料', () => {
    const full = rig({ bag: { 0: ['s', S, 1] }, answers: { [S]: 5 } });
    full.sweep(); assert.equal(full.c.g_liteSweep.ineligible[S], full.now + 30 * 60000);
    const w = rig({ bag: { 0: ['s', S, 1, false, '材料'] }, sweepTakes: () => false });
    w.sweep(); assert.equal(w.c.liteMaterialSweepPass(), '等待材料箱确认');
    w.now += 10001; assert.equal(w.c.liteMaterialSweepPass(), '');
    assert.equal(w.c.g_liteSweep.backoffUntil, 0); w.c.scanInventory();
    assert.equal(w.c.liteSweepRow(w.c.g_lastPlacedRows[0]), false);
    w.now += 30 * 60000 + 1; assert.equal(w.c.liteSweepRow(w.c.g_lastPlacedRows[0]), true);
});
test('旧版游戏问不了：照旧先放再看数量', () => {
    const w = rig({ bag: { 0: ['s', S, 1] }, newBuild: false });
    w.sweep(); assert.deepEqual(w.asked, []); assert.equal(w.box.s[1], 1);
});

test('脚本里不拿 Infinity 当期限：Frida 的 JS 引擎里 Infinity > 1 是假的，会没完没了地重试', () =>
    assert.doesNotMatch(src.replace(/\/\/.*$/gm, ''), /\bInfinity\b/));
