# audio2score

MP3 → MusicXML，本地离线。转录用 MuScriptor large 1.4B（多乐器输出最全），制谱可选 DuET。
也支持 **MP3 → 独立音轨**（音源分离，人声/鼓/贝斯等）。
所有文件（依赖、模型、缓存、临时文件、输出）都锁在本目录内，不写系统目录。

## 🖥️ 图形界面：音轨工坊 Stem Studio（推荐）

不想敲命令就用 GUI，一个窗口完成「打开 MP3 → 提取音轨 → 试听 → 看 MIDI → 合并」：

深色主题界面。**推荐双击运行**：`gui/音轨工坊.app`（标准 macOS App，双击不崩）。

命令行方式：
```bash
cd /Volumes/haidragon-F/琴谱/code/audio2score/gui
./target/release/stem-studio          # 首次需 cargo build --release
```

> 若崩溃，看 `../.tmp/crash.log`（panic 已自动记录）。改界面后 `cargo build --release`
> 并重新打包 App（把新二进制覆盖到 `音轨工坊.app/Contents/MacOS/`）。

界面分五区：① 打开 MP3 + 开始提取（自动检测 BPM，不写死）；② 音轨列表
（每轨可试听音频、MIDI 试听、查看钢琴卷帘，勾选要合并的轨）；③ MIDI 钢琴卷帘视图；
④ 合并面板（勾选/排序/时间轴对齐/导出，人声自动置顶、tempo 一致校验）；⑤ 日志。
后端是 `scripts/backend.py`（JSON 协议），算法复用下面所有脚本，结果一致。

> 源码在 `gui/`（Rust + Slint），改界面后 `cargo build --release`。
> crates.io 走项目内 `.cargo/config.toml` 的 rsproxy 镜像；Rust 在 `~/.cargo/bin`（需加入 PATH）。

## 音轨分离（命令行，推荐先试这个）

如果「直接转成五线谱」效果不好，更实用的是先把混音拆成独立音轨（能听、能用）：

```bash
cd /Volumes/haidragon-F/琴谱/code/audio2score

# 4 轨（默认，质量最好）：人声 / 鼓 / 贝斯 / 其他
./separate.sh <音频文件> [输出名] [4s|6s] [wav|mp3|flac] [midi:0|1]
./separate.sh samples/headache_10s.mp3 demo
./separate.sh "/path/歌.mp3" demo 6s mp3        # 6 轨，另含吉他/钢琴
./separate.sh "/path/歌.mp3" demo 6s wav 1      # 6 轨 + 每轨同时导出 .mid
```

产物在 `output/stems/<输出名>/`：`drums.wav`、`bass.wav`、`vocals.wav` …（6s 另有
`guitar.wav`、`piano.wav`）；末位传 `1` 时每轨再附一个同名 `.mid`（音符数据，可拖进
打谱软件编辑）。只想要某几轨、或单独导出 MIDI 时直接调 Python：

```bash
.venv/bin/python scripts/separate.py <音频> <输出目录> --model 4s --stems vocals,bass
.venv/bin/python scripts/separate.py <音频> <输出目录> --model 4s --format flac --midi
```

说明：
- 音频格式三选一：`wav`（无损、通用）、`flac`（无损、约 wav 一半体积）、`mp3`（192kbps、最小）。
- `--midi` 用 MuScriptor 把每个音轨转录成 `.mid`（旋律轨如人声/钢琴/吉他效果较好；
  鼓/其他这类无明显音高的轨转录意义有限）。转录较慢：首次加载 5.1G 模型，之后每轨约 1–2 秒/10 秒音频。
  转录后会自动清理：只保留骨架轨 + 音符最多的主乐器轨，去掉 MuScriptor 幻觉出的零星杂轨
  （如钢琴轨里混进的几个贝斯/人声音符），保证每条 `.mid` 只有单一乐器。
  还会统一时间轴到**歌曲真实速度**（不写死）：`align_midi_time.py --audio <原音频>` 用 beat-this
  自动检测真实 BPM（默认 ×2 记谱，谱面宽松），各轨按同一速度排 tick，合并后播放时长=原曲、
  不会忽快忽慢。也可 `--bpm 171` 手动指定。MuScriptor 逐轨独立猜 tempo 导致的错位由此消除。
  `align_midi_time.py` 可单独重对齐。
- 4s 用 torch + MPS（Apple Silicon），质量最好；6s 用 MLX，能提吉他/钢琴，
  但官方注明**钢琴音轨效果一般**。`--shifts` 调大更准但更慢。
- 全程离线，不依赖 ffmpeg / MuseScore；mp3 用 lameenc 编码（普通播放器可正常播放，
  但 Python 的 libsndfile 可能读不了这种 mp3，需要程序读取时请用 wav/flac）。
- 实测：10 秒音频分离 MPS 约 1–4 秒；4 分钟歌曲约 1 分钟内。
  带 `--midi` 时因加载转录模型，整体会多几十秒。

## 转谱用法（原功能）

两条路线，按你要「全乐器」还是「能读的谱」选：

```bash
cd /Volumes/haidragon-F/琴谱/code/audio2score

# 路线 A：全 6 轨原样铺成五线谱（人声/鼓都在），谱面拥挤，仅适合看音高
./transcribe.sh <音频文件> [输出名]

# 路线 B：抽单轨 + DuET 制谱（调号/分手/连音线/装饰音/双谱表），推荐
./transcribe_duet.sh <音频文件> [输出名] [轨道名或序号]
# 例：
./transcribe_duet.sh "/Users/huan/Downloads/我好喜欢你.mp3" 我好喜欢你 piano
./transcribe_duet.sh samples/headache_10s.mp3 demo 1
```

产物在 `output/`：路线 A 出 `<名>.mid` + `<名>.musicxml`；路线 B 出
`<名>_score.musicxml` + `duet_<名>_*/`（含 score.mid / notes.json / review.json / report.json）。
直接拖进 AgMusic / MuseScore 编辑。**两条路线都不使用 MuseScore**。

> 其它开源转换项目（DuET / M2ST / P2S Local / Dettato / Transkun / Songscription 等）
> 的完整对比、许可证、指标与本方案选型理由见 **[ALTERNATIVES.md](ALTERNATIVES.md)**。

## 已固化的配置

- **MuScriptor large**：`models/muscriptor-large/model.safetensors`（5.47GB，SHA 与官方一致），
  取自开放镜像 `sonic-coder/muscriptor-large`，config 为 `variant=large, dim=1536, layers=48`。
- **beat-this final0**：`models/beat-this/final0.ckpt`（77.3MB，SHA256
  `8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331`），
  镜像 `Audante/beat-this-final0`。副本放在 `.torch/hub/checkpoints/beat_this-final0.ckpt`，
  通过 `TORCH_HOME` 指向本目录，避开通往 `cloud.cp.jku.at` 的慢速下载。
- Python 3.12 venv 在 `.venv/`，muscriptor 0.4.0 + torch 2.15 + music21 10.5.2 + pandas/scipy。
- **DuET**：`models/duet/`（409MB，SHA256 与官方 config 声明一致），源码在 `vendors/DuET/`
  （zip 解包，靠 `PYTHONPATH` 挂载，绕过中文路径下 setuptools 的 metadata bug）。
  权重 `Wayne42/DuET` 非 gated，从 hf-mirror 匿名下载，不需要 HF token。
  语音/制谱全程 `--offline`，模型直接从本地目录读 config + safetensors。
- 全程 `HF_HUB_OFFLINE=1`，零外网请求；`TMPDIR` / `TORCH_HOME` / `HOME`(music21) / pip 缓存
  全部指向本目录内部。

## 测试结果（2026-12-05）

官方示例 `samples/headache_10s.mp3`（10 秒）→ MPS 上 **14.66 秒转录完成**：

| 轨 | 乐器 | 音符数 |
|---|---|---|
| 1 | clean electric guitar | 36 |
| 2 | electric bass | 36 |
| 3 | drums | 76 |

输出 `output/headache_10s.musicxml`（85KB，MusicXML 4.0）。

《我好喜欢你》4分13秒 → large 转录 5分12秒，出 **6 轨 / 1945 音符**。
但用户反馈「谱面效果不行」：实测 6 个声部把人声和鼓一起铺进五线谱、**0 处调号**、
最大 7 音和弦、951 个休止符、offset 乱跳、含 0.33/0.167 碎时值。
诊断结论：**不是识别不准，是缺「performance MIDI → 可读乐谱」这一环**（详见 ALTERNATIVES.md）。

### 追加：DuET 制谱实测（同曲 A/B）

`output/我好喜欢你_piano.mid`（抽出钢琴轨，1139 note_on）→ DuET CPU **59 秒**出
`output/duet_piano/score.musicxml`：

| 指标 | A: music21 直转 | B: DuET 制谱 |
|---|---|---|
| 声部 | 6（含人声/鼓） | 2（钢琴双谱表） |
| 调号 | 无 | `<fifths>2</fifths>` D 大调 |
| 音符/和弦 | 1587 | 875 |
| 休止符 | 951 | 101 |
| 连音线 / 装饰音 | 64 / 0 | 238 / 13 |
| 速度力度 | 无 | ♩=128、ff |

B 版只保留钢琴一轨——这是「谱面可读」的取舍；要多乐器需逐轨分别跑或上 demucs 分离流水线。

## 目录结构

```
.venv/                  Python 环境
models/                 模型权重（muscriptor-large / beat-this / duet）
vendors/DuET/           DuET 源码（PYTHONPATH 挂载，未 pip 安装）
.torch/hub/checkpoints/ beat-this 本地缓存
.cache/                 pip / music21 缓存
.tmp/                   临时文件
samples/                测试音频
output/                 MIDI + MusicXML 产物
scripts/midi2xml.py     MIDI→MusicXML（music21，无 MuseScore）
scripts/extract_track.py 从多轨 MIDI 抽单轨（保留原始 timing）
scripts/separate.py      音源分离核心（torch 4s / MLX 6s）
scripts/align_midi_time.py 统一多轨 MIDI 到 170BPM 时间轴（合并前必做）
scripts/merge_midi.py    合并多个已对齐 MIDI（人声置顶、校验 tempo 一致、鼓轨避开 ch9 防拆件）
separate.sh             音轨分离一键脚本（人声/鼓/贝斯/吉他/钢琴…）
models/demucs/          demucs 分离权重（htdemucs 4s / htdemucs_6s）
transcribe.sh           路线 A：全乐器一键转换
transcribe_duet.sh      路线 B：抽轨 + DuET 可读谱一键转换
ALTERNATIVES.md         其它开源转换项目完整清单
```

尚未做：macOS app 打包（等能力验证通过后再做）。
