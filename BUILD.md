# 音轨工坊 Stem Studio — 构建与依赖文档

> 面向接手者：这份文档说明「这是什么、目录怎么组织、依赖是什么、怎么从零编译、怎么跑、脚本各自干什么、常见坑」。
> 配套文档：`HANDOFF.md`（功能/架构接手）、`UI_HARD_RULES.md`（UI 硬规则，改界面前必读）、`TEST_REPORT.md`（测试报告）、`README.md`（用户使用说明）。

---

## 1. 项目是什么

把一首 MP3 拆成独立音轨（人声/鼓/贝斯/其他/吉他/钢琴），每轨导出 `wav / flac / mp3 / mid` 四种文件；带一个 Rust + Slint 桌面 GUI 做可视化操作。

- **前端**：Rust + Slint（目录 `gui/`）
- **后端**：Python 脚本（目录 `scripts/`），GUI 通过「stdin 传 JSON、stdout 收 JSON」的协议调用
- **算法**：Demucs 音源分离、MuScriptor MIDI 转录、beat-this 测速、mido 合并 MIDI
- **原则**：全程离线，所有依赖/模型/缓存/产物锁在项目目录内，不写系统目录

---

## 2. 目录结构（哪些是源码、哪些是生成物）

```
audio2score/
├── gui/                        # Rust + Slint 前端【源码，需提交】
│   ├── Cargo.toml              #   Rust 依赖清单
│   ├── Cargo.lock              #   依赖精确版本（需提交，保证可复现）
│   ├── build.rs                #   编译 Slint 的构建脚本（含 fluent-dark 样式）
│   ├── .cargo/config.toml      #   crates.io 镜像配置（rsproxy）
│   ├── src/main.rs             #   Rust 主逻辑（后端调用/播放/交互）
│   ├── src/main.slint          #   Slint 界面定义（深色主题）
│   └── 音轨工坊.app/            #   打包好的 macOS App【生成物，一般不提交】
├── scripts/                    # Python 后端【源码，需提交】
│   ├── backend.py              #   GUI 调用的统一 JSON 协议入口（12 个子命令）
│   ├── separate.py             #   Demucs 音源分离 + 转录 + 清理杂轨
│   ├── batch_transcribe.py     #   模型只加载一次的批量转录
│   ├── align_midi_time.py      #   BPM 检测 + MIDI 时间轴对齐
│   ├── merge_midi.py           #   多轨 MIDI 合并（人声置顶/避 ch9）
│   ├── extract_track.py        #   单文件提取工具
│   ├── midi2xml.py             #   MIDI → MusicXML（转谱用）
│   ├── compare_outputs.py      #   GUI 与脚本结果一致性对比工具（测试用）
│   └── __pycache__/            #   【生成物，排除】
├── models/                     # 模型权重【大文件，不提交，见第 5 节】
├── .venv/                      # Python 环境【大文件，不提交，见第 4 节】
├── output/                     # 产物【生成物，不提交】
├── samples/ 样本/               # 测试音频【样本，可提交可排除】
├── vendors/DuET/               # DuET 源码（PYTHONPATH 挂载，未 pip 安装）
├── separate.sh / transcribe*.sh  # 命令行入口脚本【源码，需提交】
├── README.md / PLAN.md / HANDOFF.md / TEST_REPORT.md / UI_HARD_RULES.md  # 文档【需提交】
└── .gitignore                  # 排除生成物/大文件
```

---

## 3. 依赖清单（真实版本，来自 Cargo.lock 与 site-packages）

### 3.1 Rust 前端（`gui/Cargo.toml`）

| 依赖 | 声明版本 | 锁定版本 | 用途 |
|---|---|---|---|
| `slint` | 1.12 | **1.19.1** | UI 框架 |
| `slint-build` | 1.12 | **1.19.1** | 构建时编译 `.slint` |
| `rodio` | 0.21 | **0.21.1** | 音频播放（真混音/暂停/seek/音量/声像） |
| `serde_json` | 1 | 1.0.157 | 解析后端 JSON |
| `serde` | 1 | — | derive（当前未直接使用，可清理） |

间接关键依赖：`cpal 0.16`（rodio 的音频后端，macOS 走 CoreAudio）。

> 注：Cargo.toml 写 `slint="1.12"` 是**最低版本**语义，Cargo.lock 锁到 1.19.1。提交 Cargo.lock 保证别人编译到同一版本。

### 3.2 Python 后端（`.venv`，Python 3.12）

关键包（实际安装版本）：

| 包 | 版本 | 用途 |
|---|---|---|
| `demucs` / `demucs-mlx` | 4.1.0 / 1.6.1 | 音源分离（4s 用 torch，6s 用 MLX） |
| `torch` / `torchaudio` | 2.15.0 / 2.11.1 | 推理（MPS/CPU） |
| `mlx` / `mlx-audio-io` / `mlx-spectro` | 0.32.5 / 1.3.24 / 0.9.10 | Apple Silicon 加速 |
| `muscriptor` | 0.4.0 | 音频 → MIDI 转录 |
| `beat-this` | 1.1.0 | 音频测速（BPM） |
| `soundfile` | 0.14.0 | 音频读写（libsndfile） |
| `numpy` | 2.5.5 | 数组处理 |
| `mido` | 1.3.3 | MIDI 读写/合并 |
| `safetensors` | 0.8.0 | 模型权重加载 |
| `lameenc` | 1.9.0 | MP3 编码（不依赖 ffmpeg） |

完整 97 个包由 `.venv` 提供；`pip list` 若不可用，读 `.venv/lib/python3.12/site-packages/*.dist-info/METADATA` 里的 Version。

---

## 4. 从零搭建环境（新机器）

### 4.1 Python 后端

```bash
cd <项目根目录>
python3.12 -m venv .venv
.venv/bin/pip install torch==2.15.0 torchaudio==2.11.1 demucs==4.1.0 \
  muscriptor==0.4.0 beat-this==1.1.0 soundfile==0.14.0 numpy==2.5.5 \
  mido==1.3.3 safetensors==0.8.0 lameenc==1.9.0
# Apple Silicon 另需：
.venv/bin/pip install mlx==0.32.5 demucs-mlx==1.6.1
```
> 版本以本机实测为准（见 3.2）。`vendors/DuET/` 是制谱用的可选源码，通过 `PYTHONPATH` 挂载，未 pip 安装。

### 4.2 Rust 前端

1. 安装 Rust（rustup）：`curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh`
2. 确认 rustc/cargo 在 PATH（`~/.cargo/bin`）
3. crates.io 走项目内镜像：`gui/.cargo/config.toml` 已配 `rsproxy.cn`，无需额外操作
4. 编译：见第 5 节

> 当前机器 rustc/cargo 版本 1.100.0；编译 Slint 约需几百 MB 到 1GB 的 `gui/target` 空间。

---

## 5. 模型权重（不随源码提交，需单独获取）

> **完整的模型来源 URL、许可、SHA256 校验、下载后如何接上，见 `MODELS.md`。**
> 一键下载脚本：`python scripts/download_models.py <demucs|beat-this|muscriptor|duet|all>`（国内可设 `HF_ENDPOINT=https://hf-mirror.com`）。

简述：

| 模型 | 文件 | 大小 | 用途 |
|---|---|---|---|
| MuScriptor large | `models/muscriptor-large/model.safetensors` + config.json | 5.1 GB | MIDI 转录 |
| beat-this | `models/beat-this/final0.ckpt` | 77 MB | BPM 检测 |
| DuET | `models/duet/model.safetensors` + config.json | 409 MB | 制谱（可选） |
| Demucs 4s | `models/demucs/htdemucs_4s.safetensors` + config | 80 MB | 4 轨分离 |
| Demucs 6s | `models/demucs/htdemucs_6s.safetensors` + config | 52 MB | 6 轨分离 |

- Demucs 权重由 `scripts/separate.py` 从本地 `models/demucs/` 读取；`TORCH_HOME` 指向 `.torch/` 避开慢速下载。
- MuScriptor 权重本地 `model.safetensors` 直接读；`HF_HUB_OFFLINE=1` 全程离线。
- DuET 权重 `Wayne42/DuET` 非 gated，从 hf-mirror 匿名下载。

> 提交仓库时 `models/` 整个排除（5.7GB）。新机器需按上述来源自行补齐。

---

## 6. 怎么编译

```bash
cd <项目根目录>/gui
export PATH="$HOME/.cargo/bin:$PATH"
cargo build --release        # 产物：gui/target/release/stem-studio
```

`build.rs` 会用 `slint-build` 编译 `src/main.slint`，并强制 `fluent-dark` 深色样式（原生控件自动深色）。改了 `.slint` 必须重新 `cargo build --release`。

### 打包成 macOS App

```bash
cd gui
cp target/release/stem-studio "音轨工坊.app/Contents/MacOS/stem-studio"
find "音轨工坊.app" -name '._*' -delete    # 外置卷会生成 AppleDouble 伴生文件，必须清
```
App 结构：`音轨工坊.app/Contents/{Info.plist, MacOS/stem-studio, Resources/}`；`Resources/scripts/` 放后端 Python 脚本副本（打包时同步进去）。

> 崩溃日志写 `<项目根>/.tmp/crash.log`（panic hook 自动记录）。

---

## 7. GUI 与后端怎么协作（数据流）

```
用户点按钮 (Slint 回调)
   → Rust on_* 回调 (main.rs)
   → 耗时任务 spawn_task 丢后台线程（不卡 UI）
   → call_backend(cmd, JSON) 启动 .venv/bin/python scripts/backend.py <cmd>
        stdin 写 JSON 参数，stderr 收 {"log":..,"pct":..} 进度，stdout 收一行结果 JSON
   → invoke_from_event_loop 回 UI 线程更新界面
```

- 后端路径常量写在 `gui/src/main.rs` 顶部（`ROOT`/`PY`/`BACKEND`），**打包时是绝对路径**（指向本项目目录）。
- 后端 `backend.py` 子命令：`probe / detect_bpm / list_models / list_stems / separate / merge / waveform / waveforms / midi_notes / view_midi / render_midi / export / set_tempo`（共 13 个）。
- 协议细节见 `HANDOFF.md` 第 4 节。

---

## 8. 脚本各自干什么（`scripts/`）

| 脚本 | 作用 | 被谁调用 |
|---|---|---|
| `backend.py` | GUI 统一入口；13 个子命令；JSON 协议 | GUI (`main.rs`) |
| `separate.py` | Demucs 分离 + 转录；`clean_midi` 过滤杂轨；固定 seed 可复现 | backend / 命令行 |
| `batch_transcribe.py` | 模型加载一次循环转录所有轨（比逐轨快） | backend(`separate`) |
| `align_midi_time.py` | `detect_bpm`/`resolve_bpm`/`align`；BPM 不写死按音频测 | backend / separate |
| `merge_midi.py` | 多轨合并：人声置顶、鼓避 ch9、tempo 一致校验 | backend(`merge`) |
| `extract_track.py` | 单文件提取工具 | 命令行 |
| `midi2xml.py` | MIDI → MusicXML | 制谱流程 |
| `compare_outputs.py` | 对比两目录产物是否一一对应（测试用） | 测试 |

命令行入口：`separate.sh`（分离）、`transcribe.sh` / `transcribe_duet.sh`（转录制谱）。

---

## 9. 如何验证（自测）

```bash
# 后端语法
.venv/bin/python -m py_compile scripts/*.py
# 基础子命令冒烟
echo '{}' | .venv/bin/python scripts/backend.py list_models
# 导出功能全面测试
TEST_REPORT.md 记录了 19 项导出测试 + R1-R7 回归测试方法与结果
# GUI 编译
cd gui && cargo build --release
```
样本：`samples/headache_10s.mp3`（10 秒，快速测）、`样本/ 春娇与志明...mp3`（整首，205 秒）。

---

## 10. 常见问题（踩过的坑）

1. **slint 样式白块**：`build.rs` 已强制 `fluent-dark`，别改回默认样式。
2. **填充条从中间往两边**：Slint 的 `Rectangle` 不写 `x` 默认居中！所有进度条/滑块填充必须显式 `x: 0`（见 `UI_HARD_RULES.md`）。
3. **rodio Sink 默认播放态**：append 后不调 `pause()` 会自动播；`rebuild_mixer` 已处理。
4. **Sink 是串行队列不是混音**：多轨同时播必须每轨一个 sink 共享一个 `stream.mixer()`。
5. **flac/mp3 不支持 seek**：播放源优先 wav；seek 需重建 mixer。
6. **分离结果不一致**：demucs `shifts>0` 用随机位移；`separate.py` 已固定 seed=42。
7. **BPM 写死 120**：已从音频检测（85.7×2≈171）；别写死。
8. **外置卷 `._` 伴生文件**：App bundle 内必须 `find ... -name '._*' -delete`，否则干扰启动。
9. **进度条不动**：`progress` 曾因整数除法（int/100=0）不动，已改 float。
10. **转录慢吃满内存**：批量转录只加载一次模型；GUI 默认不转录，点音符才现场转。

---

## 11. Git 提交约定

- `.gitignore` 排除：`.venv/`、`models/`、`output/`、`gui/target/`、`gui/音轨工坊.app/`、`.tmp/`、`__pycache__/`、`._*`、`*.mid` 产物等。
- 提交内容：源码（`scripts/`、`gui/src/`、`gui/Cargo.*`、`gui/build.rs`、`gui/.cargo/`）、shell 脚本、所有 `.md` 文档、`.gitignore`。
- Cargo.lock 必须提交（可复现构建）。
- 对外名称是「音轨工坊 Stem Studio」，源码目录名 `audio2score-studio` 是内部包名，注意区分。
