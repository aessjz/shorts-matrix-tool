# 短视频矩阵工具 · 奇异点AI实验室

> Windows 桌面端批量短视频生产工具：多维混剪、数字人、字幕、封面、多平台批量发布，一套流程把「出片 → 发布」跑完。

![版本](https://img.shields.io/badge/version-1.6.86-blue)
![平台](https://img.shields.io/badge/platform-Windows%2010%2F11-lightgrey)
![协议](https://img.shields.io/badge/license-MIT-green)

[![下载完整版](https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-%E5%AE%8C%E6%95%B4%E7%89%88%20907MB-2563eb?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/aessjz/shorts-matrix-tool/releases/download/v1.6.86/ShortsMatrixTool-1.6.86-Portable.zip)

---

## 一、下载最新版

**👉 [点击直接下载完整便携包（907 MB）](https://github.com/aessjz/shorts-matrix-tool/releases/download/v1.6.86/ShortsMatrixTool-1.6.86-Portable.zip)**

这一个包就是完整版：Python 运行时、ffmpeg / ffprobe、字幕识别模型、声音克隆模型全部内含，解压双击 `ShortsMatrixTool.exe` 即可完整运行，不需要另外安装任何环境或插件。

- **推荐下载完整便携包** `ShortsMatrixTool-1.6.86-Portable.zip`（907 MB）：解压即用，已内置 Python 运行时、ffmpeg / ffprobe、字幕识别与声音克隆模型，不需要另装任何环境
- 只想更新程序本体可用 `ShortsMatrixTool-1.6.86-Setup.exe`（504 MB），但必须自备 ffmpeg 与 `models/` 才能合成视频、做声音克隆
- 首次启动会在程序目录自动生成 `data/`、`static/` 等运行目录
- 系统要求：Windows 10 / 11 64 位，建议 8GB 内存、5GB 可用空间；Win11 与较新的 Win10 自带 WebView2

> 源码在本仓库，成品安装在 Releases 页面。两者是同一份代码。

---

## 二、三个版本

| 版本 | 价格 | 设备 | 说明 |
|---|---|---|---|
| **免费版** | 0 元，永久可用 | 1 台 | 核心生成不限期限，不含声音克隆、自定义音色、视频循环发布 |
| **进阶版** | 399 元 / 年 | 1 台 | 全部功能：声音克隆、自定义音色不限数量、视频循环发布 |
| **企业版** | 1299 元 / 年 | 6 台 | 功能同进阶版，6 台电脑共用一套授权 |

免费版承诺：**永不到期、不锁生成**。首次运行时程序会把当时的免费版功能集记录为权益快照，之后无论软件如何升级、定价如何调整，老用户的这项权益只增不减。

---

## 三、功能

**生产**
- 多维混剪：多素材、多节奏、多转场，批量出片
- 数字人：形象 + 语音驱动口播
- 字幕：自动识别、行业词库、样式模板
- 封面：模板化封面、批量生成
- 背景音乐：按内容类型智能配乐
- 声音克隆：单条录音即可复刻音色（进阶版 / 企业版）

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
python -m PyInstaller --noconfirm 数字人视频生成器.spec
# 产物：dist/短视频矩阵工具-奇异点AI实验室.exe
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
- 「视频循环发布」在订阅页已列出，功能仍在开发中，当前版本尚未提供该能力。

---

## 九、开源协议

[MIT](LICENSE) © 奇异点AI实验室 Singularity AI Lab

可自由使用、修改、分发，保留版权声明即可。
