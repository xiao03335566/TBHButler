// 运行：node --test test_corrosion_settings.js
// 取 tbh_butler.js 里“改了腐蚀设置马上重新检查”那一段和原版的判断函数，外面的用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 改了腐蚀设置马上重新检查 ====');
assert.ok(start > 0);
const section = src.slice(start, src.indexOf('// ==== TBH Butler: 合成只用魔方已解锁的档 ====', start));
const fn = name => { const at = src.indexOf('\nfunction ' + name + '('); assert.ok(at > 0, name); return src.slice(at, src.indexOf('\n}\n', at) + 3); };

function world(pollution = 760) {
    const w = { now: 1e9, logs: [], pollution };
    const c = vm.createContext({
        w, Date: { now: () => w.now }, Process: { id: 1 }, chineseError: String, gradeZh: n => ['普通', '罕见', '稀有'][n],
        corrosionLog: s => w.logs.push(s), corrosionCandidate: r => r.ok, resolveCorrosionBridge: () => 0,
        readCorrosionPollution: () => w.pollution, liteStashUsage: () => ({ used: 154, capacity: 343 }), g_lastSourceCounts: {},
        startLoop(line, below) { c.g_corrosionWarehouseThresholdPercent = line; c.g_corrosionPollutionThreshold = below; return '已启动'; },
        g_autoCorrosionEnabled: true, g_corrosionBatchActive: false, g_corrosionNextCheckAt: 0, g_corrosionMinimumIntervalMs: 300000,
        g_corrosionLastPollErrorLogAt: 0, g_corrosionLastResult: '', g_corrosionThresholdState: null,
        g_corrosionCategoryRules: { equipment: { enabled: true, maxGrade: 2 }, accessory: { enabled: false, maxGrade: 1 } },
    });
    vm.runInContext(fn('corrosionThresholdStateFor') + fn('corrosionThresholdAllows') + section, c);
    w.c = c;
    return w;
}
const rows = [{ ok: true }, { ok: true }, { ok: false }];

test('改了触发线马上按新的判断，不等 5 分钟', () => {
    const w = world();
    assert.equal(w.c.startLoop(50, 200), '已启动');
    assert.equal(w.c.corrosionThresholdAllows(rows), false);
    w.now += 1000;
    assert.equal(w.c.corrosionThresholdAllows(rows), false);
    w.c.startLoop(30, 1000);
    assert.equal(w.c.g_corrosionLastResult, '按新设置重新检查');
    assert.equal(w.c.corrosionThresholdAllows(rows), true);
    assert.equal(w.logs.length, 2);
    assert.match(w.logs[0], /条件没到.*装备到稀有；污染度 760（低于 200 腐蚀），仓库占用 45%（达到 50% 腐蚀），能腐蚀的有 2 件/);
    assert.match(w.logs[1], /条件到了.*低于 1000/);
});

test('结果没变就不重复写日志；腐蚀没开不动', () => {
    const w = world();
    w.c.startLoop(50, 200);
    for (let i = 0; i < 5; i++) { w.c.corrosionThresholdAllows(rows); w.now += 300000; }
    assert.equal(w.logs.length, 1);
    w.c.g_autoCorrosionEnabled = false; w.c.g_corrosionLastResult = 'x';
    w.c.startLoop(30, 1000);
    assert.equal(w.c.g_corrosionLastResult, 'x');
});

test('正在腐蚀时改回更严的条件：重新判断，不接着腐蚀', () => {
    const w = world();
    w.c.startLoop(30, 1000);
    assert.equal(w.c.corrosionThresholdAllows(rows), true);
    w.c.startLoop(50, 200);
    assert.equal(w.c.corrosionThresholdAllows(rows), false);
});

test('读不到污染度也写得出日志', () => {
    const w = world(-1);
    w.c.startLoop(50, 200);
    assert.equal(w.c.corrosionThresholdAllows(rows), false);
    assert.match(w.logs[0], /污染度 没读到/);
});
