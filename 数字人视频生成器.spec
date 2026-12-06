# -*- mode: python ; coding: utf-8 -*-
import glob
from PyInstaller.utils.hooks import collect_all

# ===== 只打包「程序资源」，绝不打包作者 / 用户私有内容 =====
# 不打包：static/videos、static/audio、static/voices（用户音色；仅打包 voices/previews 试听）、static/covers/custom（用户常用封面）、
#        static/covers/previews（模板缩略图，运行时回退原图）、static/covers/legacy、
#        static/tmp_covers、static/mix_tmp、static/avatars/generated|uploads（用户形象）、
#        static/bgm 下用户曲库、data/（配置、视频库、发布账号、任务记录）
SEED_DATAS = [
    ('templates', 'templates'),
    ('static/css', 'static/css'),
    ('static/js', 'static/js'),
    ('static/img', 'static/img'),
    ('static/covers/h', 'static/covers/h'),
    ('static/covers/layered', 'static/covers/layered'),
    ('static/covers/presets.json', 'static/covers'),
    ('static/bgm/示例曲', 'static/bgm/示例曲'),
    ('static/bgm/卡点', 'static/bgm/卡点'),
    ('static/bgm/古风禅意', 'static/bgm/古风禅意'),
    ('static/bgm/氛围感', 'static/bgm/氛围感'),
    ('static/bgm/轻快vlog', 'static/bgm/轻快vlog'),
    ('static/bgm/知识沉稳', 'static/bgm/知识沉稳'),
    ('static/bgm/治愈钢琴', 'static/bgm/治愈钢琴'),
    ('static/voices/previews', 'static/voices/previews'),
    ('static/voices/zipvoice_builtin.json', 'static/voices'),
    ('static/bgm/使用说明.txt', 'static/bgm'),
    ('static/bgm/授权清单.txt', 'static/bgm'),
]
datas = list(SEED_DATAS)
for f in glob.glob('static/covers/*.jpg'):
    datas.append((f, 'static/covers'))
# ffmpeg/ffprobe 不捆绑（onefile 捆绑 console 子程序每次执行会闪黑框），
# 改为打包后复制到 exe 同目录，运行时用外部二进制（CREATE_NO_WINDOW 生效 → 无弹窗）
binaries = []
hiddenimports = []
tmp_ret = collect_all('webview')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('PIL')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('sherpa_onnx')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
hiddenimports += ['PIL._tkinter_finder', 'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageFont', 'core.cover_layers', 'core.local_asr', 'core.local_tts', 'core.venc']


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='短视频矩阵工具-奇异点AI实验室',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
)

