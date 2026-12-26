# 从剪映本地输出接手剪辑

仅接收独立导出的本地 30 fps 恒帧率 MP4；不会读写剪映工程，也不会调用剪映云端。先由剪映导出副本成片，后续分支从这份本地媒体开始。

- `python baseline_ingest.py inspect <baseline.mp4>`：读取 MP4 样本时序表，拿到准确帧数、视频时基、时长、音轨；不以媒体头部显示的两位小数估算帧数。
- `python baseline_ingest.py sheet <baseline.mp4> <新建.jpg> --step 1800 --cols 5`：每分钟准确定位一次，从源直接取样；可用 `--start` / `--end` 缩到指定整数帧范围并减少间距。帧位置与时间码印在对应图下。依赖 FFmpeg 和 Pillow。
- `python baseline_ingest.py ingest <baseline.mp4> <manifest.json>`：记录读取源和展平限制；默认不复制大尺寸视频。如果需要独立媒体源，`--stage <已存在目录>` 会安全复制到不覆盖的新文件。
- 提供 `--selection <selects.json> --timeline <timeline.json>` 可同时输出 cutlab-1 时间线。选择文件结构为 `{"spans":[[15,120],[330,520]]}`，标注顺序即成片排序，末帧不包含。媒体根路径见 manifest。用内核按选段重新剪辑，不必渲染完整原视频。

这是从已渲染母版接手，不是原始可编辑轨道往返。叠层、字幕、音效、变速和转场如果在母版中已合成，就不能拆回原来的可编辑对象；只重新剪母版的图像和同步声音。该工具不接受变帧率、非 30 fps、复杂编辑列表或网络路径。已在 Windows 通过 6 项 CLI 级测试，包括帧 29/30 两侧缩略图颜色完全按切点切换、非法时序拒绝、素材字节复制及越界选择拒绝。

