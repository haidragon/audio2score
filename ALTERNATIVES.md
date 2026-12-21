# MP3 → 乐谱：别的开源转换项目清单（2026-12 调研 + 本机实测）

## 0. 先说结论：你的「效果不行」不是识别不准，是缺了「制谱」这一环

对 `output/我好喜欢你.musicxml`（MuScriptor large + music21 直转）做的实测统计：

| 症状 | 实测数据 | 说明 |
|---|---|---|
| 声部数 | **6 轨** | acoustic piano / voice / drums / electric bass / distorted guitar / clean guitar 全铺成五线谱 |
| 调号 | **0 处** | 音高明明只用了 `{C#,D,E,F#,G,A,B}` 七个音（D 大调），却全按 C 大调硬写，一堆临时升号 |
| 和弦厚度 | 最大 **7 音同时发声** | 混音里所有乐器被叠到同一轨 |
| 节奏 | offset 乱跳 `2.0→3.0→3.33→0.0` | 多 voice 交错、未做 voice/staff 分离 |
| 休止符 | **951 个** | 用休止符硬填空白，谱面碎 |
| 时值 | 含 `0.33 / 0.167 / 0.083` | 未经制谱规整 |

**行业共识**（P2S Local 规格文档、Klangio / Songscription 两家的技术博客都这么写）：
> Audio → performance MIDI 已接近饱和（Transkun v2 在 MAESTRO 上 note F1 **98.3**）；
> **performance MIDI → 可读乐谱**（小节线、时值、分手、调号、连音线、装饰音）才是真正的瓶颈。

Songscription **自己发的** 2026-10 评测（250 首曲子，分数越高越好；厂商自评，见第 4 节）：

| 系统 | 多乐器→MIDI | 多乐器→乐谱 | 钢琴→乐谱 |
|---|---|---|---|
| Songscription（自家评测） | 52.2 | **61.1** | 58.5 |
| Klangio | 40.4 | 46.5 | 49.3 |
| **MuScriptor 1.3B（你现在用的）** | 41.0 | **43.8** | 44.6 |
| YourMT3+ | 39.8 | 36.8 | 40.6 |
| Basic Pitch | 32.7 | 31.8 | 34.4 |

**这张表有两个前提**：① 开源模型只出 MIDI，表里它们的「乐谱」是 **MuseScore 生成**的，
不是 DuET / M2ST 这类制谱后端，所以 43.8 低估了「换制谱后端」能拿到的空间；
② 这是厂商自评，Klangio 自家评测结论**完全相反**（第 4 节）。
不过两家数字都指向同一件事：**换一个「音频→MIDI」模型救不了谱面**。

---

## 1. 专攻「MIDI → 可读谱」的开源项目（真正对症）

### 1.1 DuET ★ 本次已实测跑通
- 仓库 `wei-zeng98/DuET`，2026-10，代码 **MIT**，权重 CC BY-NC 4.0（428MB，8 层 512 维）
- 输入：performance MIDI（**直接吃你已有的 MuScriptor MIDI**）或钢琴音频（走 Transkun v2）
- 输出：`score.musicxml` + `score.mid` + `notes.json` + `review.json` + `frames.csv` + `report.json`
- 特性：**自带 readable engraving**——调号、调内/调外拼写、装饰音（grace）、连音线、跨小节 tie、按音区动态换谱号、上下两行大谱表分手、速度/力度标记、beam 分组
- 明确 **不需要 MuseScore**（你要求的）
- 论文：Gangqinpu（流行钢琴，正好对口）MUSTER 平均错误率 **6.56% → 3.64%**，ASAP 11.30% → 11.22%
- CPU 可跑；本机 4 分 13 秒歌 **59 秒**出谱（MuScriptor 转录本身要 5 分 12 秒）
- 限制：**钢琴独奏专用**，一次只处理一轨；长曲按 32 秒窗口切分（带 8 秒历史上下文）
- 权重 `Wayne42/DuET` 非 gated，已从 hf-mirror 完整下载到 `models/duet/`，SHA256 与官方 config 声明一致

### 1.2 M2ST / MIDI2ScoreTransformer
- `TimFelixBeyer/MIDI2ScoreTransformer`，ISMIR 2024，RoFormer seq2seq 直接吐 MusicXML token（连 trill、符干方向都预测）
- ATEPP（1495 首真实录音）**OMR-NED 85.2**，是开源级联里最好的；`Transkun → M2ST` 就是 P2S Local 的默认组合
- 坑：训练语料是闭源 MuseScore 乐谱集，无法重训；权重**无明确许可证**

### 1.3 PM2S
- Liu et al. 2022，CRNN 多头预测 beat / key / time signature / note value / staff（分手）
- 保留演奏感但缺少长程一致性；ATEPP OMR-NED 92.0（比 M2ST 差）

### 1.4 Piano-A2S
- Zeng et al. IJCAI 2024，音频 → `**kern` 记谱，按 5 小节分块
- 需要预先给定 downbeat 位置；有参考 downbeat 时 OMR-NED 能从 86.6 降到 77.8

### 1.5 Rubato（端到端，尚未发布权重）
- UW / AI2，2026-05，NeurIPS 2026，180M，Fast Conformer + Transformer decoder
- 直接输出带时间戳的 InterMo 序列，从构造上对齐音频；ATEPP OMR-NED **75.9**（比所有级联都好）
- 作者承诺发表后放权重，**目前拿不到**，许可也不明

---

## 2. 端到端「好多小模型」流水线（最像 homr，也最像你最初的想法）

### 2.1 P2S Local ★ 最值得搭的下一站
- `tunglambk/piano-to-sheet-local`，2026-10，状态：**early development，CLI + 本地 Web UI 已端到端可用**
- 级联：`ffmpeg 归一化 → Transkun v2（音→MIDI+踏板）→ Beat This!（拍/小节线）→ M2ST（MIDI→MusicXML）→ 后处理（调号/连音线/分手/力度）→ Verovio 渲染`
- 输出：双谱表 `score.musicxml / .mxl / .pdf / .mei / 分页 SVG / performance.mid / quantized.mid / timemap.json / manifest.json`
- 本地 Web UI：拖放上传、逐阶段 SSE 进度、谱面与音频同步播放、piano-roll 改音符后「Rebuild sheet」、导出 PDF/MusicXML
- `preset fast` 纯 CPU 规则量化即可跑；`accurate` 需要 GPU + M2ST Docker sidecar
- **我们的 `models/beat-this/final0.ckpt` 权重可直接复用**
- 坑：要求 Python 3.11（本机 3.12）、`ffmpeg/ffprobe` 在 PATH、钢琴专用、PolyForm Noncommercial 1.0.0（源码可用，非 OSI 开源）
- 实测基准：P2S-Open 合成集 OMR-NED **66.41**（基线 Transkun→MuseScore 导入 77.15），37/38 项胜出，p=5.1e-10

### 2.2 Clef
- `AyanBhardwaj1/Clef`，local-first 开源，Transkun / Basic Pitch + Beat This! + 逐拍量化 → 浏览器内可编辑的 MusicXML
- 亮点：**无 API key、无 GPU**；轻量，适合先看效果

### 2.3 piano-2-sheet
- `thanhpt1110/piano-2-sheet`，Transkun + music21 + MuseScore
- 特色：**Krumhansl-Kessler + Viterbi 分段转调检测**、逐段调号、和弦符号、分手、A4 页码
- 正好补你现有谱子「0 调号」的短板

### 2.4 transcribe-midi ★ 解决「人声/鼓混进谱」的关键
- `joaquinjacu/transcribe-midi`：**demucs 音源分离 → 逐轨 Transkun 或 MuScriptor → 调音 + 速度修正**
- 你这首《我好喜欢你》带人声 + 鼓，MuScriptor 把它们全塞进五线谱就是灾难；先分离再逐轨转录是对的路子
- 相关权重：`htdemucs_6s`（Meta，6 stems 含 piano，105MB，MIT）、`BS-RoFormer-SW`（667MB，许可不明）

### 2.5 Audio2Sheet / SheetSage2 / Omnizart
- Audio2Sheet：MuScriptor 的中文 Web 封装，带三档模型对比，PolyForm NC
- SheetSage2（M-A-P，229MB）：整首歌 → **ABC 歌谱 + 多轨 MIDI + 时序 JSON**，CPU 友好，但出 ABC 需 abcm2ps 转五线谱，且不识别伴奏乐器
- Omnizart：老牌多面手（旋律/和弦/鼓/人声），偏研究，维护较旧

---

## 3. 只换「音频 → MIDI」引擎（能提升识别，**但救不了谱面**）

| 项目 | 时间 / 许可 | 规模 | 关键指标 | 说明 |
|---|---|---|---|---|
| **Dettato** | 2026-11 / Apache-2.0 | **20M**（4 个小模型链式：转谱 15.3M → 证据修复 4.9M → 乐器分组 2.9M → 鼓 5.0M） | composite F1 **60.8** vs MuScriptor 47.4 / YourMT3+ 45.7 | 九个公开集全项第一，65 倍小于 MuScriptor。**但作者自己声明**：只出 beat-aligned performance MIDI、分乐器差、"如果想要能弹的谱，推荐 Songscription 或 Klangio" → **换它救不了你的问题** |
| **Transkun v2** | MIT / `pip install transkun` | — | MAESTRO note F1 **98.3** | 钢琴专用 SOTA，P2S / DuET 的默认前端 |
| **Aria-AMT** | EleutherAI | — | 97.6 | Whisper 式 seq2seq，对 YouTube / 手机录音更稳，权重 CC BY-NC-SA 4.0 |
| **piano_transcription_inference** | ByteDance / Kong | — | 96.8 | `pip install`，带踏板模型，老牌好用 |
| **YourMT3+** | 46M | 46M | 45.7 | 多乐器，但分数低于 MuScriptor |
| **hFT-Transformer** | Sony / ISMIR 2023 | — | SOTA(2023) | 有公开 checkpoint |
| **MT3** | Google | T5 | 95.7 | 多乐器，仅在多乐器曲目时用 |
| **Basic Pitch** | Spotify / ONNX 轻量 | ~500KB | 乐谱分 34.4 | 最轻，但效果垫底，不推荐 |

---

## 4. 商业方案：没有公认的「全球第一」（重要更正）

> **更正**：本文档早期版本写「Songscription 是效果天花板 / 最强商业方案」，这个定性**不成立**。
> 它只来自 Songscription 自己发的那一篇 benchmark，不是行业结论。
> 目前**不存在独立、可复现的第三方转谱准确度基准**；能查到的三份评测全是厂商自己跑的，结论互相打架。

| 评测来源 | 时间 | 方法 | 结论 |
|---|---|---|---|
| **Songscription / Play Anything 自家** | 2026-10 | 250 首（50 段 ASAP 古典钢琴 + 200 段 RWC / JazzSAMBA / MulTTiPop），乐谱用 28 份**私有**专业谱；指标 = MUSTER + OMR-NED 平均 | Songscription 整体 59.5 第一，Klangio 50.6 第二，四项全胜 |
| **Klangio 自家** | 2026-10-22 | 130 个 1 分钟片段 / 13 个测试集（其中 6 个 Klangio 自建），5 个系统；指标 = score F1 / bar F1 / 拍号正确率 / score error rate | **Klangio 0.67 第一，13 个集里赢 12 个**；Songscription 只有 **0.47、0 个集第一** |
| **iTechGuides（第三方，但是编辑评分）** | 2026-11 | 29 款工具的功能 / 价格 / 免费方案综合评分，**不是转录准确度** | Klangio Transcription Studio 9.4 居首、AnthemScore 9.2、MuScriptor 9.0；**Songscription 7.4 排第 16** |

**为什么结论差这么多**：数据集不重叠（完整录音 + 私有谱 vs 1 分钟切片 + 自建集）、
指标完全不同（MUSTER/OMR-NED vs score F1/bar F1）、片段长度不同、是否给乐器提示不同。
Klangio 自己也承认 "Songscription is at its best on solo piano"：古典钢琴 raw note F1 两家都
**0.82**，流行钢琴 score **0.60 vs 0.63** 接近，且 Songscription 的钢琴导出带颤音 / 装饰音
（Klangio 还没做）；但钢琴以外差距拉大——合唱 **0.07 vs 0.66**、人声 **0.38 vs 0.73**、
指弹吉他 **0.56 vs 0.94**、小节线 bar F1 **0.47 vs 0.72**、拍号 **78% vs 92%**。

### 商业玩家清单（远不止 Songscription 一家）

| 产品 | 形态 | 相对强项 |
|---|---|---|
| **Songscription**（Songscription Inc. / Play Anything，2024-12，Palo Alto，2–10 人） | 纯 Web，不开源 | 钢琴独奏、装饰音 / 颤音、五线谱 + piano-roll 编辑器、AI 助手 Annie 自然语言改谱、五档难度钢琴改编（盲测 97% / 93% / 80% 胜出） |
| **Klangio**（Karlsruhe，2018，bootstrapped，未拿 VC） | Web / iOS / Android / 桌面 + **VST3 / AU 插件 + API** | 先定小节 / 拍 / 调号再落音符；多乐器分谱、合唱 / 人声 / 吉他模式；中位 **7 秒** 处理 1 分钟片段（Songscription Web 含上传排队 31 秒）；GDPR、不拿用户音频训练 |
| **Mirelo A2M v1.1 Pro**（Mirelo AI，MuScriptor 的商业闭源版） | API | Dettato 评测里 composite F1 **56.1**（MIDI 层面，非乐谱） |
| **AnthemScore**（Lunaverus） | **唯一离线桌面**（Win / Mac / Linux），买断 | 频谱编辑器手工修音；85% 片段拍号正确、score-note F1 0.64（保留演奏 timing 最好）；无乐器模式，多声部弱 |
| **ScoreCloud**、**AudioScore Ultimate**、**Ivory**、**Fraunhofer AMT**、**Matra Studio**、**NutifAI**、**PianoConvert**、**Melody Scanner**、**Drum2Notes / Guitar2Tabs / Sing2Notes**（Klangio 全家桶） | 各种形态 | 各有细分场景，均未被上述两个基准完整覆盖 |

**所以更准确的说法是**：第一梯队大概是 **Songscription（钢琴 / 装饰音 / 编辑器 / 改编）**
与 **Klangio（结构 / 多乐器 / 生态 / 速度）** 两家互有胜负，谁「全球第一」**没有定论**；
但共同点是绝对分都不高，完整混音歌曲直接出干净可读谱仍然远未解决。
两家都是云 + 订阅、不开源、不能离线打包，跟本项目「全锁在本地」的硬要求冲突。

---

## 5. 实话：没有「一步到位」的开源方案

把一首**完整混音流行歌**（人声 + 鼓 + 贝斯 + 吉他 + 钢琴）直接变成干净可读谱，目前**没有任何开源项目能做到**；商业两家在各自评测里也就 0.47–0.67 的 score F1（见第 4 节，且互相矛盾）。可行路线必须是三段式：

```
MP3 ──① demucs 音源分离──▶ 单乐器 stem
     ──② Transkun / MuScriptor──▶ performance MIDI（未量化）
     ──③ DuET / M2ST / P2S──▶ 可读乐谱（调号、分手、连音线、双谱表）
     ──④ Verovio / AgMusic──▶ 查看与编辑
```

MuScriptor 的问题是把 ① 和 ③ 都糊掉了：它直接对整首混音做全乐器转录，再把 6 轨原样铺成五线谱。

---

## 6. 本机已落地的能力（全部在 `audio2score/` 内，零外网、零系统目录写入）

| 路径 | 作用 |
|---|---|
| `models/duet/` | DuET 权重 409MB + config，SHA256 校验通过 |
| `vendors/DuET/` | DuET 源码（zip 解包，未安装，靠 PYTHONPATH 挂载，避开中文路径 setuptools bug） |
| `scripts/extract_track.py` | 从多轨 MIDI 抽单轨，**保留原始 performance timing** |
| `transcribe_duet.sh` | 一键：MP3 → MuScriptor（--no-quantize）→ 抽轨 → DuET → 可读谱 |
| `output/duet_piano/score.musicxml` | 《我好喜欢你》钢琴轨的 DuET 制谱结果（本次实测） |

### A/B 硬指标（`output/我好喜欢你.musicxml` vs `output/duet_piano/score.musicxml`）

| 指标 | A: MuScriptor + music21 | B: + DuET 制谱 |
|---|---|---|
| 声部 | 6（含人声、鼓） | **2（钢琴大谱表上下行）** |
| 调号 | 无 | **`<fifths>2</fifths>` = D 大调** |
| 音符/和弦 | 1587 | **875** |
| 休止符 | 951 | **101** |
| 连音线 | 64 | **238** |
| 装饰音 | 0 | **13** |
| 谱表 | 单谱表混排 | **双谱表 + 按音区动态换谱号（8 处）** |
| 速度/力度 | 无 | **♩=128、ff** |
| 时值 | 含 0.33/0.167 等碎值 | 全规整（divisions=24，beam 分组） |
| 单曲耗时 | 5 分 12 秒（转录） | + **59 秒**（制谱，CPU） |

> 注意 B 版只保留**钢琴**一轨，人声/贝斯/吉他/鼓不在谱上——这是「谱面可读」的取舍，
> 想保留多乐器就得对每轨分别跑 DuET，或上 P2S Local / transcribe-midi 的分离流水线。

### 复现命令

```bash
cd /Volumes/haidragon-F/琴谱/code/audio2score
./transcribe_duet.sh "/Users/huan/Downloads/我好喜欢你.mp3" 我好喜欢你 piano
# 换轨：./transcribe_duet.sh 歌.mp3 名字 voice     # 人声旋律
#       ./transcribe_duet.sh 歌.mp3 名字 bass      # 贝斯
#       ./transcribe_duet.sh 歌.mp3 名字 5        # 按序号
```

### 下一步建议

1. **先看 B 版谱**：打开 `output/duet_piano/score.musicxml` 对比 A 版，确认可读性是否够
2. **要保留多乐器**：上 `transcribe-midi` 那套 demucs 分离 → 逐轨 DuET
3. **要「好多小模型」完整流水线 + Web UI**：上 P2S Local（可复用本机已有的 Beat This! 权重）
4. 都不满意再拿商业方案做对照：Songscription（钢琴 / 编辑器强）或 Klangio（结构 / 多乐器 / 有 API 和 VST 插件）。都是云 + 订阅、不能离线打包；见第 4 节，谁更强没有定论
