# -*- coding: utf-8 -*-
"""配置管理：读取/保存 data/config.json"""
import json
import os
import sys
import threading


def _app_dir():
    """数据根目录：exe 所在目录（打包版）/ 脚本所在目录（源码版）"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = _app_dir()
# 只读种子资源目录：打包后为 PyInstaller 解压区（_MEIPASS），源码版与 BASE_DIR 相同
RES_DIR = getattr(sys, "_MEIPASS", None) or BASE_DIR
DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
_lock = threading.Lock()

DEFAULTS = {
    # ---- 阿里云百炼接入 ----
    "api_key": "",            # 百炼 API Key（sk- 开头）
    "workspace_id": "",       # 业务空间 ID（使用新版业务空间域名时必填）
    "region": "cn-beijing",   # 地域：cn-beijing / ap-southeast-1 / us-east-1 / eu-central-1
    "use_workspace_domain": False,  # True=使用 https://{workspace}.{region}.maas.aliyuncs.com
    # ---- 语音合成 TTS ----
    "tts_model": "cosyvoice-v3-flash",   # cosyvoice-v3-flash / cosyvoice-v3-plus / cosyvoice-v2 ...
    "tts_voice": "longanyang",           # 系统音色或声音复刻音色ID
    "tts_rate": 1.0,                     # 语速 0.5~2.0
    # ---- 本地声音克隆（ZipVoice，默认引擎）----
    "voice_clone_engine": "zipvoice",    # zipvoice=本地默认；cosyvoice=阿里云复刻
    "zipvoice_num_steps": 4,             # 蒸馏版最佳步数
    "zipvoice_guidance_scale": 2.0,      # 音色贴合与稳定性平衡
    "zipvoice_candidates": 3,            # 每次生成 3 条，选最稳的一条
    "zipvoice_threads": 4,               # CPU 线程；4~6 线程在主流 i5 上最快
    "zipvoice_peak_dbfs": -3.0,          # 输出峰值留 3dB 余量
    "zipvoice_speed": 1.0,               # 克隆语速
    # ---- 数字人视频 ----
    "video_model": "wan2.5-i2v-preview",  # wan2.5-i2v-preview / wan2.6-i2v-flash / wan2.6-i2v
    "video_provider": "aliyun",           # 视频生成引擎：aliyun（万相）/ kling（可灵）
    "kling_api_key": "",                  # 可灵开发者平台 app_id（JWT iss）
    "kling_api_secret": "",               # 可灵开发者平台 api_secret
    "kling_base_url": "https://api.klingai.com",
    "kling_model": "kling-v1-avatar",     # 可灵数字人模型名（开通后按平台实际模型名校准）
    "video_resolution": "720P",           # 480P / 720P / 1080P
    "video_duration": 10,                 # 秒：wan2.5 为 5 或 10；wan2.6 为 5/10/15
    "prompt_extend": False,   # 关闭系统扩写提示词，避免动作/口型被夸大
    "watermark": False,
    "video_cfg": 1.5,          # 生成引导强度：调低让口型/动作更平和自然（范围 0~10，默认 5）
    "video_seed": 0,           # 固定随机种子（0=随机），同一文案可复现同一条
    "video_prompt": "人物平静自然地讲话，嘴巴只是微微开合，嘴唇张合幅度很小很轻，口型松弛柔和地跟随语音，不要张大嘴，表情平淡自然，头部和身体几乎不动，保持肩部以上构图，画面写实清晰，不要出现任何文字或水印。",
    # ---- 形象生成（文生图）----
    "image_model": "wan2.5-t2i-preview",  # wan2.5-t2i-preview / wan2.6-t2i ...
    "image_size": "1024*1024",
    # ---- 本地字幕（离线 ASR）----
    "asr_mode": "auto",       # auto=本地优先、失败回退云端；local=仅本地；cloud=仅云端
    "local_asr_threads": 2,   # 本地识别 CPU 线程数
    "local_asr_model_dir": "",  # 留空=软件目录 models/asr/paraformer-zh-2024-03-09
    "subtitle_industry": "general",  # 字幕专业词库：general/psychology/restaurant/...
    # ---- 其它 ----
    "demo_mode": False,   # 模拟模式：不调用真实 API，仅用于无 Key 时体验完整流程
    "video_save_dir": "", # 兼容旧版：数字人另存目录（设置页已移除）
    "video_library_dir": "", # 视频库根目录：空=软件目录 static\videos；可指向任意本地文件夹
    "port": 8787,
    # ---- 授权 ----
    "first_run_ts": 0,      # 首次启动时间戳（试用期起算点）
    "trial_server_start_ts": 0,  # 云端首见时间（防重置）
    "last_trusted_ts": 0,   # 上次可信时间（防时钟回拨）
    "trial_used_sec": 0,    # 兼容旧字段（已不再限制）
    "license_code": "",     # 旧字段，兼容历史配置
    "license_tier": "",     # 旧字段
    "license_expire_ts": 0, # 旧字段
    "license_token": "",    # 新版 Ed25519 授权票据
    "license_key": "",      # 用户授权码（个人版2台/团队版15台）
    "license_plan": "",
    "license_edition": "",
    # ---- 授权云服务 ----
    "license_server_url": "",      # 例如 https://license.example.com
    "license_admin_token": "",     # 仅管理方本机填写，不进出厂配置
    "license_server_timeout": 6,
    # ---- 在线更新 ----
    "update_url": "",             # 更新清单地址（version.json），留空则需手动配置
    "update_channel": "stable",   # 更新通道：stable / beta
    "update_auto": True,          # 启动后自动静默检查
    "update_last_check_ts": 0,    # 上次检查时间
    # ---- 管理员模式（仅管理方本机开启；用户端默认关闭，管理页与配置项不显示） ----
    "admin_mode": False,
    "admin_machine_id": "",  # 仅管理方本机设备码，防止把管理员配置复制到用户电脑解锁
}

# 管理员登录口令（仅本机校验，不在界面上展示）
ADMIN_PWD = "pojun2026"

# 出厂配置：不含用户个人数据，只含管理方预置的运行参数
FACTORY_KEYS = (
    "api_key", "workspace_id", "region", "use_workspace_domain",
    "tts_model", "tts_voice", "tts_rate",
    "voice_clone_engine", "zipvoice_num_steps", "zipvoice_guidance_scale",
    "zipvoice_candidates", "zipvoice_threads", "zipvoice_peak_dbfs", "zipvoice_speed",
    "video_model", "video_provider", "kling_api_key", "kling_api_secret",
    "kling_base_url", "kling_model", "video_resolution", "video_duration",
    "prompt_extend", "watermark", "video_cfg", "video_seed", "video_prompt",
    "image_model", "image_size", "demo_mode",
    "asr_mode", "local_asr_threads", "local_asr_model_dir", "subtitle_industry",
    "license_server_url", "license_server_timeout",
    "update_url", "update_channel", "update_auto",
)

FACTORY_PATH = os.path.join(DATA_DIR, "factory.json")


def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def load():
    ensure_data_dir()
    if not os.path.exists(CONFIG_PATH):
        # 首次安装：若随包放置了出厂配置（data/factory.json），先以它为基底
        base = dict(DEFAULTS)
        if os.path.exists(FACTORY_PATH):
            try:
                with open(FACTORY_PATH, "r", encoding="utf-8") as f:
                    fac = json.load(f)
                if isinstance(fac, dict):
                    for k, v in fac.items():
                        if k in DEFAULTS:
                            base[k] = v
            except Exception:
                pass
        save(base)
        return base
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    merged = dict(DEFAULTS)
    merged.update(data)
    return merged


def save(cfg):
    ensure_data_dir()
    with _lock:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)


def update(patch):
    cfg = load()
    for k, v in patch.items():
        if k in DEFAULTS:
            cfg[k] = v
    save(cfg)
    return cfg


def export_factory():
    """把当前运行参数（不含授权/端口/个人数据）写成 data/factory.json，供分发包首次安装使用"""
    ensure_data_dir()
    cfg = load()
    fac = {k: cfg.get(k, DEFAULTS[k]) for k in FACTORY_KEYS}
    with _lock:
        with open(FACTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(fac, f, ensure_ascii=False, indent=2)
    return FACTORY_PATH
