# -*- coding: utf-8 -*-
"""看 Steam 日志判断某个游戏的云存档传完没有；正常关闭游戏窗口；正常退出、打开 Steam。只读日志，不改 Steam 的文件和设置。"""
import ctypes
import os
import re
import sys
from ctypes import wintypes

WM_CLOSE = 0x0010


def _steam_value(name, default):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return default


def running_app():
    """Steam 记录的正在运行的游戏编号，没有就是 0。"""
    return int(_steam_value('RunningAppID', 0) or 0)


def run_steam(argument):
    """带一个启动参数运行 steam.exe：-shutdown 让正在运行的 Steam 正常退出，-silent 在后台打开。"""
    exe = os.path.normpath(_steam_value('SteamExe', '') or '')
    if not os.path.isfile(exe):
        raise OSError('找不到 steam.exe')
    # 打包后的程序会把自己的临时目录加进 DLL 搜索路径，别让 Steam 继承过去
    kernel32 = ctypes.windll.kernel32
    kernel32.SetDllDirectoryW(None)
    try:
        os.startfile(exe, 'open', argument, os.path.dirname(exe))
    finally:
        if getattr(sys, '_MEIPASS', None):
            kernel32.SetDllDirectoryW(sys._MEIPASS)


def cloud_log_path():
    """Steam 的云同步日志；找不到返回空字符串。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
            root = winreg.QueryValueEx(key, 'SteamPath')[0]
    except OSError:
        return ''
    path = os.path.join(os.path.normpath(root), 'logs', 'cloud_log.txt')
    return path if os.path.isfile(path) else ''


def sync_state(text, app_id):
    """从一段日志看最近一次上传的结果：none 还没开始，syncing 在传，ok 传完（或没东西要传），failed 失败。
    启动游戏时的下载（down）不算。比对（eval）只在上传没成之后看：Steam 重新连上会先比对一遍，
    所有文件都和云端一致就不会再传，也不会再写 Upload complete，这时也算传完。"""
    state = 'none'
    uploading = False
    checking = False  # 上传没成之后的那次比对
    same = 0          # 这次比对里和云端一致的文件数
    tag = '[AppID %s]' % app_id
    for line in text.splitlines():
        if tag not in line:
            continue
        msg = line.split(tag, 1)[1].strip()
        start = re.match(r'Starting sync \(([^)]*)\)', msg)
        if start:
            kinds = start.group(1).split(',')
            uploading = 'up' in kinds or 'AC Exit' in kinds
            checking = 'eval' in kinds and state in ('syncing', 'failed')
            same = 0
            if uploading:
                state = 'syncing'
            continue
        if checking:
            if msg.startswith('File is in sync'):
                same += 1
            elif msg.startswith('Need to') or 'Failed' in msg:  # 还有要传、要下、要删的，不算
                checking = False
            elif msg.startswith('Eval complete'):
                checking = False
                if same:
                    state = 'ok'
            continue
        if not uploading:
            continue
        if msg.startswith('Upload complete in build list') or msg.startswith('Upload complete, result OK'):
            state = 'ok'
        elif (msg.startswith('Upload complete, result') or msg.startswith('Failed sync for')
              or msg.startswith('BYieldingBuildFileListToSync Failed')
              # 传完以后也会出现一条 Job Canceled，那种不算失败
              or (msg.startswith('Job Canceled') and state != 'ok')):
            state = 'failed'
    return state


class CloudWatch:
    """从创建的那一刻起看日志，之前的同步记录不算。要在关游戏之前创建。"""

    def __init__(self, app_id, path=None):
        self.app_id = app_id
        self.path = cloud_log_path() if path is None else path
        self.offset = self._size() if self.path else 0

    def _size(self):
        with open(self.path, 'rb') as f:
            return f.seek(0, 2)

    def state(self):
        """none / syncing / ok / failed；日志读不到返回 unknown。"""
        if not self.path:
            return 'unknown'
        try:
            data = b''
            offset = self.offset
            if self._size() < offset:  # 日志写满换了新文件，旧的那份改名叫 previous
                old = self.path[:-len('.txt')] + '.previous.txt'
                if os.path.isfile(old):
                    with open(old, 'rb') as f:
                        f.seek(offset)
                        data = f.read()
                offset = 0
            with open(self.path, 'rb') as f:
                f.seek(offset)
                data += f.read()
        except OSError:
            return 'unknown'
        return sync_state(data.decode('utf-8', 'replace'), self.app_id)


def window_hung(pid):
    """这个进程有没有“未响应”的可见窗口（和任务管理器的判断一样：5 秒没处理窗口消息）。"""
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsHungAppWindow.argtypes = [wintypes.HWND]
    found = []

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and user32.IsHungAppWindow(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(proc(visit), 0)
    return bool(found)


def _visible_windows(pid):
    """这个进程的可见窗口：[(窗口类名, 标题)]。只读系统记着的名字，不给窗口发消息，窗口卡死也不会跟着卡。"""
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    for fn in (user32.GetClassNameW, user32.GetWindowTextW):
        fn.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    found = []

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            name, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, 256)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append((name.value, title.value))
        return True

    user32.EnumWindows(proc(visit), 0)
    return found


def game_window_open(pid):
    """游戏主窗口出来没有。Unity 先把脚本环境准备好才开窗口，窗口出来以后接入才安全。"""
    return any(name == 'UnityWndClass' for name, _ in _visible_windows(pid))


def fatal_box(pid):
    """游戏弹的崩溃框标题（比如 Fatal error in GC），没有就是空字符串。这种框系统不算“未响应”，点确定游戏也就没了。"""
    for name, title in _visible_windows(pid):
        if name == '#32770' and title.lower().startswith('fatal error'):
            return title
    return ''


def close_windows(pid):
    """给这个进程的可见窗口发关闭消息，等于点窗口的叉，让游戏自己存档退出。返回发了几个窗口。"""
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    sent = []

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            sent.append(hwnd)
        return True

    user32.EnumWindows(proc(visit), 0)
    return len(sent)
