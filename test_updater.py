# -*- coding: utf-8 -*-
"""程序内更新的测试，不联网。运行：python -m pytest test_updater.py"""
import hashlib
import io
import json
import urllib.error

import pytest

import updater

BODY = b'MZ' + b'new' * 200000


def release(tag='v1.0.38', body=BODY, **asset):
    return {'tag_name': tag, 'assets': [dict({
        'name': 'TBHButler.exe', 'size': len(body), 'digest': 'sha256:' + hashlib.sha256(body).hexdigest(),
        'browser_download_url': updater.PAGE_PREFIX + 'download/%s/TBHButler.exe' % tag}, **asset)]}


NO_MANIFEST = urllib.error.HTTPError(updater.MANIFEST_URL, 404, 'x', {}, None)


def rig(tmp_path, data, body=BODY, version='1.0.37', manifest=NO_MANIFEST):
    """假的 GitHub：查询给 data，下载给 body；是异常就抛出来。"""
    exe, logs = tmp_path / '小管家.exe', []
    exe.write_bytes(b'old')

    def opener(req, timeout):
        got = {updater.LATEST_URL: data, updater.MANIFEST_URL: manifest}.get(req.full_url, body)
        if isinstance(got, Exception):
            raise got
        return io.BytesIO(got if isinstance(got, bytes) else json.dumps(got).encode())
    return updater.Updater(version, str(exe), logs.append, opener), exe, logs


def names(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir())


@pytest.mark.parametrize('tag,want', [('v1.0.36', (1, 0, 36)), ('1.2.3', (1, 2, 3)), ('v1.0.36-beta', None), ('', None), (None, None)])
def test_version_key(tag, want):
    assert updater.version_key(tag) == want


def test_update_replaces_exe_and_keeps_previous(tmp_path):
    u, exe, logs = rig(tmp_path, release())
    u.check().join()
    assert u.state == 'found' and len(logs) == 1 and exe.read_bytes() == b'old'   # 只提示，不自己动手
    u.install().join()
    assert u.state == 'ready', u.text
    assert exe.read_bytes() == BODY
    assert (tmp_path / '小管家-上一版.exe').read_bytes() == b'old'
    assert names(tmp_path) == ['小管家-上一版.exe', '小管家.exe']


@pytest.mark.parametrize('tag', ['v1.0.37', 'v1.0.9', 'v0.9.99'])
def test_same_or_older_is_latest(tmp_path, tag):
    u, _exe, logs = rig(tmp_path, release(tag))
    u.check().join()
    assert u.state == 'latest' and not logs and u.install() is None


@pytest.mark.parametrize('body,why', [(BODY[:-1] + b'x', '校验不对'), (BODY + b'x', '校验不对'), (BODY[:1000], '连不上|断'),
                                      (urllib.error.URLError('x'), '连不上')], ids=['改过一个字节', '多了', '断了', '连不上'])
def test_bad_download_changes_nothing_and_can_retry(tmp_path, body, why):
    u, exe, _logs = rig(tmp_path, release(), body)
    u.check().join()
    u.install().join()
    assert u.state == 'found' and any(w in u.text for w in why.split('|')), u.text
    assert exe.read_bytes() == b'old' and names(tmp_path) == ['小管家.exe']


def test_swap_failure_puts_old_one_back(tmp_path):
    exe = tmp_path / 'a.exe'
    exe.write_bytes(b'old')
    with pytest.raises(OSError):
        updater.swap(str(exe), str(tmp_path / 'missing.new'))
    assert exe.read_bytes() == b'old' and names(tmp_path) == ['a.exe']


@pytest.mark.parametrize('asset', [{'digest': None}, {'name': 'other.exe'}, {'browser_download_url': 'https://example.com/TBHButler.exe'},
                                   {'browser_download_url': 'https://github.com/someone/TBHButler/releases/download/v1/TBHButler.exe'}])
def test_unverifiable_release_is_only_announced(tmp_path, asset):
    u, exe, _logs = rig(tmp_path, release(**asset))
    u.check().join()
    assert u.state == 'found' and not u.can_install() and u.install() is None
    assert exe.read_bytes() == b'old'


def test_running_from_source_never_installs(tmp_path):
    u, _exe, _logs = rig(tmp_path, release())
    u.exe = ''
    u.check().join()
    assert u.state == 'found' and not u.can_install()


def test_auto_check_timing(tmp_path, monkeypatch):
    now, calls = [1000.0], []
    monkeypatch.setattr(updater.time, 'time', lambda: now[0])
    u, _exe, logs = rig(tmp_path, release('v1.0.37'))
    monkeypatch.setattr(u, '_run', lambda job: (calls.append(now[0]), job()))
    u.tick(False)
    assert not calls
    for _ in range(3):
        u.tick(True)
    now[0] += 23 * 3600
    u.tick(True)
    assert len(calls) == 1
    now[0] += 3600
    u.tick(True)
    assert len(calls) == 2


def test_failed_check_is_quiet_and_retries_in_an_hour(tmp_path, monkeypatch):
    now, calls = [1000.0], []
    monkeypatch.setattr(updater.time, 'time', lambda: now[0])
    u, _exe, logs = rig(tmp_path, urllib.error.HTTPError(updater.LATEST_URL, 403, 'x', {}, None))
    monkeypatch.setattr(u, '_run', lambda job: (calls.append(now[0]), job()))
    u.tick(True)
    assert u.state == 'failed' and '限制' in u.text and not logs
    now[0] += 3500
    u.tick(True)
    assert len(calls) == 1
    now[0] += 200
    u.tick(True)
    assert len(calls) == 2


def test_manifest_is_enough_when_api_is_rate_limited(tmp_path):
    out = tmp_path / 'release'
    out.mkdir()
    (out / 'TBHButler.exe').write_bytes(BODY)
    path = updater.make_manifest(str(out / 'TBHButler.exe'), '1.0.38')
    manifest = json.load(open(path, encoding='utf-8'))
    assert updater.parse_release(manifest) == updater.parse_release(release())
    u, exe, _logs = rig(tmp_path, urllib.error.HTTPError(updater.LATEST_URL, 403, 'x', {}, None), manifest=manifest)
    u.check().join()
    u.install().join()
    assert u.state == 'ready' and exe.read_bytes() == BODY


def test_broken_manifest_falls_back_to_api(tmp_path):
    u, _exe, _logs = rig(tmp_path, release(), manifest=b'<html>')
    u.check().join()
    assert u.state == 'found' and u.can_install()
