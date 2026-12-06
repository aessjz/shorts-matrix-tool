# -*- coding: utf-8 -*-
"""在线更新：检查 version.json → 后台下载（断点续传+进度）→ sha256 校验 → 拉起替换助手 → 重启

设计原则：
- 只替换 exe 本体，以及由 _ensure_seed 同步的程序资源；用户数据目录一律不碰
- 下载、校验都在临时缓存目录，安装目录只接受已验证的完整文件
- 替换失败自动回滚备份（.old）
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

import requests

from . import config as cfgmod
from .version import APP_VERSION, APP_NAME

_UA = {"User-Agent": "DVR-Updater/1.0"}

_STATE = {
    "phase": "idle",        # idle / checking / downloading / verifying / ready / applying / failed
    "current": APP_VERSION,
    "latest": "",
    "notes": "",
    "size": 0,
    "downloaded": 0,
    "speed": 0,
    "percent": 0,
    "error": "",
    "url": "",
    "checked_at": 0,
    "target": "",
}

_lock = threading.Lock()
_cancel = threading.Event()
_thread = None


# ---------- 基础 ----------

def cache_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "DigitalHumanUpdater")
    os.makedirs(d, exist_ok=True)
    return d


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def target_exe():
    """当前运行的可执行文件；源码模式返空（不支持自替换）"""
    return os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else ""


def version_tuple(v):
    parts = []
    for p in str(v or "").replace("v", "").replace("V", "").split("."):
        num = ""
        for ch in p:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def is_newer(latest, current=None):
    return version_tuple(latest) > version_tuple(current or APP_VERSION)


def state():
    with _lock:
        return dict(_STATE)


def _set(**kw):
    with _lock:
        _STATE.update(kw)


def _fail(msg):
    _set(phase="failed", error=str(msg))


def valid_url(u):
    u = (u or "").strip()
    if u.startswith("http://") or u.startswith("https://"):
        return u
    return ""


def update_url():
    return valid_url((cfgmod.load() or {}).get("update_url", ""))


# ---------- 检查 ----------

def check(url=None, timeout=15):
    """读取远端 version.json，与本地版本比对；失败抛出可读错误"""
    u = valid_url(url or update_url())
    if not u:
        raise RuntimeError("未配置更新源地址：请到「设置 → 软件更新」填写 version.json 地址")
    _set(phase="checking", error="", update_url=u)
    t0 = time.time()
    r = requests.get(u, headers=_UA, timeout=timeout)
    r.raise_for_status()
    try:
        data = r.json()
    except Exception:
        raise RuntimeError("更新清单格式不正确（需要 JSON）")
    latest = str(data.get("latest") or data.get("version") or "").strip()
    if not latest:
        raise RuntimeError("更新清单缺少 latest 版本号")
    file_url = str(data.get("url") or "").strip()
    if file_url and not file_url.startswith("http"):
        file_url = u.rsplit("/", 1)[0] + "/" + file_url.lstrip("./")
    info = {
        "ok": True,
        "current": APP_VERSION,
        "latest": latest,
        "has_update": is_newer(latest),
        "notes": str(data.get("notes") or ""),
        "size": int(data.get("size") or 0),
        "sha256": str(data.get("sha256") or "").lower(),
        "url": file_url,
        "mandatory": bool(data.get("mandatory")),
        "min_version": str(data.get("min_version") or ""),
        "release_date": str(data.get("release_date") or ""),
        "channel": str(data.get("channel") or "stable"),
    }
    _set(phase="idle", latest=latest, notes=info["notes"], size=info["size"],
         url=file_url, checked_at=int(t0), error="", percent=0, downloaded=0, speed=0)
    return info


# ---------- 下载 ----------

def _sha256(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _download_worker(url, size, sha256, dest):
    part = dest + ".part"
    try:
        existing = os.path.getsize(part) if os.path.exists(part) else 0
        if size and existing > size:
            os.remove(part)
            existing = 0
        headers = dict(_UA)
        if existing:
            headers["Range"] = "bytes=%d-" % existing
        t_start = time.time()
        base_bytes = existing
        with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as r:
            if r.status_code == 416:  # 已有的 part 已完整
                if os.path.exists(part) and (not size or os.path.getsize(part) == size):
                    os.replace(part, dest)
                    _set(phase="ready", downloaded=size or os.path.getsize(dest), percent=100)
                    return _verify_and_finish(dest, size, sha256)
                os.remove(part)
                raise RuntimeError("断点续传失败，请重试")
            r.raise_for_status()
            mode = "ab" if existing and r.status_code == 206 else "wb"
            if mode == "wb":
                base_bytes = 0
            total = size or int(r.headers.get("Content-Length") or 0) + base_bytes
            done = base_bytes
            with open(part, mode) as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if _cancel.is_set():
                        _set(phase="idle", error="已取消下载")
                        return
                    if not chunk:
                        continue
                    f.write(chunk)
                    done += len(chunk)
                    el = max(0.2, time.time() - t_start)
                    sp = int((done - base_bytes) / el)
                    pct = int(done * 100 / total) if total else 0
                    _set(downloaded=done, size=total, speed=sp, percent=min(99, pct))
        if size and os.path.getsize(part) != size:
            os.remove(part)
            raise RuntimeError("下载大小与清单不一致（可能网络中断），请重试")
        os.replace(part, dest)
        _set(phase="verifying", percent=100)
        _verify_and_finish(dest, size, sha256)
    except Exception as e:
        try:
            if os.path.exists(part + ".bad"):
                os.remove(part + ".bad")
        except Exception:
            pass
        _fail("下载失败：%s" % e)


def _verify_and_finish(path, size, sha256):
    try:
        if sha256:
            h = _sha256(path)
            if h != sha256.lower():
                os.remove(path)
                _fail("文件校验失败（sha256 不匹配），已删除下载文件，请重试")
                return
        if size and os.path.getsize(path) != size:
            os.remove(path)
            _fail("文件大小校验失败，请重试")
            return
        _set(phase="ready", target=path, error="", percent=100, downloaded=size or os.path.getsize(path))
    except Exception as e:
        _fail("校验失败：%s" % e)


def start_download(url=None, size=0, sha256="", latest=""):
    global _thread
    if _thread and _thread.is_alive():
        return {"ok": False, "error": "已有下载正在进行"}
    st = state()
    u = valid_url(url or st.get("url") or "")
    if not u:
        return {"ok": False, "error": "没有可下载的更新地址，请先检查更新"}
    size = int(size or st.get("size") or 0)
    sha256 = (sha256 or "").strip().lower()
    latest = latest or st.get("latest") or "new"
    dest = os.path.join(cache_dir(), "%s-%s.exe" % (APP_NAME, latest))
    _cancel.clear()
    _set(phase="downloading", url=u, size=size, downloaded=0, percent=0, speed=0, error="", target="")
    _thread = threading.Thread(target=_download_worker, args=(u, size, sha256, dest), daemon=True)
    _thread.start()
    return {"ok": True, "dest": dest}


def cancel():
    _cancel.set()
    return {"ok": True}


# ---------- 应用更新 ----------

_PS1_TEMPLATE = """$ErrorActionPreference = 'Stop'
$procId = {pid}
$target = '{target}'
$new = '{new}'
$old = $target + '.old'
$res = Join-Path $PSScriptRoot 'update_result.txt'
$log = Join-Path $PSScriptRoot 'apply_update.log'
function Log($m) {{ try {{ Add-Content -LiteralPath $log -Value ((Get-Date -Format 'HH:mm:ss') + ' ' + $m) -Encoding UTF8 }} catch {{}} }}
try {{
  Log 'wait process exit'
  while (Get-Process -Id $procId -ErrorAction SilentlyContinue) {{ Start-Sleep -Milliseconds 500 }}
  Start-Sleep -Milliseconds 900
  Log 'backup old exe'
  if (Test-Path -LiteralPath $target) {{ Copy-Item -LiteralPath $target -Destination $old -Force }}
  Log 'replace exe'
  $ok = $false
  for ($i = 0; $i -lt 10; $i++) {{
    try {{ Move-Item -LiteralPath $new -Destination $target -Force; $ok = $true; break }}
    catch {{ Log ('move fail ' + $i + ': ' + $_.Exception.Message); Start-Sleep -Milliseconds 900 }}
  }}
  if (-not $ok) {{ throw 'Move-Item failed after retries' }}
  Set-Content -LiteralPath $res -Value 'ok' -Encoding UTF8
  Log 'start new exe'
  $sdir = Split-Path -Path $target
  $rc = 1
  for ($i = 0; $i -lt 3; $i++) {{
    try {{
      $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = ('"' + $target + '"'); CurrentDirectory = $sdir }}
      $rc = [int]$r.ReturnValue
      if ($rc -eq 0) {{ Log ('started pid=' + $r.ProcessId); break }}
    }} catch {{ Log ('cim fail ' + $i + ': ' + $_.Exception.Message) }}
    Start-Sleep -Seconds 1
  }}
  if ($rc -ne 0) {{
    Log 'cim failed, fallback Start-Process'
    Start-Process -FilePath $target -WorkingDirectory $sdir
  }}
  Log 'done'
}} catch {{
  Log ('ERROR ' + $_.Exception.Message)
  if (Test-Path -LiteralPath $old) {{ Copy-Item -LiteralPath $old -Destination $target -Force -ErrorAction SilentlyContinue }}
  Set-Content -LiteralPath $res -Value ('fail:' + $_.Exception.Message) -Encoding UTF8
}}
"""

_BAT_TEMPLATE = r"""@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0apply_update.ps1" >nul 2>&1
del "%~f0" >nul 2>nul
"""


def apply_update(quit_callback=None):
    """生成替换助手（bat + ps1）并拉起；成功后由调用方退出主进程"""
    st = state()
    new_exe = st.get("target") or ""
    tgt = target_exe()
    if not tgt:
        return {"ok": False, "error": "源码运行模式不支持自动替换，请用打包后的 exe 测试"}
    if not new_exe or not os.path.exists(new_exe):
        return {"ok": False, "error": "还没有下载完成的更新包"}
    cache = cache_dir()
    ps1 = os.path.join(cache, "apply_update.ps1")
    bat = os.path.join(cache, "apply_update.bat")
    try:
        with open(ps1, "w", encoding="utf-8-sig") as f:
            f.write(_PS1_TEMPLATE.format(pid=os.getpid(), target=tgt, new=new_exe))
        with open(bat, "w", encoding="utf-8-sig") as f:
            f.write(_BAT_TEMPLATE)
        _ = bat  # 保留 bat 供手动排查
    except Exception as e:
        return {"ok": False, "error": "生成替换脚本失败：%s" % e}
    _set(phase="applying")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-WindowStyle", "Hidden", "-File", ps1], close_fds=True,
                         creationflags=0x08000000,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except Exception as e:
        _set(phase="ready", error="")
        return {"ok": False, "error": "无法启动替换程序：%s" % e}
    return {"ok": True, "restart": True}


def last_result():
    """读取上次替换结果（助手写入 update_result.txt），并清理"""
    p = os.path.join(cache_dir(), "update_result.txt")
    if not os.path.exists(p):
        return {"has": False}
    try:
        txt = open(p, "r", encoding="utf-8", errors="replace").read().strip()
    except Exception:
        txt = ""
    try:
        os.remove(p)
    except Exception:
        pass
    return {"has": True, "ok": txt == "ok", "detail": txt}


# ---------- 自动检查 ----------

def auto_check_loop(stop_event):
    """启动 8 秒后静默检查一次，之后每 6 小时一次（仅记录状态，不弹窗）"""
    if stop_event.wait(8):
        return
    while not stop_event.is_set():
        try:
            cfg = cfgmod.load()
            if cfg.get("update_auto", True) and valid_url(cfg.get("update_url", "")):
                check()
        except Exception:
            pass
        if stop_event.wait(6 * 3600):
            return
