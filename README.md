# B 站 UP 主文稿采集

目标 UP 主：<https://space.bilibili.com/372403415/video>

这个仓库用于把该 UP 主的投稿整理成可检索的字幕/文稿库。采集策略分两层：

1. **先取 B 站现成字幕**：通过 yt-dlp 调用 B 站播放器字幕数据，包含接口返回的 AI 字幕和 UP 主上传字幕；不会重复识别已有字幕。
2. **缺少字幕时本地 AI 转写**：B 站播放器字幕接口只负责查询已经存在的字幕轨道，并不是可以随意要求 B 站为任意视频即时生成字幕的接口。遇到确实没有字幕的视频，脚本仅下载音频到临时目录，使用 faster-whisper 本地转写；不会保存视频或保留音频。

> 仓库当前为 Private。生成的逐字稿会写入仓库目录并可通过脚本的 `--push` 提交到当前 Git remote。请继续保持仓库私有，并确认你有权保存和使用相应内容。

## Windows 使用

建议使用 Python 3.11。先克隆仓库：

```powershell
git clone https://github.com/WangYu-619/b-.git
cd b-
```

然后双击 `run_372403415.bat`。它会创建虚拟环境、安装依赖，使用本机 Chrome 登录态读取 B 站内容，抓取全部投稿的字幕；无字幕的项目回退到本地 AI 转写。结束后会将文本结果提交并推送到当前私有仓库。

运行前请确保：
- Chrome 已登录 B 站；如果浏览器 Cookie 读取失败，请改用 Netscape 格式 Cookie 文件，使用下方手动命令。
- 网络能访问 B 站和 Hugging Face（首次下载 faster-whisper 模型时需要）。
- 首次本地转写会下载模型；默认 `medium`。CPU 可运行但较慢；若正确配置 CUDA/cuDNN，会优先尝试 NVIDIA GPU。

## 手动命令

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe scripts\collect_bilibili_up.py --uid 372403415 --cookies-from-browser chrome --asr-model medium --push
```

如果 Chrome Cookie 无法解密，可导出自己的 B 站 Cookie 到本机文件（不要提交到 Git）：

```powershell
.venv\Scripts\python.exe scripts\collect_bilibili_up.py --uid 372403415 --cookies C:\path\to\bilibili-cookies.txt --asr-model medium --push
```

仅获取现成字幕、不做 ASR：

```powershell
.venv\Scripts\python.exe scripts\collect_bilibili_up.py --uid 372403415 --no-asr
```

先试跑前 5 个投稿：

```powershell
.venv\Scripts\python.exe scripts\collect_bilibili_up.py --uid 372403415 --limit 5
```

## 输出目录

```
data/up_372403415/
├── subtitles/                 # B 站返回的原始字幕文件（SRT 等）
├── transcripts/               # 整理后的 Markdown；无字幕视频为本地 AI 转写
├── ALL_TRANSCRIPTS.md          # 按投稿顺序/日期汇总的文稿索引
├── manifest.csv                # 每个视频/分 P 的状态、来源、输出文件和失败原因
└── collection_summary.json     # 采集数量汇总
```

字幕和 ASR 结果在文稿头部标记来源。建议重点检查 `manifest.csv`：
- `existing_caption`：从 B 站取得已有字幕。
- `ai_transcribed`：没有可用字幕，使用本地 faster-whisper 转写。
- `no_caption`：显式使用 `--no-asr`，跳过无字幕视频。
- `caption_query_failed`：字幕接口请求失败或超时，不能据此判断“没有字幕”；脚本会跳过本次 ASR，稍后重试。
- `failed`：音频提取或本地转写失败，需要稍后重试。

脚本支持断点续跑：已下载字幕会复用，已生成的 ASR 文稿不会重复转写。请求间默认等待 1.5 秒；如出现 B 站风控，可增大 `--delay` 后重跑。

## 重要说明

- B 站并没有一个可对任意第三方视频调用、强制生成新 AI 字幕的通用播放器接口。能从字幕接口读取的，是视频当前已经存在且对当前登录态可见的字幕轨道。
- 浏览器插件中的“识别字幕”通常是插件/服务商自行运行的 ASR 流程，不等同于 B 站原生字幕接口。这里用本地 faster-whisper 作为缺字幕回退，不依赖特定插件的私有 API。
- 本地 ASR 可能出现专有名词、多人说话、音乐/影视原声干扰等错误；请把它视为机器转写稿，不是人工校对稿。
- 脚本不会下载或提交视频文件、音频文件、Cookie 或模型文件；临时音频会在单个视频处理完成后删除。
