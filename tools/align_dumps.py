"""对齐两版 dump（类、字段、方法全信息）。用法：align_dumps.py 旧dump 新dump 输出目录
输出 classes.txt（改名/增删的类）和 full.json（逐类逐成员的新旧对照）。"""
import re,sys,json,difflib
def load(p):
    cs=[]
    for l in open(p,encoding='utf-8'):
        l=l.rstrip('\n')
        if l=='@@MAP':break
        if l.startswith('C '):
            _,i,r=l.split(' ',2); n,par=r.rsplit(' : ',1); cs.append(dict(n=n,p=par,f=[],m=[]))
        elif l.startswith(' F '):
            o,r=l[3:].split(' ',1); n,t=r.split(' : ',1); cs[-1]['f'].append((n,int(o,16),t))
        elif l.startswith(' M '):
            r,s=l[3:].split(' ',1); m=re.match(r'^(.*?)\((.*)\):(.*)$',s); cs[-1]['m'].append((m[1],int(r,16),m[2],m[3]))
    return cs
ob=re.compile(r'\b[a-z]{1,4}\b')
nz=lambda s:ob.sub('?',s)
def key(c): return nz(c['n'])+'|'+nz(c['p'])+'|'+';'.join(nz(f[2]) for f in c['f'])+'|'+';'.join(nz(m[0]+'('+m[2]+')'+m[3]) for m in c['m'])
def seq(a,b,ka,kb):
    out=[]
    for t,i1,i2,j1,j2 in difflib.SequenceMatcher(None,ka,kb,autojunk=False).get_opcodes():
        if t=='equal' or (t=='replace' and i2-i1==j2-j1): out+=[(a[i],b[j],t) for i,j in zip(range(i1,i2),range(j1,j2))]
        else: out+=[(x,None,t) for x in a[i1:i2]]+[(None,y,t) for y in b[j1:j2]]
    return out
O=load(sys.argv[1]);N=load(sys.argv[2])
pairs=seq(O,N,[key(c) for c in O],[key(c) for c in N])
full=[];lines=[]
for a,b,t in pairs:
    if a is None or b is None:
        lines.append(('+ '+b['n']) if a is None else ('- '+a['n'])); continue
    if a['n']!=b['n'] or t!='equal': lines.append('%s %s -> %s  f%d/%d m%d/%d'%('~' if t!='equal' else '=',a['n'],b['n'],len(a['f']),len(b['f']),len(a['m']),len(b['m'])))
    full.append(dict(o=a['n'],n=b['n'],t=t,
      f=seq(a['f'],b['f'],[nz(x[2]) if ob.fullmatch(x[0]) else x[0] for x in a['f']],[nz(x[2]) if ob.fullmatch(x[0]) else x[0] for x in b['f']]),
      m=seq(a['m'],b['m'],[nz(x[0]+'('+x[2]+')'+x[3]) for x in a['m']],[nz(x[0]+'('+x[2]+')'+x[3]) for x in b['m']])))
open(sys.argv[3]+'/classes.txt','w',encoding='utf-8').write('\n'.join(lines))
json.dump(full,open(sys.argv[3]+'/full.json','w',encoding='utf-8'),ensure_ascii=False)
print(len(O),len(N),len(full))
