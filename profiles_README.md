# 类型化剪辑审核（不是模板）

`python profiles.py list` 列出片型；`python profiles.py contract trailer` 只加载当前片型；`python profiles.py review plan.json` 校验计划并输出 JSON。退出码 0 表示结构通过，2 表示阻塞。并不代表影片剪得好。

最小计划（帧范围为左闭右开；整数或有理数字符串帧率）：

    {"kind":"trailer","phase":"preview","fps":"24000/1001","frames":480,
     "segments":[{"id":"s1","start":0,"end":480,"purpose":"建立观众对故事类型的预期"}],
     "evidence":[{"rule":"promise","segment":"s1","why":"由角色反应明确主线承诺"}],
     "overrides":[{"rule":"escalation","why":"这里刻意让节奏下沉，避免误售为动作片"}]}

证据绑定计划段落，不限制应该剪多少镜头或怎样剪。状态是未审（unreviewed）、已列证（documented）或明确偏离建议（override），不是打分。保留实际看片作为验收。电影样片可以先运行；电影交付必需额外传入由可信审核流程保存的批准记录，不接受计划内自报批准。

电影交付计划加 `project_id` 和 `tone: {revision, preview, decision}`。预览标识应指向不可变样片；`tone-digest PLAN` 可得 `tone_sha256`。只有项目负责人确认后，宿主才应将 `{project_id, approved:true, tone_sha256}` 写入模型不可修改的位置，通过 `--trusted-approval PATH` 传给审核。摘要绑定的是计划元数据，不签名、不验明审核者、不检查预览像素；宿主需保证记录来源可信、样片标识不可变。脚本不代替审批工具，不读取用户草稿。片型涵盖电影、广告、漫剧、预告、剧集、口播和短视频。

验证：`python profiles_test.py`。覆盖七片型、软性建议及偏离理由、时码、审批记录过期／跨项目，以及 CLI 的允许和拒绝路径。没有验证影片审美、授权、渲染或真实 AI 交片。

