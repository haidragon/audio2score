# 模型权重来源与接入说明

> 本项目的模型权重**不随 git 提交**（体积大 + 部分有 NC 许可限制）。这份文档说明每个模型从哪来、什么许可、怎么下载到本地 `models/` 目录接上。
> 本地路径全部是相对项目根目录的 `models/`，代码里通过 `ROOT/models/...` 读取（见 `scripts/separate.py` / `scripts/batch_transcribe.py`）。

---

## 总览

| 本地文件 | 用途 | 大小 | 许可 | 来源 |
|---|---|---|---|---|
| `models/muscriptor-large/model.safetensors` + `config.json` | 音频 → MIDI 转录 | 5.1 GB | **CC BY-NC 4.0（非商用）** | Kyutai/Mirelo `muscriptor` large |
| `models/demucs/htdemucs_4s.safetensors` + config | 4 轨音源分离 | 80 MB | MIT（代码）/ Meta 权重条款 | Meta `demucs` htdemucs |
| `models/demucs/htdemucs_6s.safetensors` + config | 6 轨音源分离 | 52 MB | MIT（代码）/ Meta 权重条款 | Meta `demucs` htdemucs_6s |
| `models/beat-this/final0.ckpt` | BPM/拍点检测 | 77 MB | MIT | CPJKU `beat_this` |
| `models/duet/model.safetensors` + config |  piano MIDI → MusicXML（制谱，可选） | 409 MB | 代码 MIT / 权重 CC BY-NC 4.0 | `Wayne42/DuET` |

---

## 各模型的默认能力、优点与在流水线里的位置

这 4 个模型是**各管一段、串成一条流水线**，没有一个能替代另一个；也不是每次都全用。

```
MP3 ──(Demucs 6s 拆轨)──> 6 条独立音轨
                              │
                              ├─(beat-this 测速)──> BPM（显示 171.4，不写死）
                              │
                              └─(MuScriptor 点轨转录)──> 该轨 MIDI 音符
MIDI ──(DuET 排谱，仅命令行)──> 可读五线谱 MusicXML
```

### 1. Demucs 6s（音源分离）
- **默认能力**：把混音一次拆成 6 条独立轨（人声/鼓/贝斯/其他/吉他/钢琴）。
- **优点**：少数能一次出 6 轨的开源模型（多数分离模型只有 4 轨）；Hybrid Transformer 双域架构，MUSDB 基准 SDR≈9.0dB，Meta 出品。
- **为什么选它**：要"全轨道"它就是现成最优解。代价：piano 轨串音偏多（官方也承认 6s 的钢琴质量一般）。
- **何时用**：点「开始提取音轨」，GUI 固定用 6s（4s 版本 GUI 不用）。

### 2. beat-this（测速 / 拍点）
- **默认能力**：从音频检测 BPM、拍点、downbeat。
- **优点**：不需要 DBN 后处理就能准确测速（ISMIR 2024 核心卖点），一个 transformer 直接出，又快又准；模型仅 77MB，秒出结果。
- **为什么选它**：实现"不写死 BPM、从音频测真实速度"——本项目测出 85.7，×2 记谱约 171。
- **何时用**：提取时自动测一次。

### 3. MuScriptor large（音频 → MIDI）
- **默认能力**：整曲多乐器转录——一次听整首混音，识别 35 种乐器分别写 MIDI 音符。
- **优点**：当前最准的开源多乐器转录模型（Kyutai/Mirelo）；别的转录模型大多只能单轨（如 basic-pitch），它能整曲多乐器同时转。1.4B 参数 large 版。
- **为什么选它**：要"从分离出的轨得到音符"，它质量最好。代价：5.1G、加载慢、吃内存——点音符时加载的就是它。
- **何时用**：点某轨的「音符」按钮时现场转录（已有缓存则秒开）。

### 4. DuET（MIDI → 五线谱）
- **默认能力**：钢琴演奏 MIDI → 可读 MusicXML 乐谱，擅长处理演奏表情（rubato/力度/踏板），推断调号、分手、连音线、装饰音。
- **优点**：普通 MIDI→谱工具处理不了带演奏细节的"未量化演奏 MIDI"，DuET 专门把它整理成能看能弹的规范谱面。
- **为什么选它**：转录出的原始 MIDI 直接丢进制谱软件会很难看，DuET 做最后的"排版整理"。
- **何时用**：仅命令行 `transcribe_duet.sh` 制谱时；**GUI 流程不加载它**。

### 是否全部使用？
**否，按功能分工**：
- 提取音轨 → 只加载 Demucs + beat-this（小，不卡）
- 点音符 → 才加载 MuScriptor（5.1G，慢的那个）
- 出五线谱 → 才用 DuET（仅命令行）

---

## 1. MuScriptor large（转录，5.1 GB）

- **官方仓库**：https://github.com/muscriptor/muscriptor
- **模型页**：https://huggingface.co/muscriptor/muscriptor-large （large 变体，1.4B 参数）
- **许可**：代码 MIT；**权重 CC BY-NC 4.0（非商用）**——商用需另行授权
- **本地接入**：`models/muscriptor-large/model.safetensors` + `config.json`，代码 `batch_transcribe.py` 用 `TranscriptionModel.load_model(weights_path=...)` 直接读本地文件
- **下载方式**（需先接受 HF 许可 + 登录）：

```bash
pip install -U huggingface_hub
huggingface-cli login              # 需接受 muscriptor-large 的 CC BY-NC 许可
huggingface-cli download muscriptor/muscriptor-large \
  --local-dir models/muscriptor-large
```

> 国内可用镜像：`HF_ENDPOINT=https://hf-mirror.com huggingface-cli download ...`
> 本地 config.json 标记 `variant=large, dim=1536, num_layers=48`，对应官方 large。

---

## 2. Demucs htdemucs 4s / 6s（音源分离）

- **官方仓库**：https://github.com/adefossez/demucs （Meta/Facebook Research，Hybrid Transformer Demucs v4）
- **官方权重原始地址**（`dl.fbaipublicfiles.com`）：
  - htdemucs（4s）：`https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th`
  - htdemucs_6s：`https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th`
- **safetensors 镜像**（本项目用的是 safetensors 格式，config 配套）：https://huggingface.co/AEmotionStudio/htdemucs-models
  - `htdemucs.safetensors`（4 轨）、`htdemucs_6s.safetensors`（6 轨）+ 各自 `*_config.json`
- **许可**：代码 MIT；权重按 Meta 上游条款（研究用途）
- **本地接入**：`models/demucs/htdemucs_4s.safetensors` / `htdemucs_6s.safetensors` + 对应 config，`separate.py` 的 `MODEL_FILES` 指向这里
- **下载方式**：

```bash
# 方式A：从 safetensors 镜像（推荐，跟本地格式一致）
huggingface-cli download AEmotionStudio/htdemucs-models \
  htdemucs.safetensors htdemucs_6s.safetensors \
  htdemucs_config.json htdemucs_6s_config.json \
  --local-dir models/demucs

# 方式B：让 demucs 官方自动下载（.th 格式，首次推理自动缓存到 TORCH_HOME）
# 见 separate.py，TORCH_HOME 指向 .torch/
```

> 本地 config 里 `sources: ['drums','bass','other','vocals','guitar','piano']` 确认是 6s 变体。

---

## 3. Beat This! final0（BPM/拍点检测，77 MB）

- **官方仓库**：https://github.com/CPJKU/beat_this （ISMIR 2024 论文，JKU Linz）
- **官方权重地址**：`https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt`
- **镜像**：https://huggingface.co/oulianov/beat_this （`final0.ckpt`）；或 `AEmotionStudio/muscriptor-models` 的 `shared/beat_this_final0.ckpt`
- **许可**：MIT（代码 + 权重）
- **本地接入**：`models/beat-this/final0.ckpt`，`align_midi_time.py` 通过 `TORCH_HOME` 让 beat-this 包找到它
- **校验**：本地文件 SHA256 = `8c328b45f59d8dd3...`，与官方 `final0.ckpt` 的 SHA256 **完全一致**（已核实）
- **下载方式**：

```bash
# 官方直链（若 cloud.cp.jku.at 慢，本地代码已用 TORCH_HOME 避开）
curl -L "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt" \
  -o models/beat-this/final0.ckpt
# 或镜像
huggingface-cli download oulianov/beat_this final0.ckpt --local-dir models/beat-this
```

---

## 4. DuET（制谱，可选，409 MB）

- **官方仓库**：https://github.com/wei-zeng98/DuET
- **模型页**：https://huggingface.co/Wayne42/DuET （非 gated，匿名可下）
- **许可**：代码 MIT；权重 CC BY-NC 4.0（非商用）
- **本地接入**：`models/duet/model.safetensors` + `config.json`；源码在 `vendors/DuET/`（未 pip 安装，通过 PYTHONPATH 挂载）
- **下载方式**（国内走 hf-mirror）：

```bash
HF_ENDPOINT=https://hf-mirror.com huggingface-cli download Wayne42/DuET \
  --local-dir models/duet
```

> 已核实本地 `models/duet/` 权重 SHA256 与官方 config 声明一致。

---

## 怎么确认下载对了

下载后用 SHA256 校验（前 16 位）：

| 文件 | 本地 SHA256 前16位 |
|---|---|
| beat-this/final0.ckpt | `8c328b45f59d8dd3`（=官方） |
| muscriptor-large/model.safetensors | `ac4eb6ea87dfc26b` |
| duet/model.safetensors | `89e07104358ca55e` |
| demucs/htdemucs_6s.safetensors | `91bf1175c95f6c17` |
| demucs/htdemucs_4s.safetensors | `d3cb2f212d065294` |

```bash
shasum -a 256 models/beat-this/final0.ckpt   # 应 8c328b45f59d8dd3...
```

---

## 下载后怎么接上

1. 把所有模型按上表路径放进 `models/`（保持文件名一致）
2. 分离：`separate.py` 自动读 `models/demucs/`，无需额外配置
3. 转录：`batch_transcribe.py` 读 `models/muscriptor-large/model.safetensors`
4. 测速：`TORCH_HOME` 指向 `.torch/`，beat-this 从 `models/beat-this/` 读
5. 制谱（可选）：把 `vendors/DuET/` 加入 PYTHONPATH，`models/duet/` 放权重

跑一遍自测确认：
```bash
echo '{}' | .venv/bin/python scripts/backend.py list_models   # 看模型列表
.venv/bin/python scripts/backend.py detect_bpm <<< '{"audio":"samples/headache_10s.mp3"}'  # 测速
```

---

## 许可提醒（重要）

- **MuScriptor large 与 DuET 权重都是 CC BY-NC 4.0（非商用）**。如果用于商业产品，必须自行取得商业授权——本项目不能替你规避这个限制。
- Demucs 权重按 Meta 上游条款，Beat This 是 MIT。
- 模型权重不属于本仓库代码许可；下载即表示你同意各模型自己的许可条款。
