// 运行：node --test test_fill_materials.js
// 取 tbh_butler.js 的真代码，假魔方照游戏程序里 Cube.jmk 的行为写：同一叠可重复放，放满数量后再放会整叠移出并返回 22；
// 材料箱（来源 6）按物品编号取，给格子序号取不到。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8').replace(/\r\n/g, '\n');
const fn = n => { const i = src.indexOf('\nfunction ' + n + '('); assert.ok(i > 0, n); return src.slice(i, src.indexOf('\n}\n', i) + 3); };
const section = src.slice(src.indexOf('// ==== TBH Butler: 自己挑材料合成 ===='), src.indexOf('// ==== TBH Butler: 魔方少动手 ===='));
const PLACE = { 背包: 1, 仓库: 2, 材料仓库: 6 };

// 物品：[编号, uid, 来源, 位置, 数量, 品级]
function world(stock, opt = {}) {
    const w = { slots: [], logs: [], adds: 0 };
    const rows = () => stock.map(([itemKey, uid, source, index, quantity, g = 5]) => ({
        itemKey, uid, gradeValue: g, grade: '至宝', categoryKey: 'material', category: '材料', level: 0, placed: true, synthable: true,
        sources: [{ source, index, quantity }] }));
    const real = opt.realStock || stock;
    const at = (type, idx) => real.find(s => PLACE[s[2]] === type && (type === 6 ? s[0] : s[3]) === idx);
    const bridge = {
        current: true, getSlotList: {}, getSlotUid: {}, reset: { fn() { w.slots = []; } },
        getSlotItem: { fn: (t, i) => at(t, i) || null }, getItemUid: { fn: r => r[1] },
        addSlot: { fn(t, i) {
            w.adds++;
            const s = at(t, i); if (!s) return 14;
            if (opt.refuse && opt.refuse === s[0]) return 20;
            const same = w.slots.filter(x => x.t === t && x.i === i).length;
            if (same > 0 && same >= s[4]) { w.slots = w.slots.filter(x => !(x.t === t && x.i === i)); return 22; }
            w.slots.push({ t, i, uid: s[1] }); return 0;
        } },
    };
    const c = vm.createContext({
        g_threshold: 9, g_categories: { material: true }, g_maxGrades: { material: 8 }, g_autoCorrosionEnabled: false, g_sameLevelSynthesis: true,
        g_synthesisIgnoreItemIdSet: opt.keep || {}, g_tradeShipQueuedUids: {}, recentlyConsumedUid: () => false, scanInventory: rows,
        boxRecoveryBackpackRow: r => r.sources.some(s => s.source === '背包'), isBadPtr: p => !p, nativeU64Text: String, chineseError: e => e.message,
        g_liteTrade: { protect: true }, marketPriceIsFresh: () => !opt.noPrice,
        readCubeSlotUids: () => w.slots.map(s => s.uid), E_ADD_CUBE_RESULT_NAMES: { 14: '物品无效', 20: '低阶合成受限' }, log: s => w.logs.push(s),
        liteSameLevel: (level, batch) => level === batch.level, tryNativeSynthesisAutoFill(b, item) { item.autoFillFailure = '物品已加入合成忽略列表'; b.reset.fn(); return !!opt.gameFills; },
    });
    vm.runInContext(['synthesisGradeIdentity', 'synthesisUnitsForRow', 'materialStackQuantity', 'synthesisSources', 'verifyCubeSlotUids', 'synthesisMinimumGrade',
        'synthesisGradeRejection', 'synthesisLevelMatchesRecipe', 'synthesisAutoFillRowRejection'].map(fn).join('') + section, c);
    w.run = (over = {}) => {
        w.item = { recipeTierIndex: 0 };
        const batch = Object.assign({ key: 'm', categoryKey: 'material', grade: '至宝', gradeIdentity: 'value:5', level: 0, recipeTier: 9, recipeTiers: [9, 8, 7, 6, 5, 4, 3, 2, 1], candidates: rows().map(r => ({ uid: r.uid })) }, over);
        return w.ok = c.tryNativeSynthesisAutoFill(bridge, w.item, batch);
    };
    return w;
}
const keysOf = w => w.item.selectedItems.map(x => x.itemKey);

test('跳过要卖的，从背包、仓库、材料箱凑满 9 个，先用多的', () => {
    const w = world([[1, 'a', '背包', 0, 5], [2, 'b', '仓库', 3, 2], [3, 'c', '材料仓库', 83, 6], [4, 'd', '背包', 1, 5]], { keep: { 1: true } });
    assert.equal(w.run(), true);
    assert.deepEqual(keysOf(w), [3, 3, 3, 3, 3, 3, 4, 4, 4]);
    assert.equal(w.slots.length, 9);
    assert.ok(w.slots.some(s => s.t === 6 && s.i === 3) && !w.slots.some(s => s.uid === 'a'));
    assert.match(w.logs.at(-1), /材料箱 6、背包 3/);
});

test('数量刚好 9 个：不会多放一次把整叠移出', () => {
    const w = world([[3, 'c', '材料仓库', 0, 4], [4, 'd', '仓库', 1, 5]]);
    assert.equal(w.run(), true); assert.equal(w.adds, 9); assert.equal(w.slots.length, 9);
});

test('不卖的不够 9 个：一个都不放', () => {
    const w = world([[1, 'a', '背包', 0, 9], [2, 'b', '仓库', 3, 8]], { keep: { 1: true } });
    assert.equal(w.run(), false); assert.equal(w.adds, 0); assert.match(w.item.autoFillFailure, /8\/9/);
    assert.equal(w.item.recipeTierIndex, 8);   // 不再换档空试
});

test('游戏拒收的那种跳过，用别的补齐；补不齐就清空', () => {
    const stock = [[3, 'c', '材料仓库', 0, 10], [4, 'd', '仓库', 1, 9]];
    const w = world(stock, { refuse: 3 });
    assert.equal(w.run(), true); assert.deepEqual([...new Set(keysOf(w))], [4]); assert.equal(w.adds, 10);
    const bad = world(stock.slice(0, 1), { refuse: 3 });
    assert.equal(bad.run(), false); assert.deepEqual(bad.slots, []); assert.match(bad.item.autoFillFailure, /低阶合成受限/);
});

test('数量比记录的少：整批作废并清空，不提交', () => {
    const w = world([[3, 'c', '仓库', 0, 9]], { realStock: [[3, 'c', '仓库', 0, 4]] });
    assert.equal(w.run(), false); assert.deepEqual(w.slots, []); assert.ok(!w.item.autoFillAccepted);
});

test('位置上换成了别的物品：不放它', () => {
    const w = world([[3, 'c', '仓库', 0, 9]], { realStock: [[3, 'x', '仓库', 0, 9]] });
    assert.equal(w.run(), false); assert.equal(w.adds, 0);
});

test('不混品级；满包清理时只用背包里的；游戏填得成或不是材料就不插手', () => {
    const mix = world([[3, 'c', '仓库', 0, 8], [4, 'd', '仓库', 1, 8, 4]]);
    assert.equal(mix.run(), false); assert.equal(mix.adds, 0);
    const bag = world([[3, 'c', '材料仓库', 0, 9], [4, 'd', '背包', 1, 9]]);
    assert.equal(bag.run({ backpackSpaceRecovery: true }), true); assert.deepEqual([...new Set(keysOf(bag))], [4]);
    const game = world([[3, 'c', '仓库', 0, 9]], { gameFills: true });
    assert.equal(game.run(), true); assert.equal(game.adds, 0);
    const gear = world([[3, 'c', '仓库', 0, 9]]);
    assert.equal(gear.run({ categoryKey: 'equipment' }), false); assert.equal(gear.adds, 0);
});

test('没有新价格：分不出哪些要卖，不自己挑', () => {
    const w = world([[3, 'c', '仓库', 0, 9]], { noPrice: true });
    assert.equal(w.run(), false); assert.equal(w.adds, 0); assert.equal(w.item.recipeTierIndex, 8); assert.match(w.item.autoFillFailure, /价格/);
});

test('同一种材料分放两处：各按各的数量放', () => {
    const w = world([[3, 'c', '背包', 0, 4], [3, 'e', '材料仓库', 0, 5]]);
    assert.equal(w.run(), true); assert.equal(w.adds, 9);
    assert.equal(w.slots.filter(s => s.t === 6).length, 5);
});
