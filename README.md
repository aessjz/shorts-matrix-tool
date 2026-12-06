# 短视频矩阵工具 · 奇异点AI实验室

> Windows 桌面端批量短视频生产工具：多维混剪、数字人、字幕、封面、多平台批量发布，一套流程把「出片 → 发布」跑完。

![版本](https://img.shields.io/badge/version-1.6.86-blue)
![平台](https://img.shields.io/badge/platform-Windows%2010%2F11-lightgrey)
![协议](https://img.shields.io/badge/license-MIT-green)

[![下载安装版 exe](https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-%E5%AE%89%E8%A3%85%E7%89%88%20exe%20905MB-2563eb?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/aessjz/shorts-matrix-tool/releases/download/v1.6.86/SingularityAIClipTool-1.6.86-Setup.exe)

---

## 一、本次更新

- **免费矩阵工具**，越用效率越高
- **永久免费，永久更新**，无需充值算力或消耗 token，是真正意义上的免费矩阵工具
- **懒人混剪**：通过行业自动匹配剪辑节奏、BGM、字幕、封面，可一天生成数千条视频
- **高级混剪**：完全自定义。如果你有自己的视频逻辑和创意，那么高级剪辑中可以从封面、到音乐、到视频分段等等，提供完全的自定义功能，保证视频产量和质量都可以完全按照自己的意愿来
- **声音克隆**：除输入文案、录制声音外，还可以无限克隆音色、无限生成克隆声音
- **机器要求**：经测试，所有办公类型的电脑均可运行

---

## 二、下载最新版

**👉 [点这里直接下载安装程序（905 MB，exe）](https://github.com/aessjz/shorts-matrix-tool/releases/download/v1.6.86/SingularityAIClipTool-1.6.86-Setup.exe)**

下载的是一个 exe，双击 → 选个目录 → 点「解压」→ 自动启动软件。**不用装 Python、不用装 ffmpeg、不用配置任何环境**：视频合成引擎（ffmpeg / ffprobe）、字幕识别模型、声音克隆模型已经全部打包在里面。

- **安装版（推荐）** `SingularityAIClipTool-1.6.86-Setup.exe`（905 MB）：一个 exe 搞定，双击解压即用
- **便携版** `ShortsMatrixTool-1.6.86-Portable.zip`（907 MB）：免安装，适合放 U 盘或换机携带，内容与安装版完全相同
- 默认解压到 `%LOCALAPPDATA%\SingularityAIClipTool`（即 `C:\Users\你的用户名\AppData\Local\...`），可以自己改，但不要选 `C:\Program Files` 这类需要管理员权限的目录
- 首次启动会在程序目录自动生成 `data/`、`static/` 等运行目录
- 系统要求：Windows 10 / 11 64 位，建议 8GB 内存、5GB 可用空间；Win11 与较新的 Win10 自带 WebView2

> 源码在本仓库，成品安装在 Releases 页面。两者是同一份代码。

---

## 三、功能

**生产**
- 多维混剪：多素材、多节奏、多转场，批量出片
- 数字人：形象 + 语音驱动口播
- 字幕：自动识别、行业词库、样式模板
- 封面：模板化封面、批量生成
- 背景音乐：按内容类型智能配乐
- 声音克隆：单条录音即可复刻音色，可无限克隆音色、无限生成克隆声音

**发布**
- 一次勾选，批量投放到 15 个主流平台
- 抖音 / 小红书 / B站 / 视频号 / 头条号等
- 平台登录在软件内弹窗完成，不弹外部浏览器
- 发布任务后台排队执行，可查看进度与结果

**管理**
- 视频库、音色库、任务队列
- 授权状态、订单记录
- 管理员数据看板（使用时长、任务量、成功率）

---

## 四、从源码运行

```bash
# 1. 克隆
git clone https://github.com/<你的账号>/shorts-matrix-tool.git
cd shorts-matrix-tool

# 2. 安装依赖（Python 3.10+）
pip install -r requirements.txt

# 3. 准备 FFmpeg
#    把 ffmpeg.exe、ffprobe.exe 放到 tools/ 目录（仓库不包含这两个二进制）

# 4. 启动
python app.py
# 默认 http://127.0.0.1:8787
```

> 数字人、语音识别等功能需要额外的模型文件与云端 API Key，在软件「设置」页填写。没有 Key 时可以开启模拟模式走通流程。

---

## 五、打包成 exe

```bash
python -m PyInstaller --noconfirm 奇异点AI多维剪辑工具.spec
# 产物：dist/奇异点AI多维剪辑工具.exe
```

授权码生成器：

```bash
python -m PyInstaller --noconfirm 授权码生成器.spec
```

---

## 六、授权服务端（可选）

`license_server/` 是一套独立的 Flask 授权服务，负责授权码签发、订单与设备台账。

```bash
cd license_server
pip install -r requirements.txt
python -m license_server.app     # 默认 8790
```

**注意：仓库不包含密钥与数据库。**

- `license_server/keys/private_seed.hex`：签发私钥，必须自行生成并只保存在服务器
- `license_server/data/license.db`：授权与订单数据

自行部署时请先生成自己的 Ed25519 密钥对，并把公钥写回 `core/license_token.py` 的 `PUBLIC_KEY_HEX`。用本仓库默认公钥签发的授权码，只有原作者的服务端能签。

---

## 七、目录结构

```
.
├── app.py                  # Flask 主程序 + WebView2 桌面壳
├── core/                   # 授权内核、配置、发布引擎、混剪核心
├── templates/index.html    # 单页界面
├── static/                 # css / js / img（分镜素材库）
├── license_server/         # 授权与订单服务（不含 keys、data）
├── license_gui.py          # 授权码生成器（桌面 GUI）
├── docs/                   # 设计与功能文档
└── requirements.txt
```

---

## 八、说明

- 本项目的发布模块调用各平台网页端自动化，请自行确保内容合规、遵守平台规则；因违规使用导致的账号风险由使用者承担。
- 仓库不含第三方模型、FFmpeg 二进制、用户数据与商业密钥。
- 「视频循环发布」功能仍在开发中，当前版本尚未提供该能力。

---

## 九、开源协议

[MIT](LICENSE) © 奇异点AI实验室 Singularity AI Lab

可自由使用、修改、分发，保留版权声明即可。
