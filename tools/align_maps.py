import re,difflib,json,sys
def load(p):
    groups=[]
    for line in open(p,encoding='utf-8'):
        line=line.rstrip('\n')
        if not line.startswith('0x'):continue
        rva,full=line.split(' ',1)
        # class = everything before last '.', but method names like '.ctor' / '.cctor'
        m=re.match(r'^(.*?)\.(\.c?ctor|[^.]+)$',full)
        c,mn=m.group(1),m.group(2)
        if not groups or groups[-1][0]!=c: groups.append([c,[]])
        groups[-1][1].append((mn,int(rva,16)))
    return groups
obf=re.compile(r'^[a-z]{1,4}(`\d+)?$')
def norm(n): return '?' if obf.match(n) else n
def cname(c):
    ns,_,n=c.rpartition('.')
    return ns+'.'+norm(n)
def key(g): return cname(g[0])+'|'+','.join(norm(m) for m,_ in g[1])
old=load(sys.argv[1]); new=load(sys.argv[2])
sm=difflib.SequenceMatcher(None,[key(g) for g in old],[key(g) for g in new],autojunk=False)
cmap={};mmap={}
matched=0
for tag,i1,i2,j1,j2 in sm.get_opcodes():
    if tag=='equal' or (tag=='replace' and i2-i1==j2-j1):
        for a,b in zip(range(i1,i2),range(j1,j2)):
            go,gn=old[a],new[b]
            cmap.setdefault(go[0],set()).add(gn[0])
            if len(go[1])==len(gn[1]):
                for (mo,ro),(mn,rn) in zip(go[1],gn[1]): mmap[go[0]+'.'+mo]=(gn[0]+'.'+mn,hex(rn),tag)
            else:
                s2=difflib.SequenceMatcher(None,[norm(m) for m,_ in go[1]],[norm(m) for m,_ in gn[1]],autojunk=False)
                for t,x1,x2,y1,y2 in s2.get_opcodes():
                    if t=='equal':
                        for x,y in zip(range(x1,x2),range(y1,y2)): mmap[go[0]+'.'+go[1][x][0]]=(gn[0]+'.'+gn[1][y][0],hex(gn[1][y][1]),'sub')
            matched+=1
print('groups',len(old),len(new),'matched',matched,file=sys.stderr)
json.dump({'c':{k:sorted(v) for k,v in cmap.items()},'m':mmap},open('align.json','w'),indent=0)
