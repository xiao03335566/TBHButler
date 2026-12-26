# -*- coding: utf-8 -*-
"""托盘图标的测试，会真的在任务栏右下角闪一下图标。运行：python -m pytest test_tray.py"""
import ctypes
import os
import time

import pytest

import tray

ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app.ico')


@pytest.fixture
def icon(monkeypatch):
    # 换个窗口名，不碰正在用的小管家
    monkeypatch.setattr(tray, 'WINDOW_CLASS', 'TBHButlerTrayTest')
    t = tray.Tray('托盘测试', ICON)
    t.told = True   # 不弹通知
    yield t
    t.hide()


def taken(t, seconds=2):
    try:
        return t.events.get(timeout=seconds)
    except tray.queue.Empty:
        return None


def test_show_and_hide_again(icon):
    for _ in range(2):
        assert icon.show() and icon.show()
        icon.hide()
        assert icon.hwnd is None and not icon.thread.is_alive()


def test_click_and_second_launch_bring_window_back(icon):
    assert not tray.show_hidden_app()   # 没藏着就照常打开
    icon.show()
    icon.u.PostMessageW(icon.hwnd, tray.WM_ICON, 0, tray.WM_LBUTTONUP)
    assert taken(icon) == 'show'
    assert tray.show_hidden_app()
    assert taken(icon) == 'show'


def test_close_from_outside_quits(icon):
    icon.show()
    icon.u.PostMessageW(icon.hwnd, tray.WM_CLOSE, 0, 0)
    assert taken(icon) == 'quit'
    assert icon.hwnd   # 图标留到程序真的退出


def test_icon_comes_back_after_explorer_restart(icon, monkeypatch):
    icon.show()
    icon.u.PostMessageW(icon.hwnd, icon.u.RegisterWindowMessageW('TaskbarCreated'), 0, 0)
    time.sleep(0.3)
    assert icon.hwnd and icon.thread.is_alive()


@pytest.mark.parametrize('on,ok,hidden', [(True, True, True), (False, True, False), (True, False, False)])
def test_minimize(on, ok, hidden):
    """勾了才藏；图标放不出来时不能藏，不然窗口就找不回来了。"""
    import tbh_butler

    class App:
        vars = {'minimizeToTray': type('V', (), {'get': lambda s: on})()}
        tray = type('T', (), {'show': lambda s: ok})()
        gone = False

        def state(self):
            return 'iconic'

        def withdraw(self):
            self.gone = True
    app = App()
    tbh_butler.App.on_minimize(app, type('E', (), {'widget': app})())
    assert app.gone is hidden
