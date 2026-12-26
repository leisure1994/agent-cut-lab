# 交付转换：formats.py
- 本模块接收已经完成的本地母版，不负责选镜或从混音中分离对白。每条已有的声轨或独立分轨文件可各自输出。
- `python formats.py probe master.mp4` 检查媒体；装有 ffprobe 则优先使用，否则回退到 FFmpeg 探测。尺寸预设需要 FFmpeg 的 scale/reset_sar 支持（本机实测可用）。
- `python formats.py export mp4 master.mp4 result.mp4 --size 4k` 输出 H.264 + AAC。尺寸选项为 1080p、vertical（1080×1920）、4k、4k-vertical（2160×3840）；适配时保留画面并加边，不自动重构图。
- `python formats.py export prores master.mp4 mezz.mov` 输出 ProRes 422 HQ；`python formats.py export dnxhr master.mp4 mezz2.mov` 输出 DNxHR HQ。
- `python formats.py export alpha rgba-input.mov transparent.mov` 输出带 alpha 的 ProRes 4444，拒绝没有 alpha 通道的输入。不是抠像工具。
- `python formats.py export wav dialogue.wav dialogue-delivery.wav` 将给定音源的第一条音轨输出为 48 kHz PCM 24-bit WAV；输入各自独立的对白、音乐、音效即可生成各分轨。
- `python formats.py srt captions.json captions.srt` 接受 UTF-8 JSON 数组，每项为 [开始毫秒,结束毫秒,字幕文字]，拒绝时间重叠、空字幕或非法换行。
- 4K 放大是 Lanczos 插值，不是 AI 超分；没有下载模型权重。另有可选 CPU 神经超分工具 superres.py（见 superres-guide.md）；先处理指定镜头，再将结果用于母版，不会在此命令内自动启用。也未验证 HDR、特殊色彩管理、非方形像素素材或长片性能。
- 支持的本地媒体文件通过 FFmpeg 处理并检查编解码器、尺寸、音轨和时长。支持最长 4 小时（已知时长）；限制输入分辨率不超过 8192×8192 且不超过约 3355 万像素；这不是硬件性能承诺。输出目录须已存在，并支持同卷硬链接（如 NTFS）；不覆盖已有文件。该模块不启动常驻服务。
- `python formats_test.py` 从入口生成和转换合成素材，验证可解码、尺寸、音频及实测 alpha 像素，检查格式与预期一致。



