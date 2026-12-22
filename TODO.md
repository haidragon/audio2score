# 未完成功能清单（TODO / 进行中）

> 最后更新：2026-12-22
> 用途：记录**尚未完成**的功能、当前进行到哪一步、剩余步骤和具体方案。每完成一项请更新本文档并同步 git。
> 配套：`HANDOFF.md`（已完成功能/架构）、`BUILD.md`（编译依赖）、`MODELS.md`（模型来源）、`UI_HARD_RULES.md`（UI 硬规则）、`TEST_REPORT.md`（已完成功能的测试）。

---

## 状态总览

| # | 功能 | 状态 | 完成度 |
|---|---|---|---|
| 1 | 完整五线谱视图（出版级谱面） | ✅ 已完成 | 100% |
| 2 | M4A/AAC 输入支持 | ✅ 已完成 | 100% |
| 3 | DuET 完整制谱接入 GUI | ✅ 已完成 | 100% |
| 4 | 拍号修改只改显示 | ⚠️ 已知限制 | - |
| 5 | BPM 变速只改 MIDI 不改音频 | ⚠️ 已知限制 | - |
| 6 | 删除音轨可恢复说明 | ⚠️ 已知限制 | - |
| 7 | DMG 打包分发 | 🔨 脚本已完善 | 90%（未实际出 DMG，见下） |

---

## 1. 完整五线谱视图 ✅ 已完成

### 实现（2026-12-22）
目标是出版级完整五线谱（调号/拍号/小节线/连音线/力度），播放时跟随滚动。

**关键突破：Slint 直接支持 SVG，绕开 PNG 转换**。
- 之前卡点：Slint crate 不转发 `i-slint-core/svg` feature，只能显示 PNG；但 verovio 只有 `renderToSVG`，cairosvg/resvg-py 在本机都装不上。
- 解法：`gui/Cargo.toml` 加 `i-slint-core = { version = "=1.19.1", features = ["svg"] }` 作为**直接依赖**——Cargo feature 合并让 `slint` 也拿到 svg 支持。实测 `slint::Image::load_from_path(svg)` 成功（`SVG_OK size=480x1072`）。
- 因此不再需要 SVG→PNG，`resvg/cairosvg` 路线废弃。

**已落地文件**：
- `scripts/render_score.py`：verovio 封装，`.musicxml` → 分页 SVG（`.tmp/score_cache/<name>/score_p{n}.svg`），用 `renderToTimemap()` + `getPageWithElement()` 精确算每页起止拍，返回 page_beats/ratios/bpm。
- `scripts/backend.py` 新增 `full_score` 命令：mid→MusicXML→verovio SVG，进度 log(pct) 转录 0-40/制谱 40-65/渲染 65-95/完成 100；缺 mid 现场转录（复用 `transcribe.lock`）。
- `gui/src/main.slint`：`view-mode==2` 分支改为 `Image { source: score-img }` + ScrollView，翻页 ◀▶、缩放 50-200%、出版谱/简化谱切换、制谱模式切换、跟随播放。
- `gui/src/main.rs`：新增 `show_score_page()` 载入 SVG；翻页/切换/制谱模式回调；定时器里按 page_beats 自动翻页；播放拍数同步。

**验证**：`full_score` fast 模式返回 1 页 SVG（headache_10s，45.25 拍，154.86 BPM）；duet 模式返回 3 页带精确拍范围。

### 可选进阶（二期，未做）
- 真实音符高亮：verovio `renderToTimemap()` 可精确高亮当前音符，但需把 timemap 位置换算成页面坐标，复杂度高。当前"跟随播放"用页级自动翻页 + 拍比例，够用。

---

## 2. M4A/AAC 输入支持 ✅ 已完成

### 实现（2026-12-22）
- `scripts/audio_io.py`（新增）：`read_audio()` / `probe_audio()` 统一入口——soundfile 优先，M4A/AAC/未知格式回退 macOS 自带 `afconvert` 转临时 WAV（`-f WAVE -d LEI16`），零第三方依赖。非 macOS 给出明确错误（需 ffmpeg）。
- `scripts/separate.py` 的 `load_audio()` 改用 `audio_io.read_audio()`。
- `scripts/backend.py` 的 `cmd_probe()` 改用 `audio_io.probe_audio()`。
- `gui/src/main.slint` 格式卡片改为 `MP3 · WAV · FLAC · OGG · AIFF · M4A · AAC`。
- 文件选择用系统 `choose file` 对话框，无格式过滤，M4A 可直接选。

**验证**：合成 1s M4A → `probe` 返回 duration=1.0/sr=48000/ch=1；`load_audio` 返回 (2, 48000) 立体声；完整转录流程复用同一入口。

---

## 3. DuET 完整制谱接入 GUI ✅ 已完成

### 实现（2026-12-22）
- `scripts/duet_engrave.py`（新增）：封装 `python -m duet` 第 [3/3] 步（performance MIDI → 可读 MusicXML），修正输出目录需由 DuET 自建的坑（先 rmtree 再让 CLI mkdir）。
- `full_score` 命令 `mode=duet`：调 `duet_engrave.engrave_midi()`，失败自动回退 music21；产出 MusicXML 落盘到 `.tmp/score_cache/<name>/score.musicxml` 并喂给 verovio。
- GUI 乐谱视图加「制谱模式」切换按钮：快速(music21) / 完整·DuET(非商用)。切换时重新生成当前轨谱面，状态栏提示"较慢、CC BY-NC 非商用许可"。
- 资源纪律：DuET 走 `transcribe.lock` 文件锁（与 MuScriptor 串行，绝不并发），`device=cpu/threads=6` 避免抢 MPS。

**验证**：对 `我好喜欢你_piano.mid` 跑 DuET 成功（1543 音符，含调号/力度）；`full_score mode=duet` 返回 3 页 SVG。DuET 谱面比 music21 明显丰富（key=1, dynamics=1 vs 全 0）。
**许可**：DuET 模型 CC BY-NC（非商用），GUI 已明确标注，用户知情。

---

## 4-6. 已知限制（文档化，暂不修）

| 限制 | 现状 | 影响 |
|---|---|---|
| 拍号修改 | 只改顶栏显示，不写入 MIDI | 导出的 MIDI 拍号仍是转录时的 |
| BPM「全分轨同步变速」 | 只按比例重排 MIDI tick，音频不变速 | 音频与 MIDI 速度可能不一致（用户已知情） |
| 删除音轨 | 删文件+列表移除，重新提取可恢复 | 无回收站 |
| 人声轨 0 音符属正常 | 混音中pluck主导时 vocals 转录可能为空 | 非 bug |

---

## 7. DMG 打包分发 🔨 脚本已完善（90%）

### 已完成（2026-12-22）
`gui/build_dmg.sh` 重写完善：
- **scripts 自动同步**：从源码 `cp scripts/*.py` 到 bundle（之前是手动 cp，会版本漂移）；同步 `vendors/DuET/src`。
- **新依赖**：runtime 白名单加 `verovio music21 pandas dateutil pytz`（五线谱渲染+DuET 需要）；复制 `muscriptor` CLI。
- **Info.plist / 图标校验**：打包前 test 存在，缺失直接报错。
- **codesign ad-hoc**：`codesign --force --deep --sign -`（无证书也能过 Gatekeeper 基本检查）。
- **磁盘预检**：可用空间 <13G 时告警。
- **release 二进制**：打包前用 `target/release/stem-studio` 覆盖。
- **注入路径修正**：bundle 内脚本注入 `A2S_ROOT`/runtime site-packages/PATH，已验证注入后 Python 可编译运行。

### 剩余（需用户操作）
- **实际跑一次 DMG**：外置盘已满（954G/954G），需清理或改到系统盘临时目录。命令：
  ```bash
  cd gui && ./build_dmg.sh /tmp/stem-studio-stage   # 需约 11G 空间
  ```
- 可选：DMG 背景图、自定义卷标图标（当前卷名已设「音轨工坊」）。
- 本地 `音轨工坊.app` 已用最新二进制+脚本更新（可直接运行验证新功能）。

---

## 环境备注（接手必读）

- **venv pip 已损坏**：`.venv` 里大量 invalid distribution（`-omegaconf` 等残留目录），get-pip 各源均失败（清华 403、官方 reset）。已绕过：阿里云镜像手动下载 wheel 解压（见 `.tmp/manual_verovio3.py` 模式）。恢复 pip 的干净做法：按 BUILD.md 重建 venv。
- **模型加载纪律**：MuScriptor(5.1G)/DuET(409M) 必须走 `.tmp/transcribe.lock` 文件锁串行，绝不并发（flock，进程级；threading.Lock 无效——GUI 每请求是独立进程）。
- **Slint 坑**：填充条必须 `x: 0`（默认居中）；组件根 property 不能引 `parent`（用 `root.height`）；`for` 内 vertical-stretch 不生效（用绝对定位）。
- **外置盘空间**：`/Volumes/haidragon-F` 已满，cargo 编译用系统盘 `CARGO_TARGET_DIR=/tmp/a2s-build`；DMG 打包输出到 /tmp 中转。
- **SVG 支持**：靠 `i-slint-core/svg` 直接依赖（不是 slint 的 feature），见 `gui/Cargo.toml`。
