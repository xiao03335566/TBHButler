var GA = Process.enumerateModules().find(function (m) { return m.name.toLowerCase().indexOf('gameassembly') !== -1; });
var B = GA.base;
function api(n, r, a) { return new NativeFunction(GA.getExportByName(n), r, a); }
var X = {
 dom: api('il2cpp_domain_get','pointer',[]), att: api('il2cpp_thread_attach','pointer',['pointer']),
 asms: api('il2cpp_domain_get_assemblies','pointer',['pointer','pointer']), img: api('il2cpp_assembly_get_image','pointer',['pointer']),
 imgName: api('il2cpp_image_get_name','pointer',['pointer']), cc: api('il2cpp_image_get_class_count','int',['pointer']), cl: api('il2cpp_image_get_class','pointer',['pointer','int']),
 meths: api('il2cpp_class_get_methods','pointer',['pointer','pointer']), fields: api('il2cpp_class_get_fields','pointer',['pointer','pointer']),
 parent: api('il2cpp_class_get_parent','pointer',['pointer']), cn: api('il2cpp_class_get_name','pointer',['pointer']), cns: api('il2cpp_class_get_namespace','pointer',['pointer']),
 decl: api('il2cpp_class_get_declaring_type','pointer',['pointer']),
 fn: api('il2cpp_field_get_name','pointer',['pointer']), fo: api('il2cpp_field_get_offset','int32',['pointer']), ff: api('il2cpp_field_get_flags','uint32',['pointer']), ft: api('il2cpp_field_get_type','pointer',['pointer']),
 tn: api('il2cpp_type_get_name','pointer',['pointer']), mn: api('il2cpp_method_get_name','pointer',['pointer']), mpc: api('il2cpp_method_get_param_count','uint32',['pointer']),
 mp: api('il2cpp_method_get_param','pointer',['pointer','uint32']), mr: api('il2cpp_method_get_return_type','pointer',['pointer']), mf: api('il2cpp_method_get_flags','uint32',['pointer','pointer'])
};
X.att(X.dom());
function cs(p) { try { return p.isNull() ? '' : p.readCString(); } catch (e) { return ''; } }
function images() { var sz = Memory.alloc(8); sz.writeU64(0); var a = X.asms(X.dom(), sz), n = Number(sz.readU64()), o = [];
 for (var i = 0; i < n; i++) { var im = X.img(a.add(i*8).readPointer()); o.push({im: im, name: cs(X.imgName(im))}); } return o; }
function full(k) { var d = X.decl(k); var n = cs(X.cn(k)); if (!d.isNull()) return full(d) + '/' + n; var ns = cs(X.cns(k)); return ns ? ns + '.' + n : n; }
rpc.exports.run = function (mode) {
 var out = [], map = [], seen = {};
 images().forEach(function (I) {
  var mapIt = /Assembly-CSharp|UnityEngine|TextMesh|UniTask/.test(I.name);
  var dumpIt = I.name === 'Assembly-CSharp.dll';
  if (!mapIt && !dumpIt) return;
  for (var i = 0, n = X.cc(I.im); i < n; i++) {
   var k = X.cl(I.im, i); if (k.isNull()) continue;
   var cn = cs(X.cns(k)) + '.' + cs(X.cn(k));
   var it = Memory.alloc(8);
   if (dumpIt) {
    var p = X.parent(k);
    out.push('C ' + i + ' ' + full(k) + ' : ' + (p.isNull() ? '-' : full(p)));
    it.writePointer(ptr(0));
    while (true) { var f = X.fields(k, it); if (f.isNull()) break; out.push(' F ' + X.fo(f).toString(16) + ' ' + cs(X.fn(f)) + ' : ' + cs(X.tn(X.ft(f))) + ' ' + (X.ff(f) & 0x10 ? 'S' : '')); }
   }
   it.writePointer(ptr(0));
   for (var g = 0; g < 5000; g++) {
    var m = X.meths(k, it); if (m.isNull()) break;
    var fp = m.readPointer(); var rva = fp.isNull() ? '0' : fp.sub(B).toString(16);
    if (dumpIt) {
     var ps = []; for (var j = 0, c = X.mpc(m); j < c; j++) ps.push(cs(X.tn(X.mp(m, j))));
     out.push(' M ' + rva + ' ' + cs(X.mn(m)) + '(' + ps.join(',') + '):' + cs(X.tn(X.mr(m))) + ((X.mf(m, ptr(0)) & 0x10) ? ' S' : ''));
    }
    if (mapIt && !fp.isNull()) { var r = fp.toString(); if (!seen[r]) { seen[r] = 1; map.push('0x' + rva + ' ' + cn + '.' + cs(X.mn(m))); } }
   }
  }
 });
 return out.join('\n') + '\n@@MAP\n' + map.join('\n');
};
