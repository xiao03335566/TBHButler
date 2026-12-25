// 运行：node --test test_tier_unlock.js
// 取 tbh_butler.js 里的真代码：魔方等级不够时用低的档；切不过去只跳过这一组，不停掉合成。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8').replace(/\r\n/g, '\n');
const fn = n => { const at = src.indexOf('\nfunction ' + n + '('); assert.ok(at > 0, n); return src.slice(at, src.indexOf('\n}\n', at) + 3); };
const cut = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i > 0 && j > i, a); return src.slice(i, j); };
const top = cut('// ==== TBH Butler: 80 和 90 级一起合成 ====', '// ==== TBH Butler: 改了腐蚀设置马上重新检查 ====');
const section = cut('// ==== TBH Butler: 合成只用魔方已解锁的档 ====', '// ==== TBH Butler: 蓝色及以下制作材料先制作成装备');
const bands = cut('var CURRENT_SYNTHESIS_LEVEL_BANDS', 'function synthesisBridgeProfile');

// level：脚本读到的魔方等级（0 = 读不到）；real：游戏真正认的等级；broken：等级够也切不过去的档
function world(level, { real = level, broken = [], sameLevel = false } = {}) {
    const w = { logs: [], tried: [], filled: [], active: 0 };
    const models = Array.from({ length: 9 }, (_, i) => ({ tier: i + 1 }));
    const bridge = {
        current: true, reset: { fn() {} }, selectRecipe: { fn() {} }, selectSynthesisType: { fn() {} },
        selectSpecificRecipe: { fn(m) { w.tried.push(m.tier); if ((m.tier - 1) * 10 <= real && !broken.includes(m.tier)) w.active = m; } },
    };
    const c = vm.createContext({
        SYNTHESIS_BRIDGE_CURRENT: 1, synthesisBridgeProfile: () => 1, g_threshold: 9, g_categories: null, g_maxGrades: {}, g_sameLevelSynthesis: sameLevel,
        recentlyConsumedUid: () => false, g_tradeShipQueuedUids: {}, g_synthesisIgnoreItemIdSet: {}, runtimeSynthesisRejection: () => null, g_autoCorrosionEnabled: false,
        startLoop() {}, corrosionCandidate() {}, g_lastEquippedUids: { w: true }, g_lastRuntimeItemInfoByUid: { w: { level: 60 } },
        g_queue: [], g_synthesisAutoFillRejectedGroups: {}, g_pendingSynthesisSignature: '', g_runCount: 1, g_synthesisBatchQueued: true, g_bossStageQueued: false, g_bossState: '',
        boxInventoryMutationActive: () => false, sharedGameActionWaiting: () => false, clearPendingSynthesis() {}, emit() {}, log: s => w.logs.push(s),
        resolveSynthesisBridge: () => bridge, verifyCubeSlotUids() {}, validateCubeSynthesisSelection() {}, synthesisTypeFromCategory: () => 1, chineseError: e => e.message,
        currentSynthesisRecipeModel: (b, tier) => models[tier - 1], runtimeClassFields: () => ({ fields: { bikk: 0 } }), tbhName: n => n, sameNativePointer: (a, b) => a === b,
        il2cpp: { methodGetClass() {}, classGetStaticFieldData: () => ({ add: () => ({ readPointer: () => w.active }) }) },
        tryNativeSynthesisAutoFill(b, item, batch) { w.filled.push(batch.recipeTier); item.autoFillFailure = '没填满'; return false; },
    });
    vm.runInContext(['groupRows', 'synthesisUnitsForRow', 'materialStackQuantity', 'synthesisGradeIdentity', 'synthesisGradeSummary', 'synthesisBatchFromGroup', 'synthesisRecipeTierForLevel',
        'synthesisMinimumGrade', 'synthesisGradeRejection', 'selectSynthesisRecipeTier', 'queueNextNativeAutoFillTier', 'finishRecoverableSynthesisBatch', 'processNativeSynthesisQueueItem']
        .map(fn).join('') + bands + top, c);
    const fill = c.tryNativeSynthesisAutoFill;
    vm.runInContext(section, c);
    c.liteCubeLevel = () => level;
    c.liteTierNeeds = () => Object.fromEntries(models.map(m => [m.tier, (m.tier - 1) * 10]));
    w.c = c; w.fill = fill;
    w.groups = rows => [...c.groupRows(rows, {})];
    w.run = rows => {
        const g = w.groups(rows)[0];
        w.batch = c.synthesisBatchFromGroup(g);
        w.batch.manualFallbackAllowed = false;
        c.g_queue.push({ action: 'synthesisBatch', batch: w.batch, at: Date.now() });
        for (let i = 0; i < 30 && c.g_queue.length; i++) c.processNativeSynthesisQueueItem(c.g_queue.shift());
        assert.equal(c.g_queue.length, 0);
        return w;
    };
    return w;
}
let id = 0;
const make = (n, level, categoryKey) => Array.from({ length: n }, () => ({ uid: 'u' + ++id, itemKey: 300000 + id, categoryKey, category: '物品', level,
    gradeValue: 1, grade: '罕见', placed: true, synthable: true, sources: [{ source: '仓库', index: id, quantity: 1 }] }));
const mats = (n = 28) => make(n, 0, 'material'), gear = (n, level) => make(n, level, 'equipment');

test('截图里的情况：魔方 45 级合材料，从第 5 档试起，第 9 档碰都不碰', () => {
    const w = world(45).run(mats());
    assert.deepEqual(w.tried, [5, 4, 3, 2, 1]);
    assert.deepEqual(w.filled, [5, 4, 3, 2, 1]);
});

test('魔方 80 级以上：和以前一样从第 9 档试起', () => {
    assert.deepEqual(world(80).run(mats()).tried, [9, 8, 7, 6, 5, 4, 3, 2, 1]);
    assert.equal(world(79).run(mats()).tried[0], 8);
});

test('读不到魔方等级：被拒绝就当场往下换，记住后不再试，也不报错', () => {
    const w = world(0, { real: 45 }).run(mats());
    assert.deepEqual(w.filled, [5, 4, 3, 2, 1]);
    assert.deepEqual([...w.groups(mats())[0].recipeTiers], [5, 4, 3, 2, 1]);
});

test('等级够却切不过去：不降档，只跳过这一组 10 分钟', () => {
    const w = world(100, { broken: [9] }).run(mats());
    assert.deepEqual(w.filled, []);
    const blocked = w.c.g_synthesisAutoFillRejectedGroups[w.batch.key];
    assert.ok(blocked.retryAt > Date.now() + 9 * 60000);
    assert.equal(w.c.g_synthesisBatchQueued, false);
});

test('试到一半有一档切不过去：同样只跳过，不停合成', () => {
    const w = world(100, { broken: [7] }).run(mats());
    assert.deepEqual(w.filled, [9, 8]);
    assert.ok(w.c.g_synthesisAutoFillRejectedGroups[w.batch.key]);
});

test('装备：放不进已解锁档的不拿去凑，不拖住同组的低等级', () => {
    const [g, ...rest] = world(45).groups([...gear(2, 80), ...gear(9, 30)]);
    assert.deepEqual([g.count, g.ready, g.recipeTier, rest.length], [9, true, 3, 0]);
    assert.deepEqual(world(45).groups(gear(9, 80)), []);
});

test('装备：同样装得下的低一档已解锁就用低一档', () => {
    assert.equal(world(50, { sameLevel: true }).groups(gear(9, 65))[0].recipeTier, 6);
    assert.equal(world(60, { sameLevel: true }).groups(gear(9, 65))[0].recipeTier, 7);
});

test('别的错误照旧抛出去', () => {
    const w = world(100);
    w.c.synthesisTypeFromCategory = () => -1;
    assert.throws(() => w.run(mats()), /未知合成类别/);
});
