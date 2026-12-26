# 本地声音分轨接口

运行：python mixdown.py <素材根目录> <计划.json> <新的输出目录>。依赖 Python 标准库和 FFmpeg（与主引擎共用；支持已安装的 imageio-ffmpeg）。不会改动素材，不上传音频。

计划示例（30 fps，60 帧，两段对白时间由 AI 或剪辑师指定）：

    {
      "unit":"frames","fps":30,"length":60,
      "cues":[
        {"stem":"dialogue","media":"takes/A.mp4","at":8,"source":22,"length":30,"gain_db":-2},
        {"stem":"music","media":"score.wav","at":0,"source":0,"length":60,"gain_db":-10,"fade_out":6},
        {"stem":"effects","media":"door.wav","at":12,"source":0,"length":10,"fade_in":1,"fade_out":2}
      ],
      "duck":{"ranges":[[8,18],[24,38]],"attack":3,"release":6,"gain_db":-9}
    }

- 默认时间单位为 48 kHz 样本；设置 frames 时支持 24/25/30/48/50/60，转成整数样本。at 是放置位置，source 是音频源起点，length 是长度，区间统一左闭右开。音量用 dB，可叠加同类音效。
- 输出 dialogue.wav、music.wav、effects.wav 和 mix-preview.wav；都是 48 kHz 双声道浮点 WAV，三条 stem 从同一时间点起步，可直接并齐，未使用的 stem 为等长静音。配乐 stem 含避让曲线；改变避让后重跑即可。
- receipt.json 报告综合响度 LUFS 和真峰值 dBTP，静音/太短可能没有有效综合响度。暂无响度自动标准化或限幅；峰值标为过高就应调低增益重出，不应用证据不足的统一平台目标。WAV 不是编码后发行母带，AAC 等最终编码后仍应再次质检。
- 只接收根目录里的 WAV 或 MP4，解码后的实际样本数不足、素材位置越界或输出目录已存在，整批不写交付。最长 20 分钟，解码音频预算 256 MiB，复杂长片须按卷使用；仅使用 MP4 第一音轨，不负责对白识别、分离、音色修复或审美判断。
- python mixdown_test.py 运行合成信号/MP4 公开 CLI 测试，验证每条分轨、淡入淡出、源长度、路径、回退与避让。
