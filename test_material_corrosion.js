// 运行：node --test test_material_corrosion.js
// 取 tbh_butler.js 的真代码，假游戏照真实行为：背包、仓库按第几格取，材料箱（来源 6）按物品编号取，给第几格取不到。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8').replace(/\r\n/g, '\n');
const fn = n => { const i = src.indexOf('\nfunction ' + n + '('); assert.ok(i > 0, n); return src.slice(i, src.indexOf('\n}\n', i) + 3); };

function world(row, held) {
    const w = { asked: [], added: [], refused: [], logs: [], triggered: 0, pending: null };
    const cube = {
        current: true, reset: { fn() {} }, triggerRecipe: { fn() { w.triggered++; } },
        getSlotItem: { fn(type, at) { w.asked.push([type, at]); return held[type + '#' + at] || null; } },
        getItemUid: { fn: item => item }, getItemTier: { fn: () => 1 },
        addSlot: { fn(type, at) { w.added.push([type, at]); return held[type + '#' + at] ? 0 : 14; } },
    };
    const c = vm.createContext({
        Date, Object, Number, String, Math, Uint8Array, Process: { id: 1 }, Memory: { alloc: () => ({ writeByteArray() {} }) },
        g_running: true, g_autoCorrosionEnabled: true, g_corrosionPending: null, g_corrosionQueued: true, g_corrosionIncludeStash: true,
        g_synthesisBatchQueued: false, g_synthesisCleanupQueued: false, g_pendingSynthesisSignature: null, g_queue: [], g_corrosionLastResult: '',
        g_lastPlacedRows: [row], scanInventory() {}, corrosionCandidate: () => true, boxInventoryMutationActive: () => false,
        resolveCorrosionBridge: () => ({ cube, busy: { fn: () => w.triggered > 0 } }), selectHeadlessCubeRecipe() {}, verifyCubeSlotUids() {},
        readCorrosionPollution: () => 900, corrosionLog: s => w.logs.push(s), emit() {}, isBadPtr: p => !p,
        liteCorrosionRefused: (r, why) => w.refused.push(why),
    });
    vm.runInContext(['synthesisSources', 'nativeU64Text', 'resolveRuntimeSynthesisCandidate', 'processCorrosionBatch'].map(fn).join(''), c);
    c.processCorrosionBatch({ items: [row] });
    return w;
}
const row = (source, index) => ({ uid: '77', itemKey: 113002, sources: [{ source, index, quantity: 4 }] });

test('材料箱里的：按物品编号取和放，能提交', () => {
    const w = world(row('材料仓库', 15), { '6#113002': '77' });
    assert.deepEqual(w.asked, [[6, 113002]]);
    assert.deepEqual(w.added, [[6, 113002]]);
    assert.equal(w.triggered, 1);
    assert.deepEqual(w.refused, []);
});

test('背包、仓库里的：照旧按第几格', () => {
    for (const [source, type] of [['背包', 1], ['仓库', 2]]) {
        const w = world(row(source, 3), { [type + '#3']: '77' });
        assert.deepEqual(w.added, [[type, 3]]);
        assert.equal(w.triggered, 1);
    }
});

test('材料箱里换成了别的一堆、或已经没了：不放，说明原因', () => {
    let w = world(row('材料仓库', 15), { '6#113002': '88' });
    assert.equal(w.triggered, 0); assert.match(w.refused[0], /材料箱里的现为唯一编号88/);
    w = world(row('材料仓库', 15), {});
    assert.equal(w.triggered, 0); assert.equal(w.refused[0], '材料箱里没找到');
});
