// 运行：node --test test_item_lock.js
// 游戏里上锁的东西不合成、不腐蚀、不上交易船，存仓照存。锁记在格子上。取 tbh_butler.js 里的真代码，存档用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const fn = name => { const at = src.indexOf('\nfunction ' + name + '('); assert.ok(at > 0, name); return src.slice(at, src.indexOf('\n}\n', at) + 3); };
const F = { InventorySaveData: { Index: 0x10, ItemUniqueId: 0x18, IsUnlock: 0x20, IsUnlockedByRune: 0x21, IsBlocked: 0x22, Quantity: 0x24 },
    StashSaveData: { Index: 0x10, ItemUniqueId: 0x18, IsUnLock: 0x20, IsBlocked: 0x21, Quantity: 0x24 },
    MaterialStashSaveData: { ItemKey: 0x10, ItemUniqueId: 0x18, Quantity: 0x20, IsBlocked: 0x24 } };
const slot = (cls, v) => ({ isNull: () => false, add: off => { const k = Object.keys(F[cls]).find(n => F[cls][n] === off), x = v[k]; return { readU8: () => (x ? 1 : 0), readS32: () => x || 0, readU64: () => ({ toString: () => String(x || 0) }) }; } });

function scan(fields = F) {
    const lists = { 1: [slot('InventorySaveData', { Index: 0, ItemUniqueId: 11, IsUnlock: 1, IsBlocked: 1, Quantity: 1 }), slot('InventorySaveData', { Index: 1, ItemUniqueId: 12, IsUnlock: 1, Quantity: 1 }),
        slot('InventorySaveData', { Index: 2, IsUnlock: 1, IsBlocked: 1 })],
    2: [slot('StashSaveData', { Index: 5, ItemUniqueId: 21, IsUnLock: 1, IsBlocked: 1, Quantity: 1 }), slot('StashSaveData', { Index: 6, ItemUniqueId: 22, IsUnLock: 1, Quantity: 1 })],
    3: [slot('MaterialStashSaveData', { ItemKey: 140001, ItemUniqueId: 31, Quantity: 300, IsBlocked: 1 }), slot('MaterialStashSaveData', { ItemKey: 140002, ItemUniqueId: 32, Quantity: 5 })] };
    const errors = [], c = vm.createContext({ STASH_PAGE_SIZE: 49, STASH_PAGE_COUNT: 7, STASH_SLOT_COUNT: 343, readListObjects: x => lists[x], classInfo: (_, n) => ({ fields: fields[n] }), pushScanError: (...a) => errors.push(a) });
    vm.runInContext(['readPlacedUidsBackpackStash', 'readU64Text', 'readS32Field', 'firstFieldOffset', 'backpackCapacityState', 'liteSlotLocked'].map(fn).join(''), c);
    const out = c.readPlacedUidsBackpackStash({ add: off => ({ readPointer: () => off }) }, { inventorySaveDatas: 1, stashSaveDatas: 2, materialStashSaveDatas: 3 });
    assert.deepEqual(errors, []);
    return Object.keys(out).filter(uid => c.liteSlotLocked(out[uid]));
}

test('背包、仓库、材料箱三处的锁都认得出来，没锁的不误认', () => assert.deepEqual(scan(), ['11', '21', '31']));

test('没有锁这个字段的旧版：照原来的，不报错', () => {
    const old = JSON.parse(JSON.stringify(F)); Object.values(old).forEach(f => delete f.IsBlocked);
    assert.deepEqual(scan(old), []);
});

test('扫描出来的物品带上锁；没在格子里的不算锁', () => {
    assert.ok(src.includes('locked: blocked || liteSlotLocked(placed) || liteLoadoutKept(uid),'));
    const c = vm.createContext({}); vm.runInContext(fn('liteSlotLocked'), c);
    assert.equal(c.liteSlotLocked(undefined), false); assert.equal(c.liteSlotLocked([{ locked: false }, { locked: true }]), true);
});

test('上锁的：不腐蚀、不合成、不上交易船；存仓照存', () => {
    const c = vm.createContext({ g_corrosionCategoryRules: { equipment: { enabled: true, maxGrade: 6 } }, g_corrosionProtectedCategories: {}, g_synthesisIgnoreItemIdSet: {}, g_corrosionRejectedUids: {}, g_tradeShipQueuedUids: {},
        g_depositRejectedUids: {}, g_extraDepositItemIdSet: {}, g_autoDepositAllItems: true, g_boxCapacityBlocked: false, g_corrosionIncludeStash: true, recentlyConsumedUid: () => false });
    vm.runInContext(['corrosionCandidate', 'synthesisAutoFillRowRejection', 'autoTradeShipBaseEligible', 'autoDepositCandidate', 'backpackSourceForDeposit'].map(fn).join(''), c);
    const row = { uid: '11', itemKey: 1, runtimeInfo: true, placed: true, synthable: true, locked: true, categoryKey: 'equipment', gradeValue: 1, sources: [{ source: '背包', index: 0, quantity: 1, locked: true }] };
    assert.equal(c.corrosionCandidate(row), false);
    assert.equal(c.synthesisAutoFillRowRejection(row, { categoryKey: 'equipment' }), '物品当前不可合成');
    assert.equal(c.autoTradeShipBaseEligible(row), false);
    assert.equal(c.autoDepositCandidate(row), true);
});
