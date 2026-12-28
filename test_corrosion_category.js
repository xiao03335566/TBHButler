// 运行：node --test test_corrosion_category.js
// 取 tbh_butler.js 里“魔方腐蚀页选的类别不挡自动腐蚀”那一段真代码，外面的游戏接口用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 魔方腐蚀页选的类别不挡自动腐蚀 ====');
assert.ok(start > 0);
const section = src.slice(start);

function world(chosen, opt = {}) {
    const w = { category: chosen, seen: [], logs: [], rejected: [], now: 1e6 };
    const cell = { readS32: () => w.category, writeS32: v => { w.category = v; } };
    const c = vm.createContext({
        w, Date: { now: () => w.now }, chineseError: e => e.message, isBadPtr: p => !p, cstr: s => s,
        tbhNewBuild: () => opt.newBuild !== false, findClassByEnumeratedName: () => 'Cube',
        runtimeClassFields: () => ({ fields: { bwjz: opt.offset || 8 }, fieldInfos: { bwjz: 'f' } }),
        il2cpp: { typeGetName: t => t, fieldGetType: () => 'Cube.EAutoFillCategory',
            classGetStaticFieldData: () => ({ add: n => { assert.equal(n, 8); return cell; } }) },
        corrosionLog: s => w.logs.push(s), rejectCorrosionUid: (uid, why) => w.rejected.push([uid, why]), g_corrosionLastResult: '',
        processCorrosionBatch() { w.seen.push(w.category); if (opt.fail) throw new Error('提交出错'); return 'ok'; },
    });
    vm.runInContext(section, c);
    w.c = c;
    return w;
}

test('选了“材料”：提交时当成全部，做完还原', () => {
    const w = world(3);
    assert.equal(w.c.processCorrosionBatch({}), 'ok');
    assert.deepEqual([w.seen, w.category], [[0], 3]);
});

test('提交出错也还原', () => {
    const w = world(3, { fail: true });
    assert.throws(() => w.c.processCorrosionBatch({}), /提交出错/);
    assert.equal(w.category, 3);
});

test('旧版游戏、字段对不上：不改内存，照旧提交', () => {
    for (const opt of [{ newBuild: false }, { offset: 16 }]) {
        const w = world(3, opt);
        w.c.processCorrosionBatch({}); w.c.processCorrosionBatch({});
        assert.deepEqual([w.seen, w.category], [[3, 3], 3]);
        assert.equal(w.logs.length, opt.offset ? 1 : 0);
    }
});

test('放不进魔方会说原因，同一种 30 分钟说一次', () => {
    const w = world(0), row = { uid: '7', itemKey: 501171, grade: '罕见', category: '装备' };
    w.c.liteCorrosionRefused(row, 25); w.c.liteCorrosionRefused(row, 25);
    assert.equal(w.logs.length, 1);
    assert.match(w.logs[0], /罕见装备 501171（魔方等级不够，代码 25）/);
    assert.equal(w.rejected.length, 2);
    w.c.liteCorrosionRefused(row, '仓库第3格为空');
    assert.equal(w.logs.length, 2);
    w.now += 31 * 60000;
    w.c.liteCorrosionRefused(row, 25);
    assert.equal(w.logs.length, 3);
});
