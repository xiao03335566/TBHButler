// 运行：node --test test_boss_loadout.js
// 打 Boss 换装：进场前换上记下的那套，打完换回；换到一半不行就退回去；闪退后接着换回。取 tbh_butler.js 里那一段真代码，游戏用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const cut = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i > 0 && j > i, a); return src.slice(i, j); };
const code = cut('// ==== TBH Butler: 打 Boss 换装 ====', '// ==== TBH Butler: 卡住的任务自己松开 ====');
const targets = cut('var AUTO_BOSS_TARGETS = {', 'var AUTO_BOSS_TARGET_PRIORITY');
const SEC = 1000, MIN = 60 * SEC, T0 = new Date(2026, 11, 28, 17, 0, 0).getTime();
const PLAGUE = { stageKey: 201420, stageType: 2 }, BOSS = { stageKey: 4310, stageType: 1 }, GUILD = { stageKey: 900001, stageType: 99 };
const ACCOUNT = 'steam:76561190000000001', FILE = 'E:\\小管家\\tbh_butler_worn_76561190000000001.json';
const row = (...uids) => Array.from({ length: 8 }, (_, i) => String(uids[i] || 0));
// 平时穿 A1、A2；Boss 套是 B1、B2
const SK = { 601: [1, 7, 8], 401: [4, 9, 6], 201: [10, 11, 12] }, SKB = { 601: [1, 2, 3], 401: [4, 5, 6], 201: [10, 11, 12] };
const DAILY = { boxes: ['101', '102'], sockets: [row(11, 12, 13, 14, 15), row(21, 22, 23)], presets: { 601: 0, 401: 0, 201: 0 }, skills: SK };
const FIGHT = { boxes: ['201', '202'], sockets: [row(31, 32, 33), row(41, 42)], presets: { 601: 1, 401: 1, 201: 0 }, skills: SKB };
const plain = x => JSON.parse(JSON.stringify(x));

function world(opts) {
    const w = Object.assign({ now: T0, stage: PLAGUE, inBoss: false, wear: plain(DAILY), files: {}, logs: [], sent: [], moves: 0, refuse: () => '', bag: ['201', '202', 31, 32, 33, 41, 42].map(String).concat(Array(20).fill('0')),
        saved: { '601:1': [1, 2, 3], '401:1': [4, 5, 6] }, skills: plain(SK), loads: [], hooks: [], cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: FIGHT } }, account: ACCOUNT, boss: null, altar: null, busy: false }, opts);
    class D extends Date { constructor(...a) { a.length ? super(...a) : super(w.now); } static now() { return w.now; } }
    const get = (t, i) => t === 7 ? w.wear.boxes[i] : t === 8 ? w.wear.sockets[i >> 3][i & 7] : w.bag[i];
    const set = (t, i, v) => { if (t === 7) w.wear.boxes[i] = v; else if (t === 8) w.wear.sockets[i >> 3][i & 7] = v; else w.bag[i] = v; };
    w.load = () => {
        const c = vm.createContext({
            w, Date: D, g_running: true, g_queue: [], rpc: { exports: {} }, send: x => w.sent.push(plain(x)), channelLog: (k, s) => { assert.equal(k, 'Boss换装'); w.logs.push(s); }, chineseError: e => e.message,
            tbhNewBuild: () => true, ensureUpdateHook: () => true, tradeShipAccountKey: () => w.account, mapSwitchMutationBusy: () => w.busy, tbhName: x => x, liteAltarResolve: () => ({}),
            liteAltarStage: () => w.stage, liteAltarInBoss: () => w.inBoss, liteAltarParty: () => ({ keys: [601, 401, 201] }), g_liteBoss: { get wait() { return w.boss; } }, liteAltarFightWait: () => w.altar,
            corrosionCandidate: () => true, autoTradeShipBaseEligible: () => true, runAutomationCyclePass: () => 15000, startLoop: () => 'ok', stopLoop: () => 'ok',
            findStaticSingleton: () => 'manager', classInfo: () => ({}), resolveAutoDepositBridge: () => ({ moveRequest: { fn: (_, q) => { assert.ok(q[0] < 7 && q[2] < 7); const x = get(q[0], q[1]); set(q[0], q[1], get(q[2], q[3])); set(q[2], q[3], x); } } }), resolveMoveResultCallback: () => 'cb', isBadPtr: p => !p, ptr: () => null, createNativeMoveRequest: (a, t, i) => [a.slotType, a.index, t, i],
            File: { writeAllText: (f, t) => { if (w.diskFull) throw new Error('磁盘满了'); w.files[f] = t + (w.files[f] || '').slice(t.length); }, readAllText: f => { if (!(f in w.files)) throw new Error('No such file'); return w.files[f]; } },
            Interceptor: { attach: (p, cb) => { w.hooks.push([p, cb]); return {}; } }, resolveAutoBossStageBridge: () => ({ enterStage: { ptr: 'ndu' } }), liteAltarFightBridge: () => ({ challenge: { ptr: 'psg' } }), readAutoBossStageInfo: x => x,
        });
        vm.runInContext(targets + code, c);
        const real = c.liteLoadoutBridge;
        c.liteLoadoutBridge = () => ({
            findPreset: { fn: (_, hero, i) => (w.saved[hero + ':' + i] ? { keys: w.saved[hero + ':' + i], add: () => ({ readPointer: () => 1 }) } : null) },
            savePreset: { fn: (_, zx, i) => { w.saved[zx.hero + ':' + i] = w.skills[zx.hero].slice(); } }, loadPreset: { fn: (_, zx, i) => { assert.ok(w.saved[zx.hero + ':' + i], '读了空预设，技能会清光'); w.loads.push([zx.hero, i]); w.skills[zx.hero] = [...w.saved[zx.hero + ':' + i].slice(0, 2), -1]; } },   // 游戏自己会漏第 3 个
            skillAttr: { fn: (hero, key) => ({ hero, key }) }, takeSkill: { fn: a => { const i = w.skills[a.hero].indexOf(a.key); assert.ok(i > 0, '普攻不能取'); w.skills[a.hero][i] = -1; } },
            equipSkill: { fn: a => { const s = w.skills[a.hero], i = s.indexOf(-1); if (i < 0 || w.noEquip || s.includes(a.key)) return 0; s[i] = a.key; return 1; } }, setPresetIndex: { fn: (zx, i) => { w.wear.presets[zx.hero] = i; } } });
        assert.ok(real);
        c.liteLoadoutPresetKeys = r => r.keys;
        c.liteLoadoutHero = key => ({ hero: key });
        c.liteLoadoutSkills = zx => w.skills[zx.hero].slice();
        c.liteLoadoutPreset = zx => w.wear.presets[zx.hero];
        c.liteLoadoutWorn = (t, i) => get(t, i);
        c.liteLoadoutSlots = () => w.bag.map((uid, i) => ({ type: 1, index: i, uid, open: true }));
        c.liteLoadoutMove = (ft, fi, tt, ti) => {
            w.moves++;
            assert.ok(!(ft >= 7 && tt >= 7), '孔到孔没核对过');
            const uid = get(ft, fi), old = get(tt, ti), why = w.refuse(uid, tt, ti);
            if (why) return why;
            if (tt === 7 && old !== '0') { // 旧匣子里的圣物倒进空格
                const inside = w.wear.sockets[ti].filter(x => x !== '0'), free = w.bag.map((x, i) => i).filter(i => w.bag[i] === '0');
                if (free.length < inside.length) return '游戏不让换（没有空格）';
                inside.forEach((x, i) => { w.bag[free[i]] = x; }); w.wear.sockets[ti] = row();
            }
            if (ft === 7) { assert.fail('测试里不取匣子'); }
            if (tt === 8) assert.ok(uid === '0' || (w.wear.boxes[ti >> 3] !== '0'));
            set(tt, ti, uid); set(ft, fi, '0');
            if (old !== '0') set(1, tt === 7 ? w.bag.indexOf('0') : fi, old);   // 换下来的匣子进第一个空格，不回来源那格
            return '';
        };
        w.c = c;
        w.start = cfg => assert.equal(c.startLoop(JSON.stringify(cfg || w.cfg)), 'ok');
        w.start();
    };
    w.run = ms => { const until = w.now + ms; for (;;) {
        const next = w.c.runAutomationCyclePass();
        while (w.c.g_queue.length) { const x = w.c.g_queue.shift(); assert.equal(x.action, 'liteLoadout'); w.c.liteProcessLoadout(x); }
        if (w.now + next > until) { w.now = until; return; }
        w.now += next; } };
    w.click = stage => { w.hooks.find(h => h[0] === 'ndu')[1].onEnter([stage]); w.stage = stage; };
    w.load();
    return w;
}
const same = (w, want) => assert.equal(w.c.liteLoadoutSame({ ...plain(w.wear), skills: plain(w.skills) }, want), true, JSON.stringify(w.wear) + '\n' + w.logs.join('\n'));

test('自己点进 3-10：进场前就换好，打完换回来，东西一件不少', () => {
    const w = world(), all = w.bag.concat(w.wear.boxes, ...w.wear.sockets).filter(x => x !== '0').sort();
    w.run(MIN);
    assert.equal(w.moves, 0);
    w.hooks.find(h => h[0] === 'ndu')[1].onEnter([BOSS]);
    same(w, FIGHT);
    w.stage = BOSS; w.run(30 * SEC); same(w, FIGHT);
    w.stage = PLAGUE; w.run(5 * SEC); same(w, FIGHT);
    w.run(20 * SEC); same(w, DAILY);
    assert.deepEqual(w.bag.concat(w.wear.boxes, ...w.wear.sockets).filter(x => x !== '0').sort(), all);
    assert.equal(w.c.g_liteLoadout.saved, null);
    assert.equal(JSON.parse(w.files[FILE].split('\n')[0]), null);
    assert.equal(w.logs.length, 2, w.logs.join('\n'));
});

test('换回后每件都在原来那格；那格被别的占了就对调', () => {
    const bag = ['0', '77', '202', '201', '0', ...[41, 42, 33, 32, 31].map(String), ...Array(20).fill('0')], w = world({ bag: bag.slice() }); w.run(MIN);
    w.click(BOSS); w.run(5 * SEC); w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY); assert.deepEqual(w.bag, bag);
    w.click(BOSS); w.run(5 * SEC); const i = w.bag[6] === '0' ? 6 : w.bag.indexOf('0'); w.bag[i] = '88';
    w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY);
    [2, 3, 5, 6, 7, 8, 9].forEach(k => assert.equal(w.bag[k], bag[k])); assert.ok(w.bag.includes('88') && w.bag.includes('77'));
});

test('游戏读预设会漏第 3 个技能：换上、换回都补齐；补不上就说', () => {
    const w = world(), mine = plain(w.skills); w.run(MIN); w.click(BOSS);
    assert.deepEqual(plain(w.skills), { 601: [1, 2, 3], 401: [4, 5, 6], 201: [10, 11, 12] });
    w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); assert.deepEqual(plain(w.skills), mine);
    assert.ok(!w.logs.some(s => /少装/.test(s)));
    w.noEquip = true; w.click(BOSS); assert.ok(w.logs.some(s => /少装了 [12] 个技能/.test(s)), w.logs.join('\n'));
});

test('没用预设，在同一套里换了一个技能：照样换上、换回', () => {
    const boss = { ...plain(FIGHT), presets: { 601: 0, 401: 0, 201: 0 }, skills: { ...SK, 201: [10, 11, 20] } };
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); assert.deepEqual(plain(w.skills[201]), [10, 11, 20]); assert.equal(w.loads.length, 0);
    w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); assert.deepEqual(plain(w.skills), SK); same(w, DAILY);
    w.click(BOSS); w.run(5 * SEC); w.skills[201] = [10, 30, 20]; w.stage = PLAGUE; w.run(MIN);
    assert.deepEqual(plain(w.skills[201]), [10, 30, 20], '打的时候自己换过的不动'); assert.ok(w.logs.some(s => /技能你自己换过/.test(s)));
});

test('以前记的那套没有具体技能：圣物照换，技能不动', () => {
    const boss = plain(FIGHT); delete boss.skills; boss.presets = { 601: 0, 401: 0, 201: 0 };
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); assert.deepEqual(plain(w.skills), SK); w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); same(w, DAILY);
});

test('点别的关卡不换', () => {
    const w = world(); w.run(MIN);
    w.click({ stageKey: 4309, stageType: 0 }); w.run(5 * MIN);
    assert.equal(w.moves, 0); assert.equal(w.logs.length, 0);
});

test('公会 Boss 点“挑战”也换；接着又打一个，中间不来回换', () => {
    const w = world(); w.run(MIN);
    w.hooks.find(h => h[0] === 'psg')[1].onEnter([]);
    same(w, FIGHT);
    w.stage = GUILD; w.inBoss = true; w.run(MIN);
    w.stage = PLAGUE; w.inBoss = false; w.altar = { kind: 'entering' };
    const n = w.moves; w.run(MIN); assert.equal(w.moves, n);
    w.altar = { kind: 'back' }; w.run(30 * SEC); same(w, DAILY);
});

test('没赶上进场：进去以后再换', () => {
    const w = world(); w.stage = BOSS; w.run(3 * SEC); same(w, FIGHT);
    w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY);
});

test('点了没进去：1 分钟后换回', () => {
    const w = world(); w.run(MIN);
    w.hooks.find(h => h[0] === 'ndu')[1].onEnter([BOSS]);
    w.run(40 * SEC); same(w, FIGHT);
    w.run(MIN); same(w, DAILY);
});

test('换到一半游戏不让：退回原样，这次不再折腾', () => {
    const w = world({ refuse: uid => (uid === '42' ? '游戏不让换' : '') }); w.run(MIN);
    w.click(BOSS); same(w, DAILY);
    assert.equal(w.c.g_liteLoadout.saved, null);
    const n = w.moves; w.c.liteLoadoutWear(); assert.equal(w.moves, n, '进场那个钩子紧跟着又来一次');
    w.run(5 * MIN);
    assert.ok(w.logs.some(s => /没换上.*换回原样/.test(s)), w.logs.join('\n'));
    assert.equal(w.c.g_liteLoadout.tries, 2);
    w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('没空格：不换，照样打', () => {
    const w = world({ bag: ['201', '202', '31', '32', '33', '41', '42'] }); w.run(MIN);
    w.click(BOSS); same(w, DAILY);
});

test('游戏闪退、小管家重开：接着换回原来那套', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(10 * SEC); same(w, FIGHT);
    w.stage = PLAGUE; w.load(); w.run(30 * SEC); same(w, DAILY);
    assert.ok(w.logs.some(s => /上次还穿着/.test(s)));
});

test('改设置重新开始，不拿旧文件盖掉记着的', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC); w.start({ ...w.cfg, liteLoadout: false });
    w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY);
});

test('原来那套存不下来就不换', () => {
    const w = world({ diskFull: true }); w.run(MIN); w.click(BOSS);
    assert.equal(w.moves, 0); same(w, DAILY);
});

test('打的时候你自己换过圣物：不碰圣物，技能照样换回', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC);
    w.wear.sockets[0][2] = '0'; w.bag[w.bag.indexOf('0')] = '33';
    w.stage = PLAGUE; w.run(MIN);
    assert.deepEqual(plain(w.wear.boxes), FIGHT.boxes); assert.deepEqual(plain(w.wear.presets), DAILY.presets);
    assert.equal(w.c.g_liteLoadout.saved, null); assert.ok(w.logs.some(s => /圣物你自己换过/.test(s)));
});

test('空的技能预设不读，不然技能会清光', () => {
    const w = world({ saved: { '401:1': [4, 5, 6] } }); w.run(MIN); w.click(BOSS);
    assert.deepEqual(plain(w.wear.presets), { 601: 0, 401: 1, 201: 0 }); assert.ok(w.logs.some(s => /第 2 套技能是空的/.test(s)));
    w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('两套共用一个匣子、几件圣物：匣子不动，圣物挪位', () => {
    const boss = { boxes: ['201', '101'], sockets: [row(31, 14), row(12, 11, 13)], presets: {}, skills: {} };
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); same(w, boss); assert.equal(w.wear.boxes[0], '101');
    w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('换回时出岔子：1 分钟后接着换', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC);
    w.refuse = uid => (uid === '22' ? '游戏不让换' : ''); w.stage = PLAGUE; w.run(30 * SEC);
    assert.ok(w.c.g_liteLoadout.saved); w.refuse = () => ''; w.run(2 * MIN); same(w, DAILY);
});

test('没记过、关着、别的账号：什么都不做', () => {
    for (const x of [{ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\', bossLoadouts: {} } }, { cfg: { liteLoadout: false, liteLoadoutDir: 'E:\\', bossLoadouts: { [ACCOUNT]: FIGHT } } }, { account: 'steam:76561190000000002' }, { account: 'process:5' }]) {
        const w = world(x); w.stage = BOSS; w.run(MIN); w.stage = PLAGUE; w.run(MIN);
        assert.equal(w.moves, 0); assert.equal(w.logs.length, 0);
    }
});

test('按按钮记下现在穿的；两套里的都不腐蚀、不上交易船', () => {
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\', bossLoadouts: {} } }); w.run(SEC);
    assert.equal(w.c.rpc.exports.liteloadoutcapture(), ''); w.run(SEC);
    assert.deepEqual(w.sent, [{ type: 'lite_loadout_boss', account: ACCOUNT, boss: DAILY }]);
    for (const f of ['corrosionCandidate', 'autoTradeShipBaseEligible']) { assert.equal(w.c[f]({ uid: '13' }), false); assert.equal(w.c[f]({ uid: '31' }), true); }
});
