// 运行：node --test test_top_and_crafted.js
// 取 tbh_butler.js 里的真代码：80 和 90 级一起合成；自己做的低级装备也腐蚀，值钱的留下。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 80 和 90 级一起合成 ====');
const section = src.slice(start, src.indexOf('// ==== TBH Butler: 改了腐蚀设置马上重新检查 ====', start));
assert.ok(start > 0);
const fn = n => { const at = src.indexOf('\nfunction ' + n + '('); assert.ok(at > 0, n); return src.slice(at, src.indexOf('\n}\n', at) + 3); };
const bands = src.slice(src.indexOf('var CURRENT_SYNTHESIS_LEVEL_BANDS'), src.indexOf('function synthesisBridgeProfile'));

function world(cubeLevel = 100) {
    const c = vm.createContext({
        SYNTHESIS_BRIDGE_CURRENT: 1, synthesisBridgeProfile: () => 1, g_threshold: 9, g_categories: null, g_maxGrades: {}, g_sameLevelSynthesis: true,
        recentlyConsumedUid: () => false, g_tradeShipQueuedUids: {}, g_synthesisIgnoreItemIdSet: {}, g_synthesisIgnoreItemIds: [], runtimeSynthesisRejection: () => null,
        g_autoCorrosionEnabled: false, g_corrosionMaxGrade: 0, startLoop: () => '已启动', tryNativeSynthesisAutoFill: () => 'game',
        g_corrosionCategoryRules: { equipment: { enabled: true, maxGrade: 2 } }, g_corrosionProtectedCategories: {}, g_corrosionProtectedGrades: {},
        g_corrosionProtectPriceCny: 0, corrosionProtectedItemKey: () => false, corrosionUidRejected: () => false, g_recentlyConsumedUids: {}, g_corrosionIncludeStash: true,
        g_liteTrade: { values: {} }, fresh: true, g_tradeShipMinPriceCny: 0.24, g_lastEquippedUids: { w1: true, w2: true },
        g_lastRuntimeItemInfoByUid: { w1: { level: 90 }, w2: { level: 10 } },
    });
    c.marketPriceIsFresh = () => c.fresh;
    vm.runInContext(['groupRows', 'synthesisUnitsForRow', 'synthesisGradeIdentity', 'synthesisGradeSummary', 'synthesisBatchFromGroup', 'synthesisRecipeTierForLevel', 'synthesisMinimumGrade', 'synthesisGradeRejection',
        'corrosionCategoryForRow', 'corrosionCandidate'].map(fn).join('') + bands + section, c);
    c.liteCubeLevel = () => cubeLevel;
    return c;
}
let id = 0;
const gear = (n, level, grade = 3, categoryKey = 'equipment') => Array.from({ length: n }, () => ({ uid: 'u' + ++id, itemKey: 300000 + id, categoryKey, category: '装备',
    level, gradeValue: grade, grade: '传奇', placed: true, synthable: true, sources: [{ source: '仓库' }] }));
const groups = (c, rows) => [...c.groupRows(rows, {})].map(g => [g.levelKey, g.count, g.ready, g.recipeTier]);

const picks = (c, rows) => [...c.synthesisBatchFromGroup(c.groupRows(rows, {})[0]).uids].map(u => rows.find(r => r.uid === u).level);
const mix = (n90, n80) => [...Array(n90).fill(90), ...Array(n80).fill(80)];

test('90 级有 5~8 件：只用刚好 5 件配 4 件 80 级；80 级不够 4 件才多用 90 级', () => {
    const c = world();
    assert.deepEqual(groups(c, [...gear(4, 80), ...gear(5, 90)]), [['80+', 9, true, 9]]);
    assert.deepEqual(picks(c, [...gear(4, 80), ...gear(5, 90)]), mix(5, 4));
    assert.deepEqual(picks(c, [...gear(12, 80), ...gear(8, 90)]), mix(5, 4));
    assert.deepEqual(picks(c, [...gear(1, 80), ...gear(8, 90)]), mix(8, 1));
});

test('90 级不到 5 件不混；够 9 件单独合；80 级够 9 件单独合，也用 80~90 那一档', () => {
    assert.deepEqual(groups(world(), [...gear(6, 80), ...gear(4, 90)]).some(g => g[2]), false);
    assert.deepEqual(groups(world(), [...gear(9, 90), ...gear(3, 80)]), [['90', 9, true, 9], ['80', 3, false, 9]]);
    assert.deepEqual(groups(world(), [...gear(9, 80), ...gear(4, 90)]), [['80', 9, true, 9], ['90', 4, false, 9]]);
});

test('混合批次不用游戏的自动填充，别的照用', () => {
    const c = world(), item = {};
    assert.equal(c.tryNativeSynthesisAutoFill({}, item, { levelKey: '80+' }), false);
    assert.ok(item.autoFillFailure);
    assert.equal(c.tryNativeSynthesisAutoFill({}, {}, { levelKey: '90' }), 'game');
});

test('品级不同、类别不同、80 级以下的不混', () => {
    const c = world();
    assert.equal(groups(c, [...gear(5, 80, 3), ...gear(5, 90, 4)]).some(g => g[2]), false);
    assert.equal(groups(c, [...gear(5, 80), ...gear(5, 90, 3, 'accessory')]).some(g => g[2]), false);
    assert.equal(groups(c, [...gear(5, 65), ...gear(5, 90)]).some(g => g[2]), false);
});

test('魔方不到 80 级：不混，80 级照旧用原来那一档', () => {
    assert.deepEqual(groups(world(70), [...gear(4, 80), ...gear(5, 90)]).map(g => g[0]).sort(), ['80', '90']);
    assert.deepEqual(groups(world(70), gear(9, 80)), [['80', 9, true, 8]]);
});

test('选“只合同等级”：80 和 90 不混', () => {
    const c = world();
    c.startLoop(JSON.stringify({ crossLevelSynthesis: false }));
    assert.deepEqual(groups(c, [...gear(4, 80), ...gear(5, 90)]).map(g => g[0]).sort(), ['80', '90']);
});

test('65 级传奇以上：装备、首饰都不合成；低品级照原版合', () => {
    for (const kind of ['equipment', 'accessory']) for (const g of [3, 6, 8]) assert.deepEqual(groups(world(), gear(9, 65, g, kind)), []);
    assert.deepEqual(groups(world(), gear(9, 65, 2)), [['65', 9, true, 7]]);
    const any = world(); any.g_sameLevelSynthesis = false;   // 不限等级时也不拿去凑
    assert.deepEqual(groups(any, [...gear(3, 65), ...gear(6, 90)]).map(g => [g[1], g[2]]), [[6, false]]);
});

test('自己最高才穿 65 级：65 级照常合；读不到身上装备：不合', () => {
    const low = world(); low.g_lastRuntimeItemInfoByUid.w1.level = 65;
    assert.deepEqual(groups(low, gear(9, 65)), [['65', 9, true, 7]]);
    const unknown = world(); unknown.g_lastEquippedUids = {};
    assert.deepEqual(groups(unknown, gear(9, 65)), []);
});

test('核对等级：混合批次只认 80~90，单一等级批次必须一样', () => {
    const c = world();
    assert.deepEqual([80, 90, 65, 0].map(l => c.liteSameLevel(l, { levelKey: '80+', level: 90 })), [true, true, false, false]);
    assert.deepEqual([80, 90].map(l => c.liteSameLevel(l, { levelKey: '90', level: 90 })), [false, true]);
});

// ---- 腐蚀 ----
const JUNK = { uid: 'c1', itemKey: 503091, categoryKey: 'equipment', gradeValue: 3, level: 40, locked: false, runtimeInfo: true, placed: true, sources: [{ source: '仓库' }] };
function corrode(change = {}, tune = () => {}, cfg = {}) {
    const c = world();
    c.g_liteTrade.values = { 503091: 0.21 };
    c.startLoop(JSON.stringify(Object.assign({ liteCorrodeCrafted: true, liteCorrodeCraftedMaxGrade: 4, liteCraftedUids: ['c1'] }, cfg)));
    tune(c);
    const yes = c.corrosionCandidate(Object.assign({}, JUNK, change));
    assert.equal(c.g_corrosionCategoryRules.equipment.maxGrade, 2);   // 临时放宽的上限要还回去
    return yes;
}

test('自己做的低级传奇、不朽，市场上只值地板价：腐蚀', () => {
    assert.equal(corrode(), true);
    assert.equal(corrode({ gradeValue: 4 }), true);
});

test('有价值或拿不准的都留着', () => {
    assert.equal(corrode({ uid: 'drop' }), false, '不是自己做的');
    assert.equal(corrode({ gradeValue: 5 }), false, '至宝');
    assert.equal(corrode({ locked: true }), false, '上锁');
    assert.equal(corrode({ locked: undefined }), false, '不知道锁没锁');
    assert.equal(corrode({ equipped: true }), false, '穿着');
    assert.equal(corrode({ level: 80 }), false, '等级不低');
    assert.equal(corrode({}, c => { c.g_lastRuntimeItemInfoByUid.w1.level = 50; }), false, '自己还在低等级');
    assert.equal(corrode({}, c => { c.g_lastEquippedUids = {}; }), false, '读不到身上装备');
    assert.equal(corrode({}, c => { c.g_liteTrade.values[503091] = 0.72; }), false, '市场价够');
    assert.equal(corrode({}, c => { c.g_liteTrade.values = {}; }), false, '查不到价');
    assert.equal(corrode({}, c => { c.fresh = false; }), false, '价格过期');
    assert.equal(corrode({}, c => { c.g_synthesisIgnoreItemIds = [503091]; }), false, '忽略列表');
    assert.equal(corrode({}, c => { c.g_corrosionCategoryRules.equipment.enabled = false; }), false, '装备腐蚀没开');
    assert.equal(corrode({}, () => {}, { liteCorrodeCrafted: false }), false, '开关关着');
});

test('原来品级上限以内的照旧腐蚀，不受新规则影响', () => {
    assert.equal(corrode({ uid: 'drop', gradeValue: 2, level: 90 }), true);
});
