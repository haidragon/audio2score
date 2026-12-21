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
