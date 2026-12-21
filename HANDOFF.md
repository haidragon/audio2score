# 音轨工坊 Stem Studio — AI 接手文档

> 最后更新：2026-12-21
> 用途：让接手的 AI 完整理解本项目"有什么功能、代码在哪、怎么实现、怎么测试、有哪些坑"。
> 配套文档：`UI_HARD_RULES.md`（UI 硬规则，改界面前必读）、`PLAN.md`（商业化计划）、`README.md`（用户说明）。

---

## 0. 一句话定位

把一首 MP3 用 Demucs 拆成独立音轨（人声/鼓/贝斯/其他/吉他/钢琴），每轨导出 wav/flac/mp3/mid 四种文件；带一个 Rust+Slint 桌面 GUI 做可视化操作（提取、试听、混音播放、钢琴卷帘、选轨导出/合并、BPM/拍号调整）。全程离线，所有依赖/模型/产物锁在项目目录内。

---

## 1. 技术栈与目录

- **前端 GUI**：Rust + Slint（`/gui`，产物 `音轨工坊.app`）
- **后端**：Python（`scripts/backend.py`，JSON-RPC 风格：stdin 读一行 JSON，stdout 打一行 JSON，日志走 stderr）
- **算法**：Demucs v4（音源分离）、MuScriptor large 1.4B（音频→MIDI 转录）、beat-this（BPM 检测）、mido（MIDI 处理）
- **音频**：soundfile/libsndfile 读写 wav/flac，lameenc 写 mp3，rodio 做 GUI 播放

关键文件：
```
scripts/
  separate.py          音源分离核心 + 转录 + 清理杂轨 + 固定 seed
  backend.py           GUI 后端：所有子命令（见第 4 节）
  batch_transcribe.py  批量转录（模型只加载一次，循环转录所有轨）
  align_midi_time.py   统一 MIDI 时间轴到真实 BPM（不写死）+ 检测 BPM
  merge_midi.py        合并多个 MIDI（人声置顶、避 ch9）
  extract_track.py     从多轨 MIDI 抽单轨
  midi2xml.py          MIDI→MusicXML
  compare_outputs.py   严格对比两目录产物（音频逐样本 + MIDI 逐音符）
  backend.py           ——
gui/
  src/main.rs          Rust 逻辑：调后端、播放引擎、所有回调（758 行）
  src/main.slint       Slint 界面：所有 UI 组件与布局（535 行）
  UI_HARD_RULES.md     UI 硬规则（必读）
  build.rs             编译 Slint，强制 fluent-dark 样式
  Cargo.toml           slint / serde_json / rodio
  音轨工坊.app          打包好的 macOS App（二进制在 Contents/MacOS/）
models/
  demucs/              分离权重（4s torch / 6s MLX）
  muscriptor-large/    转录模型 5.1G
  beat-this/           节拍检测（权重在 .torch/hub/checkpoints/）
  duet/                制谱（可选，非主线）
samples/headache_10s.mp3   10 秒测试样本
样本/ 春娇与志明...mp3      3:25 实测样本
output/stems/<曲名>/         产物目录（每轨 wav/flac/mp3/mid）
```

---

## 2. 环境变量与路径（关键）

- `ROOT` = 项目根，由 `A2S_ROOT` 环境变量注入（打包后的 App 指向 bundle 内 Resources；源码运行回退到 `backend.py` 上级目录）
- 后端强制离线：`HF_HUB_OFFLINE=1`、`TORCH_HOME=<root>/.torch`、`TMPDIR=<root>/.tmp`
- Rust 侧常量（`main.rs` 顶部）：`ROOT` / `PY`（.venv/bin/python）/ `BACKEND`（scripts/backend.py）/ `CRASH_LOG`（.tmp/crash.log）
- 编译：`cd gui && export PATH="$HOME/.cargo/bin:$PATH" && cargo build --release`
- 打包 App：把 `target/release/stem-studio` 覆盖到 `音轨工坊.app/Contents/MacOS/`，并删除 `._*` 伴生文件（外置卷会产生）

---

## 3. GUI 功能清单（用户可见）

| 功能 | 位置 | 实现（Rust 回调 → 后端命令） |
|---|---|---|
| 打开 MP3 | 左栏「打开 MP3…」 | `on_choose_file` → osascript 原生对话框 → 只显示文件名（`audio-name`） |
| 提取音轨 | 左栏「开始提取音轨」 | `on_extract` → `separate` 命令（后台线程），固定 6s 模型出全部轨，进度条真实从左到右 |
| 音量/静音/独奏 | 每轨轨道头 | `on_set_volume`/`on_toggle_mute`/`on_toggle_solo` → 改 rodio 各轨 sink 音量 |
| 声像 L/R | 每轨轨道头 | `on_set_pan` → VolumeSource 左右声道增益 |
| 查看音符 | 每轨「音符」按钮 | `on_view` → `midi_notes` 命令 → 钢琴卷帘（按音高种类分行、彩色音符） |
| ···更多菜单 | 每轨「···」 | App 层全局浮层：`on_open_track_menu` → 查看音符/重命名/复制/删除（clamp 在窗口内，不被 ScrollView 裁切） |
| 播放/暂停/停止/跳转 | 顶部播放条 + 波形区 | `on_playpause`/`on_stop`/`on_seek` → 独立 playhead 状态 + rebuild_mixer（所有未静音轨同步、播完停末尾、点哪播哪） |
| 导出 MIDI/文件 | 顶部「导出…」按钮 | 弹框：每轨勾选 + 每轨四格式框 + 全局合并框 → `on_export_confirm` → `export` 命令 |
| 拍号调整 | 顶栏「拍号」 | `on_set_timesig` → 显示值（写 MIDI 拍号未实现，仅 UI） |
| BPM 调整 | 顶栏「速度」 | `on_bpm_apply` → `set_tempo` 命令（改所有 mid 的 tempo 标记） |

钢琴卷帘：
- 顶部 5/10/20/40/80s 缩放（`on_roll_zoom`）、滚动条（`on_roll_seek`）、跟随播放（`on_roll_follow`）
- 音符按"实际音高种类"分行铺满高度（不是按音高数值范围，否则音符很扁）

---

## 4. 后端子命令（`scripts/backend.py`，输入/输出都是一行 JSON）

| 命令 | 输入关键字段 | 输出 | 作用 |
|---|---|---|---|
| `probe` | audio | duration/samplerate/channels | 探测音频 |
| `detect_bpm` | audio | bpm/notation_bpm | beat-this 检测真实 BPM（×2 记谱） |
| `list_models` | — | models/formats | 模型与格式列表 |
| `list_stems` | dir | stems[{name,cn,files,mid,notes,duration}] | 列产物目录的音轨 |
| `separate` | audio,outdir,model,format,midi,shifts | outdir/duration/bpm/stems | 分离+可选转录（进度走 stderr） |
| `merge` | dir,out,stems(有序) | ok/out | 合并 MIDI（人声置顶、避 ch9、tempo 校验） |
| `waveform` | audio,points | peaks[],duration | 单音频波形峰值 |
| `waveforms` | dir,names,points | tracks[{name,peaks,duration}],duration | 批量波形（GUI 多轨视图） |
| `midi_notes` | midi | notes[{start,end,pitch,vel}],range | 读 MIDI 音符供卷帘 |
| `render_midi` | midi,out | out/duration/notes | 把 MIDI 合成 wav 试听 |
| `export` | dir,outdir,rows[],merge{} | outdir/files/count | **核心导出**（见第 5 节） |
| `set_tempo` | dir,bpm,apply_all,old_bpm | bpm/changed | 改所有 mid 的 tempo |

所有子命令通过 `handlers` 字典注册（backend.py 末尾）；`main()` 用 `contextlib.redirect_stdout(sys.stderr)` 保证 stdout 只有结果行。

---

## 5. 导出功能（`cmd_export`）详解 —— 本次测试重点

输入示例：
```json
{"dir":"output/stems/春娇与志明","outdir":".../导出",
 "rows":[{"name":"vocals","wav":true,"flac":true,"mp3":true,"midi":true},
         {"name":"drums","wav":true,"midi":true}],
 "merge":{"on":true,"wav":true,"flac":true,"mp3":true,"midi":true}}
```

逻辑：
1. **每轨单独导出**：遍历 rows，勾选的格式从源目录 `shutil.copy2` 到导出目录（`midi`→`.mid`）。
2. **合并轨**（merge.on 且有选中的轨）：
   - MIDI：`_merge_midi()` —— 人声轨排最前、避 channel 9（GM 鼓通道，否则打谱软件拆件）、统一 tempo、写 `合并.mid`
   - 音频：`_mix_audio()` —— 读各轨 wav，对齐最短长度、叠加、按轨数归一化、防削波，`save_audio` 写 wav/flac/mp3
3. 进度走 `log()`（pct），结果 `files[]` + `count`。

注意：合并的轨集合 `merged_names` = 所有"至少勾了一个格式"的轨（不是只看合并框）。

---

## 6. 关键实现细节与坑（务必遵守）

### 6.1 Slint 填充条必须从 x=0 开始（最高频错误）
`Rectangle` 不写 `x` 默认**居中**！填充条写 `Rectangle { width: bar.width * value; }` 会从中间往两边扩。
**必须写 `x: 0;`**。见 `UI_HARD_RULES.md`。浮标位置 `x = bar.x + bar.width*value - knob/2`。

### 6.2 rodio Sink 默认播放态
`Sink::connect_new` 后 append source，若不调 `pause()` 会**自动播放**。构建混音器时 `if play { sink.play(); } else { sink.pause(); }` 必须都有 else。

### 6.3 rodio Sink 是串行队列，不是混音器
多个轨要**每轨一个 sink**，都 `connect_new(&stream.mixer())` 才是真混音。append 到同一个 sink 会排队只响一个。

### 6.4 flac/mp3 解码器不支持 seek
播放源优先用 **wav**（`for ext in ["wav","flac","mp3"]`），否则左右箭头/进度条跳转无效。

### 6.5 播完重建 mixer
播完后 sink 的 source 被消费、empty=true，play/seek 无效。用独立 `playhead`（秒）+ 检测 ended → `rebuild_mixer` 从指定位置重建。

### 6.6 分离必须固定 seed
demucs 的 `shifts>0` 用 `random.randint` 随机位移。已固定 `seed=42`，两次分离字节级一致（GUI 与脚本产物才能一一对应）。

### 6.7 BPM 不写死
从音频用 beat-this 检测真实 BPM（这首歌 85.7），记谱用 ×2（≈171）。`align_midi_time.py` 统一时间轴，禁止写死 120。

### 6.8 转录 MIDI 过滤杂轨
`separate.py` 的 `clean_midi`：只保留骨架轨+音符最多的主乐器轨，删掉 MuScriptor 幻觉出的杂轨。

### 6.9 批量转录
`batch_transcribe.py`：模型只加载一次循环转录所有轨（GUI 导出 MIDI 不卡的關鍵），ExportOptions 不传 bpm（与逐轨同源），align 读同一缓存。

### 6.10 catch_unwind 防崩溃
所有 Slint 回调包在 `guard()`（catch_unwind）里，panic 只写 `.tmp/crash.log`，不跨 FFI 边界触发 SIGILL。崩溃日志第一行排查。

---

## 7. 如何测试（本次全面测试用的命令）

后端单独测（无需 GUI）：
```bash
cd /Volumes/haidragon-F/琴谱/code/audio2score
export TORCH_HOME="$PWD/.torch" HF_HUB_OFFLINE=1 TMPDIR="$PWD/.tmp"
# 导出测试
echo '{"dir":"output/stems/春娇与志明","outdir":".tmp/导出测试","rows":[...],"merge":{...}}' \
  | .venv/bin/python scripts/backend.py export 2>/dev/null
# 对比产物（GUI vs 脚本）
.venv/bin/python scripts/compare_outputs.py 目录A 目录B
# 语法检查
.venv/bin/python -m py_compile scripts/*.py
```

GUI 编译/启动：
```bash
cd gui && export PATH="$HOME/.cargo/bin:$PATH" && cargo build --release
cp target/release/stem-studio "音轨工坊.app/Contents/MacOS/stem-studio"
find "音轨工坊.app" -name '._*' -delete
open "音轨工坊.app" && sleep 4 && pgrep -fl stem-studio
cat ../.tmp/crash.log   # 应为空
```

> 注意：本机工具 shell 无图形会话，无法替用户截图窗口；所有 GUI 逻辑用后端调用 + Rust 单元测试（src/bin/*_test.rs）验证。

---

## 8. 当前状态 / 待办

- 已完成：音源分离、转录、统一时间轴、GUI 全套交互、导出弹框、BPM/拍号、批量转录、可复现。
- 商业化：DMG 打包脚本 `gui/build_dmg.sh` 已写（精简 venv + 模型全打包），**未实际执行**（体积约 11G，之前磁盘不足，已清理系统盘腾出空间；需用户确认后再跑）。
- 已知限制：拍号调整只改 UI 显示，未写进 MIDI；"全分轨同步变速"只重排 MIDI tick，音频不变速。
- 测试：见 `TEST_REPORT.md`（本次全面测试报告）。
