# 未完成功能清单（TODO / 进行中）

> 最后更新：2026-12-21
> 用途：记录**尚未完成**的功能、当前进行到哪一步、剩余步骤和具体方案。每完成一项请更新本文档并同步 git。
> 配套：`HANDOFF.md`（已完成功能/架构）、`BUILD.md`（编译依赖）、`MODELS.md`（模型来源）、`UI_HARD_RULES.md`（UI 硬规则）、`TEST_REPORT.md`（已完成功能的测试）。

---

## 状态总览

| # | 功能 | 状态 | 完成度 |
|---|---|---|---|
| 1 | 完整五线谱视图（出版级谱面） | 🔨 进行中 | ~60% |
| 2 | M4A/AAC 输入支持 | 📋 方案已定未实现 | 0% |
| 3 | DuET 完整制谱接入 GUI | 📋 未开始（依赖 #1） | 0% |
| 4 | 拍号修改只改显示 | ⚠️ 已知限制 | - |
| 5 | BPM 变速只改 MIDI 不改音频 | ⚠️ 已知限制 | - |
| 6 | 删除音轨可恢复说明 | ⚠️ 已知限制 | - |
| 7 | DMG 打包分发 | 📋 未开始 | 0% |

---

## 1. 完整五线谱视图 🔨 进行中（~60%）

### 目标
GUI「乐谱」视图显示**出版级完整五线谱**（带调号、拍号、小节线、连音线、符杠、力度记号），而不是现在 Slint 手画的简化符头。播放时谱面跟随滚动。

### 已完成（60%）
1. **verovio 渲染器已安装成功** ✅
   - 安装方式：pip 损坏，改用「阿里云 PyPI 镜像 + 手动下载 wheel 解压」
   - 脚本：`.tmp/manual_verovio3.py`（逻辑已验证，可固化进 `scripts/`）
   - 版本：verovio 4.1.0-c482e35，位置 `.venv/lib/python3.12/site-packages/verovio/`
   - 实测：`output/headache_10s.musicxml` → 2 页 SVG（210KB，396 条谱线/音符 path）✅
2. **Slint 显示 PNG 的前提已具备** ✅
   - `gui/Cargo.toml` 已加 `slint features = ["image-default-formats"]`（PNG/JPEG 加载）
   - 注意：**SVG 加载不可用**——slint crate 不转发 `i-slint-core/svg` feature，所以必须 SVG→PNG
3. **后端已有数据基础** ✅
   - `score_notes` 命令（简化五线谱用）已可用：music21 解析 mid → 769 音符 / 800 拍
   - `_midi_to_xml()` 已可用：mid → MusicXML（music21，用于导出）
4. **简化五线谱已上线**（会被 #1 替代或共存）：
   - `StaffNotation` 组件：深色主题、谱线垂直居中、音符按 beat/diatonic 排列、跟随播放（按 BPM 换算拍）、缩放/拖动

### 剩余步骤（按顺序）
1. **verovio 渲染封装**：`scripts/render_score.py`——输入 `.musicxml`，用 verovio `renderToSVG(page)` 逐页渲染 → `resvg` 或其他方式转 PNG（见"SVG→PNG 难点"）→ 输出 `.tmp/score_p{n}.png`
2. **SVG→PNG 难点（当前卡点）**：
   - verovio 只有 `renderToSVG`，无 PNG
   - GUI（Slint）只能显示 PNG（SVG feature 不可用）
   - **可行方案**：a) 装 `resvg-py` Python 包（纯 wheel，阿里云镜像有）；b) 下载 resvg 官方 macOS 二进制（GitHub releases，单文件）；c) 若用户装 MuseScore/AgMusic app（见下），用其命令行 `mscore -o out.png in.musicxml` 一步到位
3. **后端 `full_score` 命令**：
   - 输入 `{midi, audio, page}`；mid 缺失时现场转录（复用 `.tmp/transcribe.lock` 文件锁，串行）
   - mid → music21/DuET MusicXML → verovio 渲染第 page 页 PNG → 返回 `{ok, png, pages, total_beats}`
   - 进度 log(pct)：转录 0-40、制谱 40-60、渲染 60-95、完成 100
4. **GUI 显示谱面图片**：
   - `view-mode == 2` 的五线谱分支改为：`Image { source: root.score-img; }` 放在 ScrollView 里（可缩放）
   - Rust：`slint::Image::load_from_path(png)` → `set_score_img(...)`
   - 翻页：`score-page` 属性 + ◀▶ 按钮；缩放：`image-width` 属性 + 滑块
5. **跟随播放（简化版）**：
   - 播放头换算成拍（已有）：`beat = pos_sec * bpm / 60`
   - 页内提示线：按 `当前拍/总拍` 比例在谱面图上叠一条竖线（近似位置，小节换行处会有误差，可接受）
   - 自动翻页：`当前拍` 超过当前页末拍 → 自动 `score-page+1`
6. **真实高亮（可选进阶）**：verovio `renderToTimemap()` 返回每个音符的时间映射，可精确高亮当前音符（需把 timemap 位置换算成页面坐标，复杂度高，建议二期）

### SVG→PNG 已尝试与结论
- `slint svg feature`：slint crate 不转发 → 放弃
- `cairosvg`：需系统 cairo 库 → 放弃
- `pip install verovio`：venv pip 损坏（大量 invalid distribution），已用阿里云镜像手动 wheel 解压绕过 ✅
- **推荐**：`resvg-py`（阿里云镜像有 wheel，纯 Rust 实现，无系统依赖）；或用户装 AgMusic/MuseScore app 用命令行

---

## 2. M4A/AAC 输入支持 📋 方案已定未实现

### 现状
`load_audio`（scripts/separate.py）用 soundfile 读音频，**不支持 M4A/AAC**（实测确认），项目无 ffmpeg。

### 已验证的方案（零依赖）
macOS 自带 `afconvert` 可把 M4A 解码成 WAV：
```
afconvert input.m4a output.wav -f WAVE -d LEI16
```
实测：159KB m4a → 481007 样本 / 48000Hz，解码完整 ✅

### 实现步骤
1. `load_audio()` 开头加：尝试 sf.read，捕获 `psf.LibsndfileError` 后：
   - 用 `subprocess.run(['afconvert', src, tmp_wav, '-f', 'WAVE', '-d', 'LEI16'])` 转临时 wav（放 `.tmp/`）
   - 再 sf.read 临时 wav
2. `cmd_probe` 同样处理（GUI 打开文件时就探测）
3. `main.slint` 的「支持输入格式」卡片加 `M4A · AAC`（当前显示 MP3 · WAV · FLAC · OGG · AIFF）
4. 验证：找一个 .m4a 走完整提取流程
5. 注意：仅 macOS 可用（Linux/Windows 需 ffmpeg，文档注明）

---

## 3. DuET 完整制谱接入 GUI 📋 未开始（依赖 #1）

### 目标
不只是"music21 简单转谱"，而是 DuET 的**可读制谱**（调号/分手/连音线/装饰音/速度力度）——`transcribe_duet.sh` 已验证的命令行能力搬进 GUI。

### 要点
- DuET 模型 409M + 依赖 MuScriptor 输出的未量化 MIDI；调用方式 `PYTHONPATH=vendors/DuET/src python -m duet`（见 transcribe_duet.sh 40-70 行）
- 模型许可 **CC BY-NC（非商用）**——GUI 里用它是许可风险，需用户知情（MODELS.md 已注明）
- 资源策略：DuET 也必须走 `.tmp/transcribe.lock` 串行锁，绝不与 MuScriptor 并发
- UI：乐谱视图加一个「制谱模式：快速(music21) / 完整(DuET)」切换；完整模式标注"较慢、非商用许可"
- 输出：完整 MusicXML 同时落盘到产物目录（可导出），并喂给 verovio 显示

---

## 4-6. 已知限制（文档化，暂不修）

| 限制 | 现状 | 影响 |
|---|---|---|
| 拍号修改 | 只改顶栏显示，不写入 MIDI | 导出的 MIDI 拍号仍是转录时的 |
| BPM「全分轨同步变速」 | 只按比例重排 MIDI tick，音频不变速 | 音频与 MIDI 速度可能不一致（用户已知情） |
| 删除音轨 | 删文件+列表移除，重新提取可恢复 | 无回收站 |
| 人声轨 0 音符属正常 | 混音中pluck主导时 vocals 转录可能为空 | 非 bug |

---

## 7. DMG 打包分发 📋 未开始

- `gui/build_dmg.sh` 已有雏形但从未跑通验证
- 待办：App 图标、Info.plist 检查、codesign（ad-hoc 至少）、DMG 卷名/背景、release 打包
- 注意 bundle 内 scripts/ 需与 scripts/ 源码保持同步（当前手动 cp，build_dmg.sh 里应自动）

---

## 环境备注（接手必读）

- **venv pip 已损坏**：`.venv` 里大量 invalid distribution（`-omegaconf` 等残留目录），get-pip 各源均失败（清华 403、官方 reset）。已绕过：阿里云镜像手动下载 wheel 解压（见 `.tmp/manual_verovio3.py` 模式）。恢复 pip 的干净做法：按 BUILD.md 重建 venv
- **模型加载纪律**：MuScriptor(5.1G)/DuET(409M) 必须走 `.tmp/transcribe.lock` 文件锁串行，绝不并发（flock，进程级；threading.Lock 无效——GUI 每请求是独立进程）
- **Slint 坑**：填充条必须 `x: 0`（默认居中）；组件根 property 不能引 `parent`（用 `root.height`）；`for` 内 vertical-stretch 不生效（用绝对定位）
