// 运行：node --test test_craft_orb.js
// 专做副武器和丰饶灵魂石。取 tbh_butler.js 里自动制作那一段真代码，配方表照 2026-12-20 从游戏里读到的写，魔方用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 蓝色及以下制作材料先制作成装备');
const end = src.indexOf('// ==== TBH Butler: 服务器错误提示 ====');
assert.ok(start > 0 && end > start);
const LEATHER = 140003, COPPER = 140004;
const SHARD = 191101, EMPTY = 191004;
const RECIPES = [
    { tier: 7, gold: 20000, xp: 'r7', types: { 0: { 142009: 1 }, 8: { 191004: 1, 191101: 5 }, 9: { 191004: 1, 191101: 5 }, 10: { 193002: 8 } } },
    { tier: 5, gold: 5000, xp: 'r5', types: { 0: { 142002: 1 }, 1: { 142001: 1, 142002: 1 }, 2: { 142001: 1 } } },
    { tier: 2, gold: 500, xp: 'r2', types: { 0: { 140004: 1 }, 1: { 140003: 1, 140004: 1 }, 2: { 140002: 1 }, 5: { 140002: 1 } } },
    { tier: 1, gold: 100, xp: 'r1', types: { 0: { 140003: 1 }, 1: { 140003: 1, 140004: 1 }, 2: { 140001: 1 } } },
];

function world(cfg) {
    const w = { rows: [], added: [], logs: [], result: 0, triggered: 0, events: [], selected: '', type: -1, slots: 9 };
    const fn = f => ({ fn: f, mi: 0 });
    const c = vm.createContext({
        w, crafted: [], liteCraftedRemember: u => c.crafted.push(u), rpc: { exports: {} }, emit: (k, p) => w.events.push([k, p]), g_running: true, g_corrosionPending: null, g_lastPlacedRows: null, E_ADD_CUBE_RESULT_NAMES: {}, g_queue: [],
        channelLog: (k, s) => w.logs.push(s), chineseError: e => e.message, scanInventory: () => w.rows,
        automationCycleBusy: () => false, runAutoPass() {}, runAutomationCyclePass: () => 1, startLoop() {}, liteSynthesisBusy: () => false,
        sameNativePointer: (a, b) => a === b,
        resolveSynthesisBridge: () => ({ current: true, busy: fn(() => 0), reset: fn(() => { w.added = []; }),
            selectSpecificRecipe: fn(xp => { const changed = w.selected !== xp; w.selected = xp; return changed ? 1 : 0; }), triggerRecipe: fn(() => { w.triggered++; }) }),
    });
    vm.runInContext(src.slice(start, end), c);
    vm.runInContext(`liteCraftCube = () => ({ setType: { fn: t => { w.type = t; } }, getType: { fn: () => w.type },
        addOne: { fn: (slot, index) => { const r = typeof w.result === 'function' ? w.result(slot) : w.result;
            if (!r && w.added.length < w.slots) w.added.push([slot, index]); return r; } } });
        readCubeSlotUids = () => w.added.map((a, i) => 's' + i);
        liteCraftStatic = () => w.selected;`, c);
    c.startLoop(JSON.stringify(cfg));
    c.g_liteCraft.recipes = RECIPES;
    w.c = c;
    w.have = (...list) => { w.rows = list.map(([key, source, index, quantity], i) =>
        ({ uid: 'u' + i, itemKey: key, sources: [{ source, index, quantity }] })); };
    w.plan = () => { const p = c.liteCraftPlan(w.rows); return p && [p.tier, p.type]; };
    return w;
}
const ON = { liteCraft: true, liteCraftOrb: true };

test('皮革和铜块都有：排在别的制作前面', () => {
    const w = world(ON);
    w.have([142001, '背包', 0, 3], [LEATHER, '背包', 1, 2], [COPPER, '仓库', 2, 2]);
    assert.deepEqual([...w.plan()], [2, 1]);
});

test('只有其中一种：留着，不拿去做主武器；别的材料照常做', () => {
    for (const key of [LEATHER, COPPER]) {
        const w = world(ON);
        w.have([key, '背包', 0, 50]);
        assert.equal(w.plan(), null);
        w.have([key, '背包', 0, 50], [140002, '背包', 1, 1]);
        assert.deepEqual([...w.plan()], [2, 5]);   // 石头默认做鞋子
    }
});

test('只开专做：别的材料不动；只开原来的：和以前一样', () => {
    const only = world({ liteCraftOrb: true });
    only.have([142001, '背包', 0, 3]);
    assert.equal(only.plan(), null);
    only.have([LEATHER, '背包', 0, 1], [COPPER, '背包', 1, 1]);
    assert.deepEqual([...only.plan()], [2, 1]);
    const old = world({ liteCraft: true });
    old.have([LEATHER, '背包', 0, 1], [COPPER, '背包', 1, 1]);
    assert.deepEqual([...old.plan()], [2, 0]);
    const off = world({});
    off.have([LEATHER, '背包', 0, 1], [COPPER, '背包', 1, 1]);
    assert.equal(off.plan(), null);
});

test('材料箱：传物品编号；背包里有就先用背包的', () => {
    const w = world(ON);
    w.have([LEATHER, '材料仓库', 7, 5], [COPPER, '材料仓库', 8, 5], [COPPER, '背包', 3, 1]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.deepEqual(w.added.map(a => [...a]), [[6, LEATHER], [1, 3]]);
    assert.deepEqual([w.selected, w.type, w.triggered], ['r2', 1, 1]);
    assert.ok(w.logs.at(-1).includes('Lv.10~20 副武器（皮革×1、铜块×1'));
});

test('矿石、锭在材料箱里也做；背包里有就先用背包的；品级超过上限的不动', () => {
    const w = world(ON);
    w.have([142001, '材料仓库', 85, 5]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.deepEqual(w.added.map(a => [...a]), [[6, 142001]]);
    assert.deepEqual([w.selected, w.type, w.triggered], ['r5', 2, 1]);
    const b = world(ON);
    b.have([142001, '材料仓库', 85, 5], [142001, '背包', 3, 1]);
    b.c.liteProcessCraft(b.c.liteCraftPlan(b.rows));
    assert.deepEqual(b.added.map(a => [...a]), [[1, 3]]);
    b.have([145001, '材料仓库', 91, 3]);
    assert.equal(b.plan(), null);
});

test('材料箱放不进矿石：30 分钟内只用背包和仓库的，之后再试', () => {
    const w = world(ON);
    w.result = slot => slot === 6 ? 14 : 0;
    w.have([142001, '材料仓库', 85, 5]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.equal(w.triggered, 0);
    assert.equal(w.plan(), null);
    assert.match(w.logs.at(-1), /142001放不进魔方.*30 分钟内/);
    w.c.g_liteCraft.noStashUntil = Date.now() - 1;
    assert.deepEqual([...w.plan()], [5, 2]);
});

test('材料箱放不进：先只用背包和仓库，不耽误这一档', () => {
    const w = world(ON);
    w.result = slot => slot === 6 ? 3 : 0;
    w.have([LEATHER, '材料仓库', 7, 5], [COPPER, '背包', 3, 1]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.equal(w.triggered, 0);
    assert.equal(w.plan(), null);
    w.have([LEATHER, '仓库', 7, 5], [COPPER, '背包', 3, 1]);
    assert.deepEqual([...w.plan()], [2, 1]);
});

test('锁住的材料不用', () => {
    const w = world(ON);
    w.have([LEATHER, '背包', 0, 1], [COPPER, '背包', 1, 1]);
    w.rows[0].locked = true;
    assert.equal(w.plan(), null);
});

const STONE = { liteCraftStone: 3 };

test('丰饶灵魂石：材料箱里的按物品编号放，选第 8 类，不选镀金', () => {
    const w = world(STONE);
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 7]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.deepEqual(w.added.map(a => [...a]), [[6, EMPTY], ...Array(5).fill([6, SHARD])]);
    assert.deepEqual([w.selected, w.type, w.triggered], ['r7', 8, 1]);
    assert.ok(w.logs.at(-1).includes('丰饶灵魂石 - 折磨（空灵魂石×1、灵魂石碎片×5，20000 金币）'));
});

test('丰饶灵魂石：每格只放 1 个，没放齐就清空、不提交', () => {
    const w = world(STONE);
    w.slots = 2;   // 以前只调一次，5 个碎片只进去 1 个，游戏也回“成功”
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 7]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.deepEqual([w.triggered, w.added.length, w.c.g_liteCraft.pending], [0, 0, null]);
    assert.ok(w.logs.at(-1).includes('要 6 个，放进 2 个'));
});

test('魔方已经停在这个配方上：照样能做', () => {
    const w = world(STONE);
    w.selected = 'r7';
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 7]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    assert.equal(w.triggered, 1);
});

test('丰饶灵魂石：碎片不够、没开、难度不对、锁住都不做', () => {
    const w = world(STONE);
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 4]);
    assert.equal(w.plan(), null);
    w.have([191003, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 50]);
    assert.equal(w.plan(), null);
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 50]);
    assert.deepEqual([...w.plan()], [7, 8]);
    w.rows[1].locked = true;
    assert.equal(w.plan(), null);
    for (const cfg of [ON, { ...ON, liteCraftStone: -1 }]) {
        const off = world(cfg);
        off.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 50]);
        assert.equal(off.plan(), null);
    }
});

test('游戏改了配方：不做', () => {
    const w = world(STONE);
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 50], [190004, '材料仓库', 5, 50]);
    w.c.g_liteCraft.recipes = [{ tier: 7, gold: 1, xp: 'r7', types: { 8: { 190004: 1, 191101: 5 } } }];
    assert.equal(w.plan(), null);
});

test('做完：叠进原来那一堆也数得出来；同时掉的别的东西不算', () => {
    const w = world(STONE);
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 7], [191204, '材料仓库', 5, 2]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    w.c.g_liteCraft.pending.at -= 5000;
    w.have([EMPTY, '材料仓库', 3, 11], [SHARD, '材料仓库', 4, 2], [191204, '材料仓库', 5, 3], [190004, '背包', 0, 1]);
    w.c.liteCraftPass();
    assert.equal(w.c.g_liteCraft.count, 1);
    assert.deepEqual(w.events.map(([k, p]) => [k, p.made.map(m => [m.itemKey, m.count])]), [['lite_craft_done', [[191204, 1]]]]);
});

test('没扣材料：30 分钟内不再试，不影响别的制作', () => {
    const w = world({ ...STONE, ...ON });
    w.have([EMPTY, '材料仓库', 3, 12], [SHARD, '材料仓库', 4, 7], [142001, '背包', 0, 3]);
    w.c.liteProcessCraft(w.c.liteCraftPlan(w.rows));
    w.c.g_liteCraft.pending.at -= 9000;
    w.c.liteCraftPass();
    assert.equal(w.c.g_liteCraft.count, 0);
    assert.ok(w.logs.at(-1).includes('30 分钟内不再试'));
    assert.deepEqual([...w.plan()], [5, 2]);
});

test('数量统计：同一种东西不管放哪都加起来', () => {
    const w = world(STONE);
    w.have([SHARD, '材料仓库', 4, 7], [SHARD, '背包', 1, 2]);
    w.c.g_lastPlacedRows = w.rows;
    assert.deepEqual(JSON.parse(w.c.rpc.exports.liteitemcounts()), { [SHARD]: 9 });
});
