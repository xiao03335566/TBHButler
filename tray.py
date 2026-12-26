# -*- coding: utf-8 -*-
"""系统托盘图标，只用 Windows 自带接口，不加依赖。

图标和它的隐藏窗口放在单独的线程里。点击和菜单只往 events 里放一个名字
（show、start、stop、quit），由界面线程来取，不在这个线程里碰界面。
"""
import ctypes
import queue
import threading
from ctypes import wintypes

WINDOW_CLASS = 'TBHButlerTray'
MENU = [(1, '显示窗口', 'show'), (0, '', ''), (2, '开始', 'start'), (3, '停止', 'stop'), (0, '', ''), (4, '退出', 'quit')]

WM_CLOSE, WM_DESTROY, WM_NULL = 0x10, 0x02, 0x00
WM_LBUTTONUP, WM_RBUTTONUP = 0x202, 0x205
WM_ICON = 0x8001      # 图标上的鼠标动作
WM_SHOW_APP = 0x8002  # 又打开了一个小管家：让藏着的这个自己出来
WM_HIDE_ICON = 0x8003
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 16
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASS(ctypes.Structure):
    _fields_ = [('style', wintypes.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', ctypes.c_int),
                ('cbWndExtra', ctypes.c_int), ('hInstance', wintypes.HINSTANCE), ('hIcon', wintypes.HICON),
                ('hCursor', wintypes.HANDLE), ('hbrBackground', wintypes.HBRUSH),
                ('lpszMenuName', wintypes.LPCWSTR), ('lpszClassName', wintypes.LPCWSTR)]


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('hWnd', wintypes.HWND), ('uID', wintypes.UINT), ('uFlags', wintypes.UINT),
                ('uCallbackMessage', wintypes.UINT), ('hIcon', wintypes.HICON), ('szTip', wintypes.WCHAR * 128),
                ('dwState', wintypes.DWORD), ('dwStateMask', wintypes.DWORD), ('szInfo', wintypes.WCHAR * 256),
                ('uVersion', wintypes.UINT), ('szInfoTitle', wintypes.WCHAR * 64), ('dwInfoFlags', wintypes.DWORD),
                ('guidItem', ctypes.c_byte * 16), ('hBalloonIcon', wintypes.HICON)]


def _load():
    # 自己开一份，参数类型不影响别处用的 ctypes.windll
    u, s, k = ctypes.WinDLL('user32', use_last_error=True), ctypes.WinDLL('shell32'), ctypes.WinDLL('kernel32')
    H, UINT, W, L = wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    for f, res, args in (
            (k.GetModuleHandleW, wintypes.HMODULE, [wintypes.LPCWSTR]),
            (s.Shell_NotifyIconW, wintypes.BOOL, [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATA)]),
            (u.RegisterClassW, wintypes.ATOM, [ctypes.POINTER(WNDCLASS)]),
            (u.CreateWindowExW, H, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + [ctypes.c_int] * 4 +
             [H, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]),
            (u.DefWindowProcW, LRESULT, [H, UINT, W, L]),
            (u.DestroyWindow, wintypes.BOOL, [H]),
            (u.PostMessageW, wintypes.BOOL, [H, UINT, W, L]),
            (u.PostQuitMessage, None, [ctypes.c_int]),
            (u.GetMessageW, ctypes.c_int, [ctypes.POINTER(wintypes.MSG), H, UINT, UINT]),
            (u.DispatchMessageW, LRESULT, [ctypes.POINTER(wintypes.MSG)]),
            (u.RegisterWindowMessageW, UINT, [wintypes.LPCWSTR]),
            (u.FindWindowW, H, [wintypes.LPCWSTR, wintypes.LPCWSTR]),
            (u.GetWindowThreadProcessId, wintypes.DWORD, [H, ctypes.POINTER(wintypes.DWORD)]),
            (u.AllowSetForegroundWindow, wintypes.BOOL, [wintypes.DWORD]),
            (u.SetForegroundWindow, wintypes.BOOL, [H]),
            (u.LoadImageW, wintypes.HANDLE, [wintypes.HINSTANCE, wintypes.LPCWSTR, UINT, ctypes.c_int, ctypes.c_int, UINT]),
            (u.LoadIconW, wintypes.HICON, [wintypes.HINSTANCE, ctypes.c_void_p]),
            (u.GetSystemMetrics, ctypes.c_int, [ctypes.c_int]),
            (u.GetCursorPos, wintypes.BOOL, [ctypes.POINTER(wintypes.POINT)]),
            (u.CreatePopupMenu, wintypes.HMENU, []),
            (u.AppendMenuW, wintypes.BOOL, [wintypes.HMENU, UINT, ctypes.c_size_t, wintypes.LPCWSTR]),
            (u.TrackPopupMenu, ctypes.c_int, [wintypes.HMENU, UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, H, wintypes.LPVOID]),
            (u.DestroyMenu, wintypes.BOOL, [wintypes.HMENU])):
        f.restype, f.argtypes = res, args
    return u, s, k


def show_hidden_app():
    """已经有一个小管家藏在托盘里：叫它出来，返回 True，这次就不用再开一个。"""
    try:
        u, _, _ = _load()
        hwnd = u.FindWindowW(WINDOW_CLASS, None)
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        u.AllowSetForegroundWindow(pid.value)
        return bool(u.PostMessageW(hwnd, WM_SHOW_APP, 0, 0))
    except Exception:
        return False


class Tray:
    """show() 放出图标，成功才返回 True；hide() 收掉。两个都在界面线程里调。"""

    def __init__(self, tip, icon_path):
        self.tip, self.icon_path = tip, icon_path
        self.events = queue.Queue()
        self.hwnd = None
        self.thread = None
        self.told = False

    def show(self):
        if self.hwnd:
            return True
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self.thread.start()
        ready.wait(5)
        return bool(self.hwnd)

    def hide(self):
        hwnd, thread = self.hwnd, self.thread
        if hwnd:
            self.u.PostMessageW(hwnd, WM_HIDE_ICON, 0, 0)
            thread.join(3)

    def _icon_data(self, hwnd):
        nid = NOTIFYICONDATA()
        nid.cbSize = ctypes.sizeof(nid)
        nid.hWnd, nid.uID = hwnd, 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_ICON
        size = self.u.GetSystemMetrics(49)   # 小图标的边长，跟着缩放走
        nid.hIcon = self.u.LoadImageW(None, self.icon_path, 1, size, size, 0x10) or self.u.LoadIconW(None, 32512)
        nid.szTip = self.tip[:127]
        return nid

    def _menu(self, hwnd):
        u, menu, at = self.u, self.u.CreatePopupMenu(), wintypes.POINT()
        for cmd, text, _ in MENU:
            u.AppendMenuW(menu, 0 if cmd else 0x800, cmd, text or None)
        u.GetCursorPos(ctypes.byref(at))
        u.SetForegroundWindow(hwnd)   # 不这样，点别处菜单收不回去
        cmd = u.TrackPopupMenu(menu, 0x100 | 0x2, at.x, at.y, 0, hwnd, None)
        u.PostMessageW(hwnd, WM_NULL, 0, 0)
        u.DestroyMenu(menu)
        for item, _, name in MENU:
            if cmd and item == cmd:
                self.events.put(name)

    def _run(self, ready):
        try:
            self.u, s, k = _load()
            u = self.u
            taskbar_created = u.RegisterWindowMessageW('TaskbarCreated')
            nid = None

            def proc(hwnd, msg, wp, lp):
                try:
                    if msg == WM_ICON and lp & 0xffff == WM_LBUTTONUP or msg == WM_SHOW_APP:
                        self.events.put('show')
                    elif msg == WM_ICON and lp & 0xffff == WM_RBUTTONUP:
                        self._menu(hwnd)
                    elif msg == taskbar_created and nid:   # 资源管理器重启过，图标要重新放
                        nid.uFlags &= ~NIF_INFO
                        s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
                    elif msg == WM_CLOSE:   # 外面要关程序：走正常退出，不能只丢了图标
                        self.events.put('quit')
                        return 0
                    elif msg == WM_HIDE_ICON:
                        u.DestroyWindow(hwnd)
                        return 0
                    elif msg == WM_DESTROY:
                        u.PostQuitMessage(0)
                        return 0
                except Exception:
                    pass
                return u.DefWindowProcW(hwnd, msg, wp, lp)

            keep = WNDPROC(proc)   # 要留到消息循环结束
            wc = WNDCLASS(lpfnWndProc=keep, hInstance=k.GetModuleHandleW(None), lpszClassName=WINDOW_CLASS)
            u.UnregisterClassW(WINDOW_CLASS, wintypes.HINSTANCE(wc.hInstance))   # 上一次的回调已经没了，不能沿用
            if not u.RegisterClassW(ctypes.byref(wc)):
                return
            # 普通的隐藏窗口：仅收消息的窗口收不到 TaskbarCreated
            hwnd = u.CreateWindowExW(0, WINDOW_CLASS, None, 0, 0, 0, 0, 0, None, None, wc.hInstance, None)
            if not hwnd:
                return
            nid = self._icon_data(hwnd)
            if not self.told:   # 新图标常被 Windows 收进“^”里，第一次说一声，免得以为程序关了
                nid.uFlags |= NIF_INFO
                nid.szInfoTitle, nid.szInfo = 'TBH小管家还在运行', '点托盘图标打开窗口，右键可以开始、停止、退出。'
            if not s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                u.DestroyWindow(hwnd)
                return
            self.told = True
            self.hwnd = hwnd
            ready.set()
            msg = wintypes.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.DispatchMessageW(ctypes.byref(msg))
            s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass
        finally:
            self.hwnd = None
            ready.set()
