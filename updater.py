# -*- coding: utf-8 -*-
"""自己更新自己：看 Gitee、GitHub 上有没有新版，下载、核对 SHA-256、替换程序文件。
发布前生成要一起上传的 update.json（两边传同一份）：python updater.py TBHButler.exe 1.0.38

联网的活在单独的线程里，界面只看 state、text。只认下面这两个发布页，不带任何账号或个人信息。
"""
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

REPO = 'xiao03335566/TBHButler'
LATEST_URL = 'https://api.github.com/repos/%s/releases/latest' % REPO
ASSET_NAME = 'TBHButler.exe'
# 先读随每一版上传的小文件：GitHub 的查询接口按 IP 限次数，很多人共用一个代理出口时经常用完
MANIFEST_NAME = 'update.json'
# 发布页，排前面的先用：Gitee 在国内不用代理。两边传的是同一个 exe，一边下不了就换另一边
PAGES = {'Gitee': 'https://gitee.com/whispering-stream11/tbh-little-butler/releases/',
         'GitHub': 'https://github.com/%s/releases/' % REPO}
MANIFEST_URLS = {'Gitee': PAGES['Gitee'] + 'download/latest/' + MANIFEST_NAME,
                 'GitHub': PAGES['GitHub'] + 'latest/download/' + MANIFEST_NAME}
LATEST_PAGE = PAGES['Gitee'] + 'latest'
MAX_BYTES = 300 * 1024 * 1024
CHECK_SECONDS = 24 * 3600
RETRY_SECONDS = 3600


def version_key(text):
    """'v1.0.36' → (1, 0, 36)；认不出来是 None。"""
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', str(text or '').strip())
    return tuple(int(x) for x in m.groups()) if m else None


def parse_release(data, site):
    """发布信息里挑出要用的；缺了校验值就不能自动更新。下载地址按版本号自己拼，不用信息里写的。"""
    version = version_key(data.get('tag_name'))
    if not version:
        raise ValueError('认不出最新版的版本号')
    tag = 'v%d.%d.%d' % version
    out = {'version': tag[1:], 'page': PAGES[site] + 'tag/' + tag, 'urls': {}, 'sha256': '', 'size': 0}
    for a in data.get('assets') or []:
        m = re.fullmatch(r'sha256:([0-9a-f]{64})', str(a.get('digest') or ''))
        if a.get('name') == ASSET_NAME and m:
            sites = [site] + [s for s in PAGES if s != site]   # 查到新版的那边先下
            out.update(urls={s: PAGES[s] + 'download/%s/%s' % (tag, ASSET_NAME) for s in sites},
                       sha256=m.group(1), size=int(a.get('size') or 0))
    return out


def make_manifest(exe, version):
    """写在 exe 旁边，内容和 GitHub 查询接口给的一样。地址写 GitHub 的：1.0.37 只认它。"""
    if not version_key(version):
        raise ValueError('版本号要写成 1.2.3')
    with open(exe, 'rb') as f:
        body = f.read()
    path = os.path.join(os.path.dirname(os.path.abspath(exe)), MANIFEST_NAME)
    tag = 'v%d.%d.%d' % version_key(version)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'tag_name': tag, 'assets': [{
            'name': ASSET_NAME, 'size': len(body), 'digest': 'sha256:' + hashlib.sha256(body).hexdigest(),
            'browser_download_url': PAGES['GitHub'] + 'download/%s/%s' % (tag, ASSET_NAME)}]}, f, indent=1)
    return path


def error_text(e, site=''):
    if isinstance(e, urllib.error.HTTPError):
        return '%s 限制了访问次数' % site if e.code in (403, 429) else '%s 返回 %d' % (site, e.code)
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return '连不上 %s' % site
    if isinstance(e, PermissionError):
        return '程序所在的文件夹不能写，或文件正被占用'
    return str(e)[:100] or type(e).__name__


def previous_path(exe):
    return os.path.splitext(exe)[0] + '-上一版.exe'


def download(url, path, size, sha256, progress=lambda done: None, opener=urllib.request.urlopen):
    """下载到 path，大小和 SHA-256 都对才算数，不对就删掉。"""
    if not 0 < size <= MAX_BYTES:
        raise ValueError('新版文件大小不对')
    digest, done = hashlib.sha256(), 0
    try:
        with opener(urllib.request.Request(url, headers={'User-Agent': 'TBHButler'}), timeout=30) as r, open(path, 'wb') as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > size:
                    break
                digest.update(chunk)
                f.write(chunk)
                progress(done)
        if done < size:
            raise ConnectionError('下载到一半断了')
        if done > size or digest.hexdigest() != sha256:
            raise ValueError('下载的文件校验不对，没有更新')
    except BaseException:
        if os.path.exists(path):
            os.remove(path)
        raise


def swap(exe, new):
    """正在运行的 exe 不能覆盖，但可以改名：旧的改成“-上一版.exe”留着，新的用原来的名字。"""
    old = previous_path(exe)
    os.replace(exe, old)
    try:
        os.replace(new, exe)
    except BaseException:
        os.replace(old, exe)
        raise


def launch(exe, args=()):
    """从打包好的程序里再打开一个：不能让新的沿用这个解压出来的临时文件夹。"""
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    subprocess.Popen([exe] + list(args), cwd=os.path.dirname(exe), env=env)


class Updater:
    """state：idle 没查过、checking、latest、found 有新版、downloading、ready 已换好等重开、failed。"""

    def __init__(self, version, exe, log, opener=urllib.request.urlopen):
        self.version = version
        self.exe = exe   # 不是打包好的程序就是空的，只提示不替换
        self.log = log
        self.opener = opener
        self.state = 'idle'
        self.text = '当前 v%s' % version
        self.release = None
        self.next_at = 0
        self.told = ''
        self.lock = threading.Lock()

    def _begin(self, state, text):
        with self.lock:
            if self.state in ('checking', 'downloading', 'ready'):
                return False
            self.state, self.text = state, text
            return True

    def _run(self, job):
        t = threading.Thread(target=job, daemon=True)
        t.start()
        return t

    def tick(self, enabled):
        """界面隔一会儿叫一次：到时间就自动查。"""
        if enabled and time.time() >= self.next_at:
            self.check()

    def check(self):
        self.next_at = time.time() + CHECK_SECONDS
        return self._run(self._check) if self._begin('checking', '正在检查更新…') else None

    def _read(self, url, site):
        req = urllib.request.Request(url, headers={'User-Agent': 'TBHButler', 'Accept': '*/*'})
        with self.opener(req, timeout=20) as r:
            return parse_release(json.loads(r.read(4 * 1024 * 1024).decode('utf-8')), site)

    def _check(self):
        best, errors = None, []
        for site, url in [*MANIFEST_URLS.items(), ('GitHub', LATEST_URL)]:
            if url == LATEST_URL and best:   # 两边的 update.json 都没读到才用查询接口
                break
            try:
                got = self._read(url, site)
            except Exception as e:
                errors.append(error_text(e, site))
                continue
            if not best or version_key(got['version']) > version_key(best['version']):
                best = got
            if version_key(best['version']) > version_key(self.version):
                break   # 没有新版时才接着问另一边，免得哪边忘了传
        if not best:
            self.next_at = time.time() + RETRY_SECONDS
            self.text, self.state = '检查更新失败：%s' % '，'.join(dict.fromkeys(errors)), 'failed'
            return
        self.release = best
        new = best['version']
        if version_key(new) <= version_key(self.version):
            self.text, self.state = '已是最新版 v%s（%s 检查）' % (self.version, time.strftime('%m-%d %H:%M')), 'latest'
            return
        self.text, self.state = '有新版 v%s，现在是 v%s' % (new, self.version), 'found'
        if self.told != new:
            self.told = new
            self.log('[更新] 有新版 v%s，点右下角的“更新到 v%s”就会自动下载、替换并重开。' % (new, new))

    def can_install(self):
        return bool(self.exe and self.release and self.release['urls'])

    def install(self):
        """下载并替换。换好后 state 变成 ready，由界面退出、重开。"""
        if self.state != 'found' or not self.can_install() or not self._begin('downloading', '正在下载…'):
            return None
        return self._run(self._install)

    def _install(self):
        r, new, site, errors = self.release, self.exe + '.new', '', []

        def progress(done):
            self.text = '正在从 %s 下载 v%s：%d%%（%.1f / %.1f MB）' % (site, r['version'], done * 100 // r['size'], done / 1048576, r['size'] / 1048576)
        try:
            for site, url in r['urls'].items():
                try:
                    download(url, new, r['size'], r['sha256'], progress, self.opener)
                    break
                except PermissionError:   # 是本机写不了，换一边也没用
                    raise
                except Exception as e:
                    errors.append(error_text(e, site))
            else:
                raise ValueError('，'.join(errors))
            try:
                swap(self.exe, new)
            finally:
                if os.path.exists(new):
                    os.remove(new)
        except Exception as e:
            # 留在 found，按钮还在，可以再点一次
            self.text, self.state = '更新失败：%s。还是原来的 v%s，可以再试' % (error_text(e), self.version), 'found'
            self.log('[更新] ' + self.text)
            return
        self.log('[更新] v%s 已换好，马上重开。旧版留在 %s。' % (r['version'], os.path.basename(previous_path(self.exe))))
        self.text, self.state = 'v%s 已换好，正在重开…' % r['version'], 'ready'


if __name__ == '__main__':
    print(make_manifest(sys.argv[1], sys.argv[2]))
