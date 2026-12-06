# 短视频矩阵工具 1.6.86

## 下载
- **推荐：安装版 exe** `SingularityAIClipTool-1.6.86-Setup.exe`（905 MB）
  双击 → 选目录 → 解压 → 自动启动。内置 Python 运行时、ffmpeg / ffprobe、字幕识别与声音克隆模型，不用另外安装任何环境
  SHA256：`1023B4AA229FD7B05FD6B20C5177CE3B9DE3FFE94219C1E10708AD23EB22DABB`
- **便携版** `ShortsMatrixTool-1.6.86-Portable.zip`（907 MB）
  免安装，解压即用，内容与安装版完全一致，适合放 U 盘或换机携带
  SHA256：`20B74D72E0FD29F8C6C0A261B066B306304065EAFB7FBDC89992DA2D1976972E`
- 默认解压目录 `%LOCALAPPDATA%\SingularityAIClipTool`，可自行修改，但不要选 `C:\Program Files`
- 系统要求：Windows 10 / 11 64 位，建议 8GB 内存、5GB 可用空间；Win11 与较新的 Win10 自带 WebView2

## 本次更新
- 免费矩阵工具，越用效率越高
- **永久免费，永久更新**，无需充值算力或消耗 token，是真正意义上的免费矩阵工具
- **懒人混剪**：通过行业自动匹配剪辑节奏、BGM、字幕、封面，可一天生成数千条视频
- **高级混剪**：完全自定义。如果你有自己的视频逻辑和创意，那么高级剪辑中可以从封面、到音乐、到视频分段等等，提供完全的自定义功能，保证视频产量和质量都可以完全按照自己的意愿来
- **声音克隆**：除输入文案、录制声音外，还可以无限克隆音色、无限生成克隆声音
- 机器要求：经测试，所有办公类型的电脑均可运行

## 安装
双击安装版 exe，选一个目录（不要选 `C:\Program Files`），点「解压」即可，完成后会自动启动软件。首次启动会在程序目录生成 `data/`、`static/` 等运行目录。

## 校验
PowerShell 校验安装包完整性：

```powershell
Get-FileHash "SingularityAIClipTool-1.6.86-Setup.exe" -Algorithm SHA256
```
