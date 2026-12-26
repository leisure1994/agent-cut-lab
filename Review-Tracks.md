# 0.6 · 可编辑的声音计划、字幕和独立试片

工程内的 `engine.py` 是 CLI 和本地 stdio MCP 的同一入口。保存剪辑决定时一起保存音乐、音效和字幕。试片可以单独截出一段，声音的淡入、淡出和避让仍按整片的位置计算。所有操作都在本地。

## 先查版本，再改声音

在剪辑器目录中运行 `python -B engine.py PROJECT status`。详细状态可用 `{"full":true}`，带请求文件的形式为 `python -B engine.py PROJECT status request.json`。`rev` 是下一步应提交的 `base`。`audio_cues` 和 `caption_count` 给出事件数，`tone` 是作者的定调决定。

下面是一份 `edit` 请求，假设工程恰好为 120 帧，当前版本为 0，所列音频已经在项目内。

```json
{
  "base": 0,
  "audio_plan": {
    "unit": "frames",
    "fps": 30,
    "length": 120,
    "cues": [
      {"stem":"effects","media":"sound/door.wav","at":8,"source":0,"length":43,"gain_db":-4},
      {"stem":"music","media":"sound/score.wav","at":24,"source":0,"length":96,"gain_db":-8,"fade_in":10,"fade_out":24}
    ]
  },
  "captions": [
    {"start":32,"end":83,"text":"我记得。"}
  ],
  "note":"让第一声敲门落在音乐前面。"
}
```

- `python -B engine.py PROJECT edit request.json` 新建一个版本。请求中的声音或字幕字段整体替换相应轨道。纯声音或字幕改动可以不带 `cut`。画面剪点、素材、顺序或片段编号改变时，需重交已存在的相关轨道，明确清除用 `null`。恢复请求如 `{"base":2,"restore":1}` 会连同相应版本的声音和字幕生成下一版。
- 帧号起点为 0，区间含起点、不含终点。保存到工程的 `audio_plan` 采用 30 fps 整帧。48 kHz 下每帧对应 1,600 个采样点。`at` 是片中位置，`source` 是素材内起点，`length` 是持续帧数。`dialogue`、`music`、`effects` 三组音轨各自混合。避让参数见 `mixdown.md`。
- 明确提供 `audio_plan` 会替换影片的链接原声，请把要保留的对白和环境音也写进计划。现有 `mix.ops` 不为空时不可叠加声音计划。项目媒体要放在工程内，使用相对路径。混音器支持 1–96 个事件，解码预算为 256 MiB，最长计划 20 分钟，长工程应分卷测试。
- 字幕最多 800 条，单条 1–2 行、至多 160 字符，纯文本且互不重叠。工程内保留精确的整数帧。时间码文件会分辨到毫秒。烧录通过 FFmpeg 的 libass 使用宋体，其他系统请先确认有中文字形。过长文字仍需审看，当前不自动排版。

## 查看任意一段

`python -B engine.py PROJECT preview request.json` 支持下面两种请求。名称必须未被使用，字符限英文字母、数字、下划线、短横线，最长 48 个字符。

```json
{"name":"first-pass","window":[15,108],"size":"hd"}
```
```json
{"name":"clean-pass","size":"hd","burn_captions":false}
```

默认烧录字幕。只要选段有字幕，还会写出 UTF-8 SRT。禁用烧录会保留 SRT。`outputs` 下的 `-stems` 文件夹包含三组 48 kHz 浮点立体声 WAV 及 `mix-preview.wav`，无事件的声轨保持静音。`receipts` 记录版本、帧区间、输出校验值和质检结果。局部预览截取整条时间线的声音包络，区间两端可能截在音符中间。只有完整预览能代表片头与片尾的处理。

独立声音计划路径逐个解码素材，按目标尺幅适配、加边、校验每段字节数，再送入一个 H.264 编码器。管道内显式恢复方形像素和 SDR BT.709 标记，避免编码器再次转换色彩矩阵。尚未支持 HDR 管理、自动色调映射或变速。链接源声使用原有渲染路径，叠字时会增加视频编码步骤。

MCP 调用的 `status`、`edit`、`preview` 使用相同字段。`film` 类型可以持续制作完整预览。`deliver` 仍要求作者从 CLI 真实确认试片。请勿用测试数据代填批准。

## 交出可继续剪的 OTIO

`python -B exchange_tracks.py PROJECT FULL_PREVIEW_NAME NEW_FOLDER`

需要 OpenTimelineIO、NumPy、SoundFile。本机已经验证的可选 SDK 存在剪辑器的 `.ottests` 目录。可在当前 PowerShell 会话中把 `$env:PYTHONPATH` 设为该目录的绝对路径。命令只接收本地新目录、当前版本的完整预览和随版本保存的声音计划。现阶段限制为 30 fps、最长 180 秒、48 kHz 双声道 WAV 事件源，主画面为符合 `baseline_ingest` 检查的本地 MP4。

- 画面片段独立可剪，带源入点和出点。每个声音事件单独成 WAV，按互不重叠原则排在多条轨道。音量、淡变和避让已渲入事件 WAV。要改曲线请回版本工程。
- 字幕同时写为画面轨标记和外置 SRT。单镜头内的合成效果、镜头运动和图形仍在素材中。移动目录时一起带上 `media` 文件夹。
- 符合交换条件的整片预览会在渲染前后核对版本文件和所有引用声画素材，回执保存 `revision_sha256` 与 `input_sha256`。交换时逐个比对，同名等长的替换片也会被标出。旧回执若没有这些字段，报告中 `inputs_verified` 为 0，另有警告。局部试片无需读取全部源文件计算指纹。
- 写出后通过 OTIO SDK 重新打开，核对图像剪点、音频位置、长度和字幕，再把事件按样本叠回去对照混音。报告保存在 `verification.json`。这一步无法代替对具体剪辑软件的导入和放映实测。
- `exchange.py` 继续处理旧的图像与链接声轨往返。这里的交换包只表达本软件的剪辑决定，无法逆推出其他软件的原工程。

## 本机自测

`python -B prooftracks_test.py` 覆盖真实 CLI 和 MCP、局部包络、淡变避让、字幕触发帧、无字幕版、色彩标记、旧轨保护、恢复和电影批准条件。`python -B exchange_tracks_test.py` 验证 OTIO 输出、移位重开、同帧数视频替换以及音频和版本意外变更。测试使用 `qa-av` 内的合成素材及临时目录。