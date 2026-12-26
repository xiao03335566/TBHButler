// 运行：node --test test_unity_read.js
// 取 tbh_butler.js 里“不调用引擎，直接看界面开没开”那一段真代码，游戏内存用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
function realFunction(name) {
    const at = src.indexOf('\nfunction ' + name + '(');
    assert.ok(at > 0, name);
    return src.slice(at, src.indexOf('\n}\n', at) + 3);
}
const from = src.indexOf('// ==== TBH Butler: 不调用引擎，直接看界面开没开 ====');
const section = src.slice(from, src.indexOf('\n}\n', src.indexOf('function liteStageUi()', from)) + 3);

// 2026-12-24 这版引擎里四个读取函数开头的机器码
const CODE = {
    'UnityEngine.Component::get_gameObject_Injected': [0x40, 0x53, 0x48, 0x83, 0xec, 0x20, 0x48, 0x8b, 0x51, 0x20],
    'UnityEngine.GameObject::get_activeSelf_Injected': [0x0f, 0xb6, 0x41, 0x46, 0xc3],
    'UnityEngine.GameObject::get_activeInHierarchy_Injected': [0x40, 0x53, 0x48, 0x83, 0xec, 0x20, 0x80, 0x79, 0x47, 0xff],
    'UnityEngine.CanvasGroup::get_alpha_Injected': [0xf3, 0x0f, 0x10, 0x41, 0x30, 0xc3],
};

function world() {
    const w = { mem: {}, next: 0x1000, code: Object.assign({}, CODE) };
    const P = a => ({
        a, isNull: () => a === 0, add: n => P(a + n), toString: () => String(a),
        readPointer: () => P(w.mem[a] || 0), readU8: () => w.mem[a] || 0, readU32: () => w.mem[a] || 0,
        readFloat: () => w.mem[a] || 0, readS32: () => w.mem[a] || 0,
        readByteArray: n => Uint8Array.from({ length: n }, (_, i) => w.mem[a + i] || 0).buffer,
    });
    w.P = P;
    w.alloc = () => (w.next += 0x1000);
    const c = vm.createContext({
        Uint8Array, ptr: () => P(0), isBadPtr: p => !p || p.a === 0,
        Memory: { allocUtf8String: s => s },
        il2cpp: { resolveIcall: name => {
            const at = w.alloc();
            (w.code[name] || []).forEach((b, i) => { w.mem[at + i] = b; });
            return P(w.code[name] ? at : 0);
        } },
    });
    vm.runInContext(section, c);
    w.c = c;
    // 一层界面：known 是引擎记的结果（0xff 没算过），self 是自己的开关
    w.layer = (known, self, parent) => {
        const go = w.alloc(), list = w.alloc(), transform = w.alloc();
        Object.assign(w.mem, { [go + 0x47]: known, [go + 0x46]: self, [go + 0x20]: list, [list + 8]: transform,
            [transform + 0x20]: go, [transform + 0x80]: parent ? parent.transform : 0 });
        return { go, transform };
    };
    w.component = layer => {
        const managed = w.alloc(), native = w.alloc();
        Object.assign(w.mem, { [managed + 0x10]: native, [native + 0x20]: layer.go });
        w.native = native;
        return P(managed);
    };
    return w;
}

test('引擎记好的结果直接用', () => {
    const w = world();
    assert.equal(w.c.liteComponentShown(w.component(w.layer(1, 1))), true);
    assert.equal(w.c.liteComponentShown(w.component(w.layer(0, 1))), false);
});

test('引擎还没算过：一层层往上看', () => {
    const w = world();
    const shown = (self, parent) => w.c.liteComponentShown(w.component(w.layer(0xff, self, parent)));
    assert.equal(shown(1), true);
    assert.equal(shown(0), false);
    assert.equal(shown(1, w.layer(1, 1)), true);
    assert.equal(shown(1, w.layer(0, 1)), false);
    assert.equal(shown(1, w.layer(0xff, 0, w.layer(1, 1))), false);
    assert.equal(shown(1, w.layer(0xff, 1, w.layer(1, 1))), true);
});

test('空的、已经被游戏删掉的界面当作没开', () => {
    const w = world();
    assert.equal(w.c.liteComponentShown(w.P(0)), false);
    const gone = w.component(w.layer(1, 1));
    w.mem[gone.a + 0x10] = 0;
    assert.equal(w.c.liteComponentShown(gone), false);
    assert.equal(w.c.liteCanvasAlpha(gone), 0);
});

test('透明度照内存读', () => {
    const w = world(), group = w.component(w.layer(1, 1));
    w.mem[w.native + 0x30] = 0.75;
    assert.equal(w.c.liteCanvasAlpha(group), 0.75);
});

test('引擎换了写法就报错，不乱读', () => {
    const w = world();
    w.code['UnityEngine.GameObject::get_activeSelf_Injected'] = [0x48, 0x8b, 0x41, 0x46, 0xc3];
    assert.throws(() => w.c.liteComponentShown(w.component(w.layer(1, 1))), /写法变了/);
});

test('不在游戏主线程就不满场景找东西', () => {
    const c = vm.createContext({ g_liteMainThread: 7, Process: { getCurrentThreadId: () => 8 },
        klass() { throw new Error('不该走到这里'); } });
    vm.runInContext(realFunction('findObjectsOfType'), c);
    assert.equal(c.findObjectsOfType({}).length, 0);
    c.g_liteMainThread = 0;
    assert.equal(c.findObjectsOfType({}).length, 0);
    c.g_liteMainThread = 8;
    assert.throws(() => c.findObjectsOfType({}), /不该走到这里/);
});

test('脚本线程上的几处检查不再调用引擎', () => {
    for (const name of ['liteComponentVisible', 'liteCubeWindowOpen', 'fridaCurrentCombatState', 'resolveBoxLogHistoryManager'])
        assert.doesNotMatch(realFunction(name), /NativeFunction|\.fn\(|findObjectsOfType/, name);
});
