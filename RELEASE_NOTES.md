# 短视频矩阵工具 1.6.86

## 下载
- **推荐：完整便携包** `ShortsMatrixTool-1.6.86-Portable.zip`（907 MB）
  解压即用：已内置 Python 运行时、ffmpeg / ffprobe、字幕识别与声音克隆模型，不用另外安装任何环境
  SHA256：`20B74D72E0FD29F8C6C0A261B066B306304065EAFB7FBDC89992DA2D1976972E`
- 仅程序本体 `ShortsMatrixTool-1.6.86-Setup.exe`（504 MB）
  适合已有 ffmpeg 与 models 目录的用户；单独运行无法完成视频合成与声音克隆
  SHA256：`2E7625C32487A6C850C7F52C5686C9FE5C2D563103FF19FE1578E370028BD06A`
- 系统要求：Windows 10 / 11 64 位，建议 8GB 内存、5GB 可用空间；Win11 与较新的 Win10 自带 WebView2

## 本次更新
- 免费矩阵工具，越用效率越高
- **永久免费，永久更新**，无需充值算力或消耗 token，是真正意义上的免费矩阵工具
- **懒人混剪**：通过行业自动匹配剪辑节奏、BGM、字幕、封面，可一天生成数千条视频
- **高级混剪**：完全自定义。如果你有自己的视频逻辑和创意，那么高级剪辑中可以从封面、到音乐、到视频分段等等，提供完全的自定义功能，保证视频产量和质量都可以完全按照自己的意愿来
- **声音克隆**：除输入文案、录制声音外，还可以无限克隆音色、无限生成克隆声音
- 机器要求：经测试，所有办公类型的电脑均可运行

## 安装
下载便携包，解压到任意目录（不要放 `C:\Program Files`），双击 `ShortsMatrixTool.exe` 启动。首次启动会在程序目录生成 `data/`、`static/` 等运行目录。

## 校验
PowerShell 校验安装包完整性：

```powershell
Get-FileHash "ShortsMatrixTool-1.6.86-Portable.zip" -Algorithm SHA256
```
