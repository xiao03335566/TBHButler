import frida,sys,subprocess
js=open(sys.argv[1],encoding='utf-8').read()
pid=int(subprocess.run(['powershell','-NoProfile','-c','(Get-Process TaskBarHero).Id'],capture_output=True,text=True).stdout)
s=frida.attach(pid); sc=s.create_script(js)
sc.on('message',lambda m,d:print(m.get('payload') or m))
sc.load()
r=sc.exports_sync.run(*sys.argv[3:])
open(sys.argv[2],'w',encoding='utf-8').write(r)
sc.unload(); s.detach(); print('ok',len(r))
