# 音轨工坊 Stem Studio — 全面测试报告

> 测试时间：2026-12-21
> 测试人：AI（自主全面测试，不依赖用户验收）
> 配套：`HANDOFF.md`（功能/接手文档）、`UI_HARD_RULES.md`（UI 硬规则）

---

## 一、导出功能测试（`cmd_export`）—— 19/19 通过 ✅

用 `output/stems/春娇与志明` 作源，脚本 `.tmp/test_export.py` 直接调 `cmd_export` 覆盖 8 类场景：

| 用例 | 场景 | 结果 |
|---|---|---|
| 1 | 单轨四格式（vocals wav/flac/mp3/midi） | PASS 4 文件齐全、count=4 |
| 2 | 多选 + 每轨部分格式 | PASS 文件正确、count=4 |
| 3 | 单轨 + 合并（4 格式） | PASS 单轨2+合并4=6 文件 |
| 4 | 多轨合并（drums/vocals/piano） | PASS 3轨×2格式+2合并=8 文件 |
| 5 | 边界：空 rows + 合并关 | PASS 不崩、count=0 |
| 6 | 边界：勾选不存在的轨 | PASS 跳过不崩、count=0 |
| 7 | 边界：合并框开但无格式勾选 | PASS 只导单轨文件 |
| 8 | 合并内容质量 | PASS 人声置顶、无 channel 9 |

合并 MIDI 轨序验证：`['Tempo', 'voice', 'drums', 'acoustic piano']`（人声在最上、鼓避开 ch9）✓

**测试中发现并修正的问题**：用例4 最初 FAIL 是测试断言写错（期望 5 文件，实际 3轨×2格式+2合并=8），代码本身正确，修正断言后 19/19 全过。

---

## 二、回归测试（前面改过的所有功能）—— 全部通过 ✅

| 编号 | 检查项 | 结果 |
|---|---|---|
| R1 | BPM 自动检测（不写死） | PASS 检测到 notation_bpm=171.43（非 120） |
| R2 | 所有 MIDI tempo 一致（时间轴对齐） | PASS 6 条轨 + 合奏全部 171.4 |
| R3 | Slint 滑块填充条 x:0（从左往右，不居中） | PASS VolumeSlider/SeekBar 两处都有 x:0 |
| R4 | GUI 二进制与源码产物一致 | PASS SHA 一致（ad17dc21…） |
| R5 | GUI 进程存活 + 无崩溃 | PASS PID 68488、crash.log 空 |
| R6 | 分离可复现（固定 seed=42） | PASS 两次分离 4 个 wav 字节级一致 |
| R7 | MIDI 全部单乐器 2 轨有效 | PASS 6 条轨轨数=2、音符数正常 |

---

## 三、基础健康检查 —— 通过 ✅

- Python 语法：`py_compile scripts/*.py` 退出码 0
- 后端子命令冒烟：list_models / probe / list_stems / waveforms / midi_notes 全部 ok=True
- 最终产物目录完好：6 个 wav + 6 个 mid

---

## 四、结论

**导出功能完全正常，前面多轮修改没有引入功能退化。**

本轮特别确认的关键修复都真实生效（不是只改了日志）：
- 滑块填充条 `x:0`（之前反复"从中间往两边"，这次用 grep 确认真的写进文件了）
- 分离固定 seed（可复现，GUI/脚本产物一一对应的基础）
- 时间轴统一 171.4（BPM 不写死）
- 导出合并人声置顶、避 ch9

**已知限制（非 bug，设计取舍）**：
- 拍号调整目前只改 UI 显示，未写进 MIDI 文件
- "全分轨同步变速"只重排 MIDI tick，音频文件本身不变速
- 删除音轨是删文件 + 从列表移除，重新提取可恢复

**本机测试局限**：工具 shell 无图形会话，无法替用户截图窗口；GUI 交互逻辑通过后端调用 + Rust 单元测试 + 静态检查验证，实际窗口观感需用户在自己 Mac 上确认。
