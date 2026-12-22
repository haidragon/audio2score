slint::include_modules!();

use std::cell::RefCell;
use std::collections::{HashSet, HashMap};
use std::fs::File;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::rc::Rc;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use rodio::{Decoder, OutputStream, OutputStreamBuilder, Sink, Source};
use rodio::source::Source as _;
use slint::Model;

const ROOT: &str = "/Volumes/haidragon-F/琴谱/code/audio2score";
const PY: &str = "/Volumes/haidragon-F/琴谱/code/audio2score/.venv/bin/python";
const BACKEND: &str = "/Volumes/haidragon-F/琴谱/code/audio2score/scripts/backend.py";
const CRASH_LOG: &str = "/Volumes/haidragon-F/琴谱/code/audio2score/.tmp/crash.log";

fn stamp() -> String {
    let s = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs();
    format!("t={}", s)
}
fn logline(s: String) { if let Ok(mut f) = std::fs::OpenOptions::new().append(true).create(true).open(CRASH_LOG) { let _ = writeln!(f, "{}", s); } }
fn guard<F: FnOnce()>(tag: &'static str, f: F) {
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(f)) {
        Ok(_) => {},
        Err(e) => logline(format!("[{}] CAUGHT {}: {}", stamp(), tag,
            e.downcast_ref::<&str>().map(|s| s.to_string()).or_else(|| e.downcast_ref::<String>().cloned()).unwrap_or_else(|| "?".into()))),
    }
}
fn slock<'a, T>(m: &'a Mutex<T>) -> MutexGuard<'a, T> { m.lock().unwrap_or_else(|e| e.into_inner()) }

// 在当前页锚点 [[beat, x, y_top, y_h], ...] 间插值，求 beat 对应的 (x, y_top, y_h)。
// 行(y)取当前锚点所在行；播放全程都返回位置（不再依赖是否有音符），无锚点才隐藏。
fn interp_playhead(anchors: &[(f32, f32, f32, f32)], beat: f32) -> Option<(f32, f32, f32)> {
    if anchors.is_empty() { return None; }
    if beat <= anchors[0].0 { return Some((anchors[0].1, anchors[0].2, anchors[0].3)); }
    let last = anchors[anchors.len() - 1];
    if beat >= last.0 { return Some((last.1, last.2, last.3)); }
    for w in anchors.windows(2) {
        if beat >= w[0].0 && beat <= w[1].0 {
            // 跨行（行的 y_top 不同）：直接跳到下一行行首，绝不在上一行回退。
            // 上一行末尾音符到右边缘、下一行左边缘到首个音符这段保持在新行行首等待。
            if (w[0].2 - w[1].2).abs() > 0.01 {
                return Some((w[1].1, w[1].2, w[1].3));
            }
            // 同行内 x 正常从左到右插值；y/行高用左侧锚点（同一行一致）
            let span = w[1].0 - w[0].0;
            let t = if span > 0.0 { (beat - w[0].0) / span } else { 0.0 };
            let x = w[0].1 + (w[1].1 - w[0].1) * t;
            return Some((x, w[0].2, w[0].3));
        }
    }
    Some((last.1, last.2, last.3))
}

// 把某页 SVG 载入 UI 的 score-img（Slint 已启用 svg feature，可直接 load_from_path）
fn show_score_page(app: &App, pages: &[String], ratios: &[f32], page: i32) {
    let idx = (page - 1) as usize;
    if pages.is_empty() || idx >= pages.len() { return; }
    match slint::Image::load_from_path(std::path::Path::new(&pages[idx])) {
        Ok(img) => {
            app.set_score_img(img);
            let ratio = ratios.get(idx).copied().unwrap_or(1.4);
            app.set_score_page_ratio(ratio);
            app.set_score_page(page);
            app.set_score_scroll_y(0.0);  // 换页回到顶部；播放时红线会立即把当前行滚入视野
            app.set_status(format!("谱面第 {}/{} 页", page, pages.len()).into());
        }
        Err(e) => logline(format!("[show_page] load {:?} failed: {}", pages[idx], e)),
    }
}

// 音轨列表可能被提取回调整表重建，按名字找行比按下标可靠
fn track_row_by_name(tr: &slint::ModelRc<WaveTrack>, name: &str) -> Option<usize> {
    for i in 0..tr.row_count() {
        if let Some(r) = tr.row_data(i) { if r.name.as_str() == name { return Some(i); } }
    }
    None
}

fn spawn_task<F, T, D>(work: F, done: D)
where F: FnOnce() -> T + Send + 'static, T: Send + 'static, D: FnOnce(T) + Send + 'static {
    std::thread::spawn(move || { let r = work(); let _ = slint::invoke_from_event_loop(move || guard("task_done", move || done(r))); });
}

fn call_backend<F>(cmd: &str, payload: serde_json::Value, on_progress: Option<F>) -> serde_json::Value
where F: Fn(i32, String) {
    use std::io::BufRead;
    let mut child = match Command::new(PY).arg(BACKEND).arg(cmd)
        .env("HF_HUB_OFFLINE", "1").env("TORCH_HOME", format!("{}/.torch", ROOT)).env("TMPDIR", format!("{}/.tmp", ROOT))
        .env("A2S_BPM_CACHE", format!("{}/.tmp/detected_bpm.txt", ROOT))
        .env("A2S_BASE_BPM_CACHE", format!("{}/.tmp/global_base_bpm.txt", ROOT))
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn() {
        Ok(c) => c, Err(e) => return serde_json::json!({"ok": false, "error": format!("无法启动后端: {}", e)}),
    };
    if let Some(mut s) = child.stdin.take() { let _ = s.write_all(payload.to_string().as_bytes()); }
    if let (Some(stderr), Some(cb)) = (child.stderr.take(), on_progress) {
        for line in std::io::BufReader::new(stderr).lines() {
            if let Ok(l) = line { if let Ok(v) = serde_json::from_str::<serde_json::Value>(&l) {
                if let Some(p) = v.get("pct").and_then(|x| x.as_i64()) {
                    let msg = v.get("log").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    cb(p as i32, msg);
                }
            }}
        }
    }
    let out = match child.wait_with_output() { Ok(o) => o, Err(e) => return serde_json::json!({"ok": false, "error": format!("等待失败: {}", e)}) };
    let text = String::from_utf8_lossy(&out.stdout);
    serde_json::from_str(text.lines().last().unwrap_or("{}")).unwrap_or_else(|_| serde_json::json!({"ok": false, "error": "解析失败"}))
}

fn fmt_time(sec: f64) -> String { if !sec.is_finite() || sec < 0.0 { "0:00".into() } else { let s = sec as u64; format!("{}:{:02}", s/60, s%60) } }

struct VolumeSource<S> { inner: S, vol: Arc<Mutex<f32>>, pan: Arc<Mutex<f32>>, idx: usize }
impl<S: Source> Iterator for VolumeSource<S> {
    type Item = f32;
    fn next(&mut self) -> Option<f32> {
        let v = *slock(&self.vol); let p = *slock(&self.pan);
        // 立体声交错 L,R,L,R...：偶数为左、奇数为右；pan=-1全左, +1全右, 0居中
        let (lg, rg) = if p < 0.0 { (1.0, 1.0 + p) } else { (1.0 - p, 1.0) };
        let g = if self.idx % 2 == 0 { lg } else { rg };
        let sample = self.inner.next();
        self.idx += 1;
        sample.map(|x| x * v * g)
    }
    fn size_hint(&self) -> (usize, Option<usize>) { self.inner.size_hint() }
}
impl<S: Source> Source for VolumeSource<S> {
    fn current_span_len(&self) -> Option<usize> { self.inner.current_span_len() }
    fn channels(&self) -> u16 { self.inner.channels() }
    fn sample_rate(&self) -> u32 { self.inner.sample_rate() }
    fn total_duration(&self) -> Option<Duration> { self.inner.total_duration() }
    fn try_seek(&mut self, p: Duration) -> Result<(), rodio::source::SeekError> { self.inner.try_seek(p) }
}

// 混音播放器：一个 stream + 每轨一个 sink（共享 mixer 才是真混音）。
// 注意：rodio 的 Sink 是串行队列，多个 source append 到同一 sink 会排队播放，
// 而不是同时发声——所以必须每轨一个 sink，都连到同一个 stream.mixer()。
struct Mixer {
    stream: OutputStream,
    sinks: Vec<Option<Sink>>,   // 每轨一个 sink（未加载/静音/solo 排除时为 None）
    paths: Vec<String>,          // 各轨音频路径（按 index）
    vols: Vec<Arc<Mutex<f32>>>, // 各轨音量（静音=0）
    pans: Vec<Arc<Mutex<f32>>>, // 各轨声像 -1(全左)..0(中)..1(全右)
    muted: Vec<bool>,
    solo: Vec<bool>,
    total_sec: f64,
    playing: bool,
    speed: f32,   // 全局播放速度倍率（1.0=解析出的真实速度）
}
type MixerRef = Rc<RefCell<Option<Mixer>>>;

// 构建/重建混音：有 solo 轨时只播 solo 轨，否则播所有未静音轨。
// 每轨独立 sink，停掉旧的再重建，保证所有激活轨同时发声、位置同步。
fn rebuild_mixer(m: &mut Mixer, start: Duration, play: bool) {
    // 停掉并清空所有旧 sink
    for s in m.sinks.iter().flatten() { s.stop(); s.clear(); }
    m.sinks.clear();
    let any_solo = m.solo.iter().any(|x| *x);
    for (i, p) in m.paths.iter().enumerate() {
        if m.muted[i] { m.sinks.push(None); continue; }
        if any_solo && !m.solo[i] { m.sinks.push(None); continue; }
        let sink = Sink::connect_new(&m.stream.mixer());
        if let Ok(f) = File::open(p) {
            if let Ok(dec) = Decoder::try_from(f) {
                sink.append(VolumeSource { inner: dec, vol: m.vols[i].clone(), pan: m.pans[i].clone(), idx: 0 });
                if !start.is_zero() { let _ = sink.try_seek(start); }
                // 全局速度对每条音轨都生效（重建后保持一致）
                sink.set_speed(m.speed);
                // 关键：Sink 创建后默认就是播放态，必须显式 pause！否则提取完自动播。
                if play { sink.play(); } else { sink.pause(); }
                m.sinks.push(Some(sink));
                continue;
            }
        }
        m.sinks.push(None);
    }
    m.playing = play;
}

fn main() {
    let _ = std::fs::create_dir_all(format!("{}/.tmp", ROOT));
    let _ = std::fs::write(CRASH_LOG, "");
    let cp = CRASH_LOG.to_string();
    std::panic::set_hook(Box::new(move |info| {
        if let Ok(mut f) = std::fs::OpenOptions::new().append(true).open(&cp) { let _ = writeln!(f, "[{}] PANIC: {}", stamp(), info); }
    }));

    let app = App::new().unwrap();
    let ui = app.as_weak();

    let audio_path: Arc<Mutex<String>> = Arc::new(Mutex::new(String::new()));
    let outdir: Arc<Mutex<String>> = Arc::new(Mutex::new(String::new()));
    let selected: Arc<Mutex<HashSet<usize>>> = Arc::new(Mutex::new(HashSet::new()));  // 导出弹框选择
    let names: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let paths: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let model: Arc<Mutex<i32>> = Arc::new(Mutex::new(0));
    let format: Arc<Mutex<String>> = Arc::new(Mutex::new("flac".into()));
    let rename_idx: Arc<Mutex<usize>> = Arc::new(Mutex::new(0));  // 当前重命名/操作的轨序号
    let mixer: MixerRef = Rc::new(RefCell::new(None));
    let pending_midi: Arc<Mutex<Vec<(String, String, i64)>>> = Arc::new(Mutex::new(Vec::new()));
    // 提取完成后要构建的混音数据（Send，done 线程设置，Timer 在 UI 线程构建 mixer）
    let pending_mix: Arc<Mutex<Option<(Vec<String>, f64)>>> = Arc::new(Mutex::new(None));
    // 独立播放头（秒）：不依赖 sink 生命周期，保证竖线常显、点击可定位
    let playhead: Arc<Mutex<f64>> = Arc::new(Mutex::new(0.0));
    // 重型任务队列（音符转录 + 出版谱制谱）：用户点击只入队，timer 严格串行派发。
    // 队项 = (轨序号, 类型)，类型 1=音符转录(view_midi) 2=出版谱制谱(full_score)。
    // MuScriptor 是 5.1G 模型，并发会抢文件锁、进度串台并卡在 95%；两类任务共用同一把闸门。
    let trans_queue: Arc<Mutex<Vec<(i32, i32)>>> = Arc::new(Mutex::new(Vec::new()));
    let trans_running: Arc<Mutex<bool>> = Arc::new(Mutex::new(false));
    let trans_active: Arc<Mutex<Option<(i32, i32)>>> = Arc::new(Mutex::new(None));
    let trans_dispatch: Arc<Mutex<i32>> = Arc::new(Mutex::new(0));
    // 手动翻页时间戳：短时间冷却自动翻页，避免播放时用户手翻被定时器抢回去
    let manual_page_at: Arc<Mutex<Option<std::time::Instant>>> = Arc::new(Mutex::new(None));
    // 看门狗：记录每轨 note_busy 开始时间(std::time::Instant)，超时强制清除，防止进程被中断后永久卡 95%
    let note_start: Rc<RefCell<Vec<Option<std::time::Instant>>>> = Rc::new(RefCell::new(Vec::new()));
    // 看门狗：每轨 score_busy 开始时间（制谱卡住兜底，避免乐谱按钮永久卡百分比）
    let score_start: Rc<RefCell<Vec<Option<std::time::Instant>>>> = Rc::new(RefCell::new(Vec::new()));

    // 导出弹框的每轨选择 model（含四格式勾选）
    let export_rows = Rc::new(slint::VecModel::<ExportRow>::default());
    app.set_export_rows(slint::ModelRc::from(export_rows.clone()));
    // 五线谱音符 model
    let score_model = Rc::new(slint::VecModel::<ScoreNote>::default());
    app.set_score_notes(slint::ModelRc::from(score_model.clone()));
    // 出版级五线谱：分页 SVG 路径 / 每页拍范围 / 高宽比 / 当前音轨上下文
    let score_pages: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let score_beats: Arc<Mutex<Vec<(f32, f32)>>> = Arc::new(Mutex::new(Vec::new()));
    let score_ratios: Arc<Mutex<Vec<f32>>> = Arc::new(Mutex::new(Vec::new()));
    // 播放红线锚点：每页 [[beat, x, y_top, y_h], ...]，由 full_score 返回，插值定位红线到当前行
    let score_playheads: Arc<Mutex<Vec<Vec<(f32, f32, f32, f32)>>>> = Arc::new(Mutex::new(Vec::new()));
    // 音频检测的真实记谱 bpm（红线按此把播放秒数换算成谱面拍，严格对齐实际速度）
    let score_real_bpm: Arc<Mutex<f64>> = Arc::new(Mutex::new(0.0));
    let score_ctx: Arc<Mutex<(usize, String, String)>> = Arc::new(Mutex::new((0, String::new(), String::new()))); // (idx, midi, audio)
    // 全局音乐参数：base_bpm 是音频解析出的真实记谱速度（默认显示值，红线换算基准）；
    // speed_factor = 当前显示 BPM / base_bpm，作用于全部音轨、音符与谱面播放。
    let base_bpm: Arc<Mutex<f64>> = Arc::new(Mutex::new(0.0));
    let speed_factor: Arc<Mutex<f32>> = Arc::new(Mutex::new(1.0));
    let bpm_manual: Arc<Mutex<bool>> = Arc::new(Mutex::new(false));  // 用户是否手动改过速度

    // ---- 定时器：刷新播放进度；处理待播 MIDI ----
    {
        let u = ui.clone(); let mx = mixer.clone(); let pend = pending_midi.clone(); let pmix = pending_mix.clone();
        let ph = playhead.clone();
        let ns = note_start.clone();
        let scs = score_start.clone();
        let spages = score_pages.clone(); let sbeat = score_beats.clone(); let sratios = score_ratios.clone();
        let sph = score_playheads.clone(); let srbp = score_real_bpm.clone();
        let sf = speed_factor.clone();
        let tq = trans_queue.clone(); let tq_run = trans_running.clone(); let tq_disp = trans_dispatch.clone();
        let trun_wd = trans_running.clone(); let tact_wd = trans_active.clone();
        let mpa = manual_page_at.clone();
        let timer = slint::Timer::default();
        timer.start(slint::TimerMode::Repeated, Duration::from_millis(150), move || {
            let u = match u.upgrade() { Some(u) => u, None => return };
            // 看门狗：note_busy 超过 10 分钟强制清除（转录进程被中断时的兜底；大模型首次加载较慢，别误杀）
            {
                let mut tr = u.get_tracks();
                let n = tr.row_count();
                let mut starts = ns.borrow_mut();
                let mut sstarts = scs.borrow_mut();
                if starts.len() < n { starts.resize(n, None); }
                if sstarts.len() < n { sstarts.resize(n, None); }
                for i in 0..n {
                    if let Some(row) = tr.row_data(i) {
                        // 排队中的行（note_pct < 0）不参与超时计时，等派发后才开始计时
                        if row.note_busy && row.note_pct >= 0 {
                            let expired = match starts[i] { Some(t) => t.elapsed().as_secs() > 600, None => { starts[i]=Some(std::time::Instant::now()); false } };
                            if expired {
                                let mut r = row.clone(); r.note_busy=false; r.note_pct=0; tr.set_row_data(i, r);
                                starts[i]=None;
                                *slock(&trun_wd)=false;   // 超时重置：释放队列，让下一个任务继续
                                *slock(&tact_wd)=None;
                                u.set_status("音符转录超时，已重置，队列继续（可重试）".into());
                            }
                        } else { starts[i]=None; }
                        // 制谱看门狗：DuET 较慢，10 分钟兜底；排队中的行（score_pct < 0）不计时
                        if let Some(row2) = tr.row_data(i) {
                            if row2.score_busy && row2.score_pct >= 0 {
                                let expired = match sstarts[i] { Some(t) => t.elapsed().as_secs() > 600, None => { sstarts[i]=Some(std::time::Instant::now()); false } };
                                if expired {
                                    let mut r = row2; r.score_busy=false; r.score_pct=0; tr.set_row_data(i, r);
                                    sstarts[i]=None;
                                    *slock(&trun_wd)=false;   // 制谱超时也要放行队列
                                    *slock(&tact_wd)=None;
                                    u.set_status("制谱超时，已重置，队列继续（可重试）".into());
                                }
                            } else { sstarts[i]=None; }
                        }
                    }
                }
            }
            // 严格串行派发转录队列：上一个 backend 进程结束后才启动下一个
            if !*slock(&tq_run) {
                let next = { let mut q=slock(&tq); if q.is_empty(){None}else{Some(q.remove(0))} };
                if let Some((idx, kind))=next {
                    *slock(&tq_disp)=kind;
                    // 只有 timer 的内部派发才真正启动后端；一次只存在一个重型 backend 进程
                    if kind==1 { u.invoke_view(idx); } else { u.invoke_view_score(idx); }
                }
            }
            // 提取完成：构建混音器（UI 线程）
            if let Some((paths, total)) = { slock(&pmix).take() } {
                if let Ok(stream) = OutputStreamBuilder::open_default_stream() {
                    let vols = (0..paths.len()).map(|_| Arc::new(Mutex::new(1.0f32))).collect();
                    let pans = (0..paths.len()).map(|_| Arc::new(Mutex::new(0.0f32))).collect();
                    let mut m = Mixer { stream, sinks: Vec::new(), paths: paths.clone(), vols, pans, muted: vec![false; paths.len()], solo: vec![false; paths.len()], total_sec: total, playing: false, speed: 1.0 };
                    m.speed = *slock(&sf);
                    rebuild_mixer(&mut m, Duration::ZERO, false);
                    *slock(&ph) = 0.0;  // 新提取：播放头归零，绝不自播
                    *mx.borrow_mut() = Some(m);
                }
            }
            // 待播 MIDI：单独 sink 播放，不进混音
            if let Some((wav, nm, notes)) = { let mut q = slock(&pend); if q.is_empty() { None } else { Some(q.remove(0)) } } {
                guard("midi_play", || {
                    let dec = File::open(&wav).ok().and_then(|f| Decoder::try_from(f).ok());
                    if let (Some(dec), Some(m)) = (dec, mx.borrow().as_ref()) {
                        let sink = Sink::connect_new(m.stream.mixer());
                        sink.append(dec); sink.set_speed(*slock(&sf)); sink.play();
                        std::mem::forget(sink); // 让 MIDI 试听持续播放
                    }
                });
                u.set_status(format!("MIDI 试听：{} ({} 音符)", nm, notes).into());
            }
            if let Some(ref mut m) = *mx.borrow_mut() {
                let total = m.total_sec;              // 源音频时长（不随全局速度变化）
                let factor = *slock(&sf) as f64;
                let out_total = if factor > 0.0 { total / factor } else { total };
                // rodio 的 get_pos 是【输出时间】，真实音源位置 = 输出时间 × 倍率。
                // 旧版直接拿 get_pos 当音源秒数，导致改全局速度后红线/进度完全不变。
                if m.playing {
                    if let Some(first) = m.sinks.iter().flatten().next() {
                        if first.empty() {
                            m.playing = false;
                            *slock(&ph) = out_total;   // 播完停在输出时间末尾
                        } else {
                            *slock(&ph) = first.get_pos().as_secs_f64();
                        }
                    }
                }
                let out_pos = *slock(&ph);
                let pos = (out_pos * factor).min(total);  // 源音频秒数：UI/卷帘/谱面统一用这个
                u.set_play_pos(if total > 0.0 { (pos / total).clamp(0.0, 1.0) as f32 } else { 0.0 });
                u.set_play_sec(pos as f32);
                u.set_is_playing(m.playing);
                u.set_play_time(format!("{} / {}", fmt_time(pos), fmt_time(total)).into());
                // 卷帘跟随播放：播放头接近窗口右边缘(80%)时自动把窗口往前推
                if u.get_roll_follow_on() {
                    let vs = u.get_roll_span() as f64;
                    let cur = u.get_roll_start() as f64;
                    if pos > cur + vs * 0.8 || pos < cur {
                        let new_start = (pos - vs * 0.2).max(0.0);
                        u.set_roll_start(new_start as f32);
                    }
                }
                // 五线谱：严格按音频检测的真实记谱速度换算拍数。
                // 谱面 tempo（如 154.86）通常只有音乐真实速度的一半（记谱按八分网格双倍密度），
                // 用它会让红线只走一半；真实 bpm（如 315.79，来自 detect_bpm 缓存）才与实际播放严格对齐。
                let real_bpm = { let b = *slock(&srbp); if b > 0.0 { b } else {
                    u.get_bpm().replace(" BPM","").trim().parse::<f64>().unwrap_or(120.0) } };
                let beat = pos * real_bpm / 60.0;
                u.set_score_play_beat(beat as f32);
                // 出版级谱：播放红线定位（按当前页锚点插值，与跟随开关无关；播放全程都显示）
                if u.get_score_full_mode() {
                    let cur = u.get_score_page() as usize;
                    let phs = slock(&sph).clone();
                    let pos3 = if cur > 0 && cur <= phs.len() {
                        interp_playhead(&phs[cur - 1], beat as f32)
                    } else { None };
                    match pos3 {
                        Some((x, y, h)) => {
                            u.set_score_playhead_x(x);
                            u.set_score_playhead_y(y);
                            u.set_score_playhead_h(h);
                            // 自动滚动：让红线所在行始终在可视区内（行中心接近可视区中线）。
                            // content-y 为负表示内容上移；scroll = -(行中心px - view_h/2)，clamp 到 [view_h-content_h, 0]。
                            let ch = u.get_score_content_h() as f64;
                            let vh = u.get_score_view_h() as f64;
                            if ch > vh && vh > 0.0 {
                                let row_center = (y as f64 + h as f64 * 0.5) * ch;
                                let view_top = -(u.get_score_scroll_y() as f64);
                                // 行超出可视区（上边被挡或下边被挡）才滚动
                                let row_top = y as f64 * ch;
                                let row_bot = (y as f64 + h as f64) * ch;
                                if row_top < view_top + vh * 0.12 || row_bot > view_top + vh * 0.88 {
                                    let mut scroll = -(row_center - vh * 0.5);
                                    let min_s = vh - ch;  // 最负（滚到底）
                                    if scroll > 0.0 { scroll = 0.0; }
                                    if scroll < min_s { scroll = min_s; }
                                    u.set_score_scroll_y(scroll as f32);
                                }
                            }
                        }
                        None => u.set_score_playhead_x(-1.0),
                    }
                } else {
                    u.set_score_playhead_x(-1.0);
                }
                if u.get_score_follow_on() {
                    let ss = u.get_score_span() as f64;
                    let scur = u.get_score_view_start() as f64;
                    if beat > scur + ss * 0.8 || beat < scur {
                        u.set_score_view_start((beat - ss * 0.2).max(0.0) as f32);
                    }
                }
                // 出版级谱：播放时自动切到当前拍所在页。
                // 与「跟随播放」开关无关（该开关只管简化谱卷帘），否则制谱后默认关闭就永远不翻页。
                let manual_recent = slock(&mpa).map(|t| t.elapsed().as_secs() < 3).unwrap_or(false);
                if u.get_score_full_mode() && u.get_is_playing() && !manual_recent {
                    let beats = slock(&sbeat);
                    let cur = u.get_score_page() as usize;
                    let mut target = 0usize;
                    for (i, (a, z)) in beats.iter().enumerate() {
                        if beat >= *a as f64 - 0.01 && beat <= *z as f64 + 0.01 { target = i + 1; break; }
                    }
                    // 落在相邻页之间的空隙：只有明显离开当前页（>0.5 拍）才归到最近页，避免边界抖动
                    if target == 0 && !beats.is_empty() && cur > 0 && cur <= beats.len() {
                        let (a, z) = (beats[cur - 1].0 as f64, beats[cur - 1].1 as f64);
                        if beat > z + 0.5 || beat < a - 0.5 {
                            let mut best = (0usize, f64::MAX);
                            for (i, (pa, pz)) in beats.iter().enumerate() {
                                let d = if beat < *pa as f64 { *pa as f64 - beat }
                                    else if beat > *pz as f64 { beat - *pz as f64 } else { 0.0 };
                                if d < best.1 { best = (i + 1, d); }
                            }
                            target = best.0;
                        }
                    }
                    if target > 0 && target != cur {
                        drop(beats);
                        let pages = slock(&spages).clone();
                        let ratios = slock(&sratios).clone();
                        if target <= pages.len() { show_score_page(&u, &pages, &ratios, target as i32); }
                    }
                }
            }
        });
        std::mem::forget(timer);
    }

    // ---- 打开 MP3 ----
    {
        let u = ui.clone(); let ap = audio_path.clone();
        app.on_choose_file(move || {
            let u = u.clone(); let ap = ap.clone();
            guard("choose", move || {
                let ub = u.clone(); let ab = ap.clone();
                spawn_task(
                    move || Command::new("sh").arg("-c").arg("osascript -e 'tell application \"System Events\" to activate' -e 'set f to choose file' -e 'return POSIX path of f' 2>/dev/null").output().ok(),
                    move |r| if let Some(o) = r { if o.status.success() {
                        let p = String::from_utf8_lossy(&o.stdout).trim().to_string();
                        if !p.is_empty() { *slock(&ab) = p.clone();
                            let fname = std::path::Path::new(&p).file_name().map(|s|s.to_string_lossy().to_string()).unwrap_or(p.clone());
                            if let Some(u)=ub.upgrade(){u.set_audio_path(p.into());u.set_audio_name(fname.into());u.set_status("已选择音频，可开始提取".into());} }
                    }},
                );
            });
        });
    }
    { let m = model.clone(); app.on_set_model(move |i| guard("sm", || { *slock(&m) = i; })); }
    { let f = format.clone(); app.on_set_format(move |i| guard("sf", || { *slock(&f) = match i {1=>"wav",2=>"mp3",_=>"flac"}.into(); })); }
    { let u = ui.clone(); app.on_set_view(move |m| guard("sv", || if let Some(u)=u.upgrade(){u.set_view_mode(m);})); }

    // ---- 提取 ----
    {
        let u = ui.clone(); let ap = audio_path.clone(); let od = outdir.clone();
        let model = model.clone(); let format = format.clone();
        let names = names.clone(); let paths = paths.clone();
        let mx = mixer.clone(); let pmix_outer = pending_mix.clone();
        let bb_outer = base_bpm.clone(); let bm_outer = bpm_manual.clone(); let srb_outer = score_real_bpm.clone();
        app.on_extract(move || {
            let u = u.clone(); let ap = ap.clone(); let od = od.clone(); let model = model.clone(); let format = format.clone();
            let names = names.clone(); let paths = paths.clone(); let mx = mx.clone(); let pmix_outer = pmix_outer.clone();
            let bb = bb_outer.clone(); let bm = bm_outer.clone(); let srb = srb_outer.clone();
            guard("extract", move || {
                let audio = slock(&ap).clone();
                if audio.is_empty() { if let Some(u)=u.upgrade(){u.set_status("请先选择 MP3".into());} return; }
                *slock(&bm) = false;  // 新一轮提取：速度恢复为解析出的真实值
                let fmt = slock(&format).clone();
                let mdl = "6s";  // 固定全 6 轨，无需选择
                let midi_on = u.upgrade().map(|x| x.get_midi_on()).unwrap_or(false);
                let stem = PathBuf::from(&audio).file_stem().unwrap_or_default().to_string_lossy().to_string();
                let out = format!("output/stems/{}", stem);
                if let Some(u)=u.upgrade(){u.set_busy(true);u.set_progress(0.0);u.set_status("准备中…".into());}
                // 清空旧混音
                if let Some(m) = mx.borrow_mut().as_mut() { for s in m.sinks.iter().flatten(){s.stop();} m.playing=false; }
                *mx.borrow_mut() = None;
                let payload = serde_json::json!({"audio":audio,"outdir":out,"model":mdl,"format":fmt,"midi":midi_on,"shifts":1});
                        let ub = u.clone(); let odb = od.clone(); let nb = names.clone(); let pb = paths.clone();
                        let up = u.clone(); let pmix = pmix_outer.clone();
                        let au = audio.clone(); let bb2 = bb.clone(); let bm2 = bm.clone(); let srb2 = srb.clone();
                        spawn_task(
                    move || {
                        let cb = up.clone();
                        let prog = move |pct:i32,msg:String| { let u=cb.clone();
                            let _ = slint::invoke_from_event_loop(move || if let Some(u)=u.upgrade(){
                                u.set_progress(pct as f32 / 100.0);  // 浮点！从左往右
                                u.set_status(format!("{}  {}%", msg, pct).into());
                            });
                        };
                        let r = call_backend("separate", payload, Some(prog));
                        if !r.get("ok").and_then(|v|v.as_bool()).unwrap_or(false) { return (r, serde_json::json!({}), serde_json::json!({})); }
                        let od = r["outdir"].as_str().unwrap_or("").to_string();
                        let list = call_backend("list_stems", serde_json::json!({"dir":od}), None::<fn(i32,String)>);
                        let nms: Vec<String> = list.get("stems").and_then(|v|v.as_array()).unwrap_or(&vec![])
                            .iter().map(|s|s["name"].as_str().unwrap_or("").to_string()).collect();
                        let wavs = call_backend("waveforms", serde_json::json!({"dir":od,"names":nms,"points":160}), None::<fn(i32,String)>);
                        (r, list, wavs)
                    },
                    move |(r,list,wavs)| {
                        if !r.get("ok").and_then(|v|v.as_bool()).unwrap_or(false) {
                            let e = r.get("error").and_then(|v|v.as_str()).unwrap_or("?");
                            if let Some(u)=ub.upgrade(){u.set_status(format!("提取失败: {}",e).into());u.set_busy(false);u.set_progress(0.0);}
                            return;
                        }
                        let od = r["outdir"].as_str().unwrap_or("").to_string();
                        *slock(&odb) = od.clone();
                        // 提取时锁定全局速度基准：后续任何检测/制谱都不能覆盖它。
                        if let Some(b)=r.get("bpm").and_then(|v| v.as_f64()) {
                            if b > 0.0 {
                                let _ = std::fs::write(format!("{}/.tmp/global_base_bpm.txt", ROOT), format!("{:.4}\n", b));
                                let _ = std::fs::write(format!("{}/.tmp/global_bpm.txt", ROOT), format!("{:.4}\n", b));
                                *slock(&bb2) = b;
                            }
                        }
                        // 全局拍号 / 速度：默认显示【解析出的真实值】（音频检测 + MIDI 拍号）。
                        { let u3=ub.clone(); let od3=od.clone(); let bb3=bb2.clone(); let bm3=bm2.clone(); let srb3=srb2.clone();
                          spawn_task(
                            move || call_backend("music_meta", serde_json::json!({"dir":od3,"audio":au}), None::<fn(i32,String)>),
                            move |meta| if let Some(u)=u3.upgrade() {
                                if let Some(rb)=meta.get("real_bpm").and_then(|v|v.as_f64()) {
                                    if rb>0.0 {
                                        *slock(&bb3)=rb; *slock(&bm3)=false; *slock(&srb3)=rb;
                                        u.set_bpm(format!("{:.1}",rb).into());
                                        u.set_bpm_value(rb as f32);
                                    }
                                }
                                if let Some(s)=meta.get("time_signature").and_then(|v|v.as_str()) {
                                    if !s.is_empty() { u.set_time_signature(s.into()); }
                                }
                            },
                          );
                        }
                        let gmax = wavs.get("duration").and_then(|v|v.as_f64()).unwrap_or(0.0);
                        let mut wmap: HashMap<String,Vec<f32>>=HashMap::new();
                        if let Some(arr)=wavs.get("tracks").and_then(|v|v.as_array()){for w in arr{
                            let nm=w["name"].as_str().unwrap_or("").to_string();
                            let pk:Vec<f32>=w["peaks"].as_array().map(|a|a.iter().map(|x|x.as_f64().unwrap_or(0.0) as f32).collect()).unwrap_or_default();
                            wmap.insert(nm,pk);
                        }}
                        let mut rows=Vec::new();let mut nms=Vec::new();let mut pths=Vec::new();
                        // 重建音轨列表时继承仍在进行的转录/制谱状态（按名字匹配），
                        // 否则新一轮提取完成会把 95% 之类的进度直接清掉（"回到解放前"）。
                        let mut inherited: HashMap<String,(bool,i32,bool,i32)> = HashMap::new();
                        if let Some(u)=ub.upgrade() {
                            let old=u.get_tracks();
                            for i in 0..old.row_count() {
                                if let Some(r)=old.row_data(i) {
                                    if r.note_busy || r.score_busy {
                                        inherited.insert(r.name.to_string(), (r.note_busy, r.note_pct, r.score_busy, r.score_pct));
                                    }
                                }
                            }
                        }
                        if let Some(arr)=list.get("stems").and_then(|v|v.as_array()){for s in arr{
                            let name=s["name"].as_str().unwrap_or("").to_string();
                            let hm=s.get("mid").and_then(|v|v.as_str()).map(|x|!x.is_empty()).unwrap_or(false);
                            let peaks=wmap.get(&name).cloned().unwrap_or_default();
                            // 优先 wav：rodio 的 flac/mp3 解码器不支持 seek，只有 wav 可跳转/重播
                            let mut pf=String::new();for ext in ["wav","flac","mp3"]{let p=format!("{}/{}.{}",od,name,ext);if PathBuf::from(&p).exists(){pf=p;break;}}
                            let (nbusy,npct,sbusy,spct)=inherited.get(&name).copied().unwrap_or((false,0,false,0));
                            rows.push(WaveTrack{name:name.clone().into(),cn:s["cn"].as_str().unwrap_or(&name).into(),
                                notes:s["notes"].as_i64().unwrap_or(0) as i32,duration:s["duration"].as_f64().unwrap_or(0.0) as f32,
                                has_midi:hm,peaks:slint::ModelRc::new(slint::VecModel::from(peaks)),volume:1.0,pan:0.0,muted:false,solo:false,
                                note_busy:nbusy,note_pct:npct,score_busy:sbusy,score_pct:spct});
                            nms.push(name);pths.push(pf);
                        }}
                        let cnt=nms.len();
                        *slock(&nb)=nms.clone();*slock(&pb)=pths.clone();
                        // 通知 Timer 构建混音器（done 线程只碰 Send 数据）
                        *slock(&pmix)=Some((pths.clone(), gmax));
                        if let Some(u)=ub.upgrade(){
                            u.set_tracks(slint::ModelRc::new(slint::VecModel::from(rows)));
                            u.set_progress(1.0);u.set_duration(fmt_time(gmax).into());u.set_total_sec(gmax as f32);
                            u.set_play_time(format!("0:00 / {}",fmt_time(gmax)).into());
                            u.set_status(format!("提取完成，共 {} 条音轨",cnt).into());u.set_busy(false);
                            // 提取完成不自动播放：显式归零播放状态
                            u.set_is_playing(false);u.set_play_pos(0.0);u.set_play_sec(0.0);
                        }
                    },
                );
            });
        });
    }

    // ---- 播放 / 停止 / seek ----
    // 播放头独立于 sink：竖线常显、点击任意位置都能定位并重播。
    { let mx=mixer.clone(); let ph=playhead.clone(); let sf_p= speed_factor.clone(); app.on_playpause(move || guard("playpause", || {
        let ph=ph.clone(); let sf_p=sf_p.clone();
        if let Some(ref mut m)=*mx.borrow_mut(){
            let f = *slock(&sf_p) as f64;
            let out_total = if f > 0.0 { m.total_sec / f } else { m.total_sec };
            let at_end = { let h=*slock(&ph); h >= out_total - 0.3 || m.total_sec <= 0.0 };
            let ended = m.sinks.iter().flatten().next().map(|s|s.empty()).unwrap_or(true);
            if at_end || ended {
                // 播完（或已在末尾）→ 从头重播
                *slock(&ph)=0.0;
                rebuild_mixer(m, Duration::ZERO, true);
            } else {
                let p=!m.playing; for s in m.sinks.iter().flatten(){if p{s.play();}else{s.pause();}} m.playing=p;
            }
        }
    })); }
    { let mx=mixer.clone(); let ph=playhead.clone(); app.on_stop(move || guard("stop", || {
        let ph=ph.clone(); *slock(&ph)=0.0;
        if let Some(ref mut m)=*mx.borrow_mut(){ rebuild_mixer(m, Duration::ZERO, false); m.playing=false; }
    })); }
    { let u=ui.clone(); let mx=mixer.clone(); let ph=playhead.clone(); let sf_s=speed_factor.clone(); app.on_seek(move |frac| guard("seek", || {
        let ph=ph.clone(); let sf_s=sf_s.clone();
        if let Some(ref mut m)=*mx.borrow_mut(){if m.total_sec>0.0{
            let sec=(frac as f64*m.total_sec).clamp(0.0,m.total_sec);  // 源音频秒数
            let f=*slock(&sf_s) as f64;
            let out_sec = if f > 0.0 { sec / f } else { sec };          // rodio seek 收输出时间
            *slock(&ph)=out_sec;                   // 播放头立刻更新 → 竖线立刻到位
            rebuild_mixer(m, Duration::from_secs_f64(out_sec), m.playing);
        }}
        let _=&u;
    })); }

    // ---- 静音 / 音量 ----
    { let u=ui.clone(); let names=names.clone(); let mx_o=mixer.clone();
      app.on_toggle_mute(move |idx| {
        let u=u.clone();let names=names.clone();let mx=mx_o.clone();
        guard("mute", move || {
            let i=idx as usize;
            let new_muted = if let Some(ref mut m)=*mx.borrow_mut(){
                if i>=m.muted.len(){return;}
                m.muted[i]=!m.muted[i];
                *slock(&m.vols[i])=if m.muted[i]{0.0}else{1.0};
                let was=m.playing;
                let pos=m.sinks.iter().flatten().next().map(|s|s.get_pos()).unwrap_or(Duration::ZERO);
                rebuild_mixer(m,pos,was);
                m.muted[i]
            } else {return};
            if let Some(u)=u.upgrade(){let mut tr=u.get_tracks();if let Some(mut r)=tr.row_data(i){r.muted=new_muted;tr.set_row_data(i,r);}}
        });
      });
    }
    // ---- 独奏（S）：只播 solo 的轨 ----
    { let u=ui.clone(); let mx_o=mixer.clone();
      app.on_toggle_solo(move |idx| {
        let u=u.clone();let mx=mx_o.clone();
        guard("solo", move || {
            let i=idx as usize;
            let new_solo = if let Some(ref mut m)=*mx.borrow_mut(){
                if i>=m.solo.len(){return;}
                m.solo[i]=!m.solo[i];
                let was=m.playing;
                let pos=m.sinks.iter().flatten().next().map(|s|s.get_pos()).unwrap_or(Duration::ZERO);
                rebuild_mixer(m,pos,was);
                m.solo[i]
            } else {return};
            if let Some(u)=u.upgrade(){let mut tr=u.get_tracks();if let Some(mut r)=tr.row_data(i){r.solo=new_solo;tr.set_row_data(i,r);}}
        });
      });
    }
    { let u=ui.clone(); let mx_o=mixer.clone(); app.on_set_volume(move |idx,v| {
        let u=u.clone();let mx=mx_o.clone();
        guard("vol", move || {
            if let Some(ref m)=*mx.borrow(){let i=idx as usize;if i<m.vols.len()&&!m.muted[i]{*slock(&m.vols[i])=v;}}
            if let Some(u)=u.upgrade(){let mut tr=u.get_tracks();if let Some(mut r)=tr.row_data(idx as usize){r.volume=v;tr.set_row_data(idx as usize,r);}}
        });
      });
    }
    // ---- 声像 pan (-1..1) ----
    { let u=ui.clone(); let mx_o=mixer.clone(); app.on_set_pan(move |idx,p| {
        let u=u.clone();let mx=mx_o.clone();
        guard("pan", move || {
            if let Some(ref m)=*mx.borrow(){let i=idx as usize;if i<m.pans.len(){*slock(&m.pans[i])=p;}}
            if let Some(u)=u.upgrade(){let mut tr=u.get_tracks();if let Some(mut r)=tr.row_data(idx as usize){r.pan=p;tr.set_row_data(idx as usize,r);}}
        });
      });
    }

    // ---- 查看 MIDI 卷帘（mid 不存在时后端现场转录该轨）----
    { let od=outdir.clone();let names=names.clone();let u=ui.clone();let paths=paths.clone();
      let tq2=trans_queue.clone(); let trun=trans_running.clone(); let tact=trans_active.clone(); let tdisp=trans_dispatch.clone();
      app.on_view(move |idx| {
        let od=od.clone();let names=names.clone();let u=u.clone();let paths=paths.clone();
        let tq2=tq2.clone(); let trun=trun.clone(); let tact=tact.clone(); let tdisp=tdisp.clone();
        guard("view", move || {
            // 只有 timer 的内部派发才真正启动后端；用户点击一律入队，串行等前面的做完
            let dispatch = { let mut d=slock(&tdisp); let v=*d; *d=0; v };
            if dispatch != 1 {
                let mut q=slock(&tq2);
                if *slock(&tact)==Some((idx,1)) || q.contains(&(idx,1)) {
                    if let Some(x)=u.upgrade(){x.set_status("该音轨已在转录队列中".into());}
                    return;
                }
                q.push((idx,1));
                let ahead = q.len() - 1 + if *slock(&trun) {1} else {0};
                drop(q);
                if let Some(x)=u.upgrade(){
                    let mut tr=x.get_tracks();
                    if let Some(mut row)=tr.row_data(idx as usize){row.note_busy=true;row.note_pct=-1;tr.set_row_data(idx as usize,row);}
                    x.set_status(format!("已加入转录队列（前面还有 {} 个，串行执行）",ahead).into());
                }
                return;
            }
            *slock(&trun)=true; *slock(&tact)=Some((idx,1));
            let dir=slock(&od).clone();let name=slock(&names).get(idx as usize).cloned().unwrap_or_default();
            let mid=format!("{}/{}.mid",dir,name);
            // audio 路径：优先 paths[idx]，若文件不存在则在 dir 下按 wav/flac/mp3 现场找（兜底）
            let mut audio=slock(&paths).get(idx as usize).cloned().unwrap_or_default();
            if !PathBuf::from(&audio).exists() {
                audio = String::new();
                for ext in ["wav","flac","mp3"] { let p=format!("{}/{}.{}",dir,name,ext); if PathBuf::from(&p).exists(){audio=p;break;} }
            }
            // 标记该轨为转录中（按 idx，独立显示）
            if let Some(u)=u.upgrade(){
                u.set_status("音符：读取/转录中…".into());
                let mut tr=u.get_tracks();
                if let Some(mut row)=tr.row_data(idx as usize){row.note_busy=true;row.note_pct=0;tr.set_row_data(idx as usize,row);}
            }
            let ub=u.clone();let nm=name.clone();let upb=u.clone();let nm_cb=name.clone();
            let trun_done=trun.clone(); let tact_done=tact.clone();
            let idx_i = idx as usize;
            spawn_task(
                move || {
                    let cb=move |pct:i32,msg:String|{ let pu=upb.clone(); let ncb=nm_cb.clone();
                        let _=slint::invoke_from_event_loop(move || if let Some(u)=pu.upgrade(){
                            let mut tr=u.get_tracks();
                            if let Some(i)=track_row_by_name(&tr,&ncb){
                                if let Some(mut row)=tr.row_data(i){row.note_pct=pct;tr.set_row_data(i,row);}
                            }
                            u.set_status(format!("音符：{} {}%",msg,pct).into());
                        });
                    };
                    call_backend("view_midi",serde_json::json!({"midi":mid,"audio":audio}),Some(cb))
                },
                move |r| {
                    *slock(&trun_done)=false;   // 当前进程结束 → timer 会派发队列里的下一个
                    *slock(&tact_done)=None;
                    let mut boxes=Vec::new();
                    if let Some(arr)=r.get("notes").and_then(|v|v.as_array()){
                        // 按实际出现的音高种类分行：每个不同 pitch 占一行，铺满卷帘高度。
                        let mut pitches: Vec<f64> = arr.iter().map(|n| n["pitch"].as_f64().unwrap_or(60.0)).collect();
                        pitches.sort_by(|a,b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
                        pitches.dedup();
                        let nrows = pitches.len().max(1);
                        let row_h = 1.0 / nrows as f64;  // 每行高度（归一化）
                        let tmax=arr.iter().map(|n|n["end"].as_f64().unwrap_or(0.0)).fold(0.0f64,|a,b|a.max(b)).max(1.0);
                        for n in arr{
                            let st=n["start"].as_f64().unwrap_or(0.0);let en=n["end"].as_f64().unwrap_or(0.0);
                            let pitch=n["pitch"].as_f64().unwrap_or(60.0);
                            // 行号：高音在上（行号小），低音在下
                            let ri = pitches.iter().position(|p| (*p - pitch).abs() < 0.5).unwrap_or(0);
                            let y = ri as f64 * row_h + row_h * 0.12;  // 行内留 12% 上边距
                            boxes.push(NoteBox{x:(st/tmax).clamp(0.0,1.0) as f32,y:y.clamp(0.0,1.0) as f32,
                                w:((en-st).max(0.3)/tmax).clamp(0.0,1.0) as f32,h:(row_h*0.76).clamp(0.0,1.0) as f32,
                                vel:(n["vel"].as_f64().unwrap_or(100.0)/127.0) as f32,pitch:pitch as f32,start:st as f32,end:en as f32});
                        }
                    }
                    if let Some(u)=ub.upgrade(){
                        let ok = r.get("ok").and_then(|v|v.as_bool()).unwrap_or(false);
                        let cnt = boxes.len();
                        if ok && cnt > 0 {
                            u.set_status(format!("音符已就绪：{} 个（点播放，卷帘会跟随）", cnt).into());
                        } else {
                            let err = r.get("error").and_then(|v|v.as_str()).unwrap_or("转录失败");
                            u.set_status(format!("音符读取失败: {}", err).into());
                        }
                        let mut tr=u.get_tracks();
                        let ti=track_row_by_name(&tr,&nm).unwrap_or(idx_i);
                        if let Some(mut row)=tr.row_data(ti){row.note_busy=false;row.note_pct=0;if ok&&cnt>0{row.has_midi=true;}tr.set_row_data(ti,row);}
                        u.set_midi_title(format!("MIDI: {} ({} 音符)",nm,cnt).into());
                        u.set_notes(slint::ModelRc::new(slint::VecModel::from(boxes)));u.invoke_set_view(1);}
                },
            );
        });
      });
    }

    // ---- 卷帘窗口 ----
    { let u=ui.clone(); app.on_roll_seek(move |f| guard("rs", || if let Some(u)=u.upgrade(){
        u.set_play_sec((u.get_roll_start() as f64 + f as f64*u.get_roll_span() as f64).max(0.0) as f32);})); }
    { let u=ui.clone(); app.on_roll_zoom(move |d| guard("rz", || if let Some(u)=u.upgrade(){
        let ls=[5.0f32,10.0,20.0,40.0,80.0];let cur=u.get_roll_span();
        let mut i=ls.iter().position(|x|*x>=cur-0.5).unwrap_or(2);i=(i as i32+d).clamp(0,4) as usize;u.set_roll_span(ls[i]);})); }
    { let u=ui.clone(); app.on_roll_follow(move |on| guard("rf", || if let Some(u)=u.upgrade(){
        u.set_roll_follow_on(on);
        if on { u.set_roll_start((u.get_play_sec()-u.get_roll_span()*0.25).max(0.0)); }
    })); }

    // ---- 五线谱：点「乐谱」按 idx 生成出版级谱面（mid 缺则现场转录，全局锁串行）----
    // 造谱函数：idx -> 后端 full_score -> SVG 分页 + 简化音符，两者都填充
    fn request_score(
        u: &slint::Weak<App>, idx: usize, od: &Arc<Mutex<String>>, names: &Arc<Mutex<Vec<String>>>,
        paths: &Arc<Mutex<Vec<String>>>, spages: &Arc<Mutex<Vec<String>>>,
        sbeat: &Arc<Mutex<Vec<(f32, f32)>>>, sratios: &Arc<Mutex<Vec<f32>>>,
        sctx: &Arc<Mutex<(usize, String, String)>>,
        sph: &Arc<Mutex<Vec<Vec<(f32, f32, f32, f32)>>>>,
        srbp: &Arc<Mutex<f64>>,
        bb: &Arc<Mutex<f64>>, bm: &Arc<Mutex<bool>>,
        trun: &Arc<Mutex<bool>>, tact: &Arc<Mutex<Option<(i32, i32)>>>,
    ) {
        let dir = slock(od).clone();
        let name = slock(names).get(idx).cloned().unwrap_or_default();
        let mid = format!("{}/{}.mid", dir, name);
        let mut audio = slock(paths).get(idx).cloned().unwrap_or_default();
        if !PathBuf::from(&audio).exists() {
            audio = String::new();
            for ext in ["wav", "flac", "mp3"] { let p = format!("{}/{}.{}", dir, name, ext); if PathBuf::from(&p).exists() { audio = p; break; } }
        }
        if let Some(app) = u.upgrade() {
            app.set_status("谱面：读取/转录中…".into());
            app.set_score_title(format!("五线谱: {}", name).into());
            app.set_note_busy(true); app.set_note_progress(0.0);
            // 标记该轨「乐谱」按钮为制谱中（独立显示百分比，不影响「音符」按钮）
            let mut tr = app.get_tracks();
            if let Some(mut row) = tr.row_data(idx) { row.score_busy = true; row.score_pct = 0; tr.set_row_data(idx, row); }
        }
        *slock(sctx) = (idx, mid.clone(), audio.clone());
        let ui_done = u.clone(); let ui_prog = u.clone();
        let pg = spages.clone(); let bt = sbeat.clone(); let rt = sratios.clone(); let phs = sph.clone();
        let rbp = srbp.clone(); let bb2 = bb.clone(); let bm2 = bm.clone();
        let trun_done = trun.clone(); let tact_done = tact.clone();
        let mid2 = mid.clone();
        let duet = u.upgrade().map(|x| x.get_score_duet()).unwrap_or(false);
        spawn_task(
            move || {
                let up = ui_prog.clone();
                let cb = move |pct: i32, msg: String| {
                    let u = up.clone();
                    let _ = slint::invoke_from_event_loop(move || if let Some(u) = u.upgrade() {
                        u.set_note_progress(pct as f32 / 100.0);
                        // 更新该轨「乐谱」按钮的百分比
                        let mut tr = u.get_tracks();
                        if let Some(mut row) = tr.row_data(idx) { row.score_pct = pct; tr.set_row_data(idx, row); }
                        u.set_status(format!("谱面：{} {}%", msg, pct).into());
                    });
                };
                let mode = if duet { "duet" } else { "fast" };
                call_backend("full_score", serde_json::json!({"midi": mid, "audio": audio, "name": name, "mode": mode}), Some(cb))
            },
            move |r| {
                *slock(&trun_done)=false;   // 当前制谱进程结束 → timer 派发队列里下一个
                *slock(&tact_done)=None;
                if let Some(app) = ui_done.upgrade() {
                let ok = r.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
                if ok {
                    // 填充分页 SVG
                    let mut pages = Vec::new(); let mut beats = Vec::new(); let mut ratios = Vec::new();
                    if let Some(arr) = r.get("pages").and_then(|v| v.as_array()) {
                        for p in arr { if let Some(s) = p.as_str() { pages.push(s.to_string()); } }
                    }
                    if let Some(arr) = r.get("page_beats").and_then(|v| v.as_array()) {
                        for b in arr {
                            let a = b.get(0).and_then(|v| v.as_f64()).unwrap_or(0.0) as f32;
                            let z = b.get(1).and_then(|v| v.as_f64()).unwrap_or(0.0) as f32;
                            beats.push((a, z));
                        }
                    }
                    if let Some(arr) = r.get("ratios").and_then(|v| v.as_array()) {
                        for x in arr { ratios.push(x.as_f64().unwrap_or(1.4) as f32); }
                    }
                    // 播放红线锚点：每页 [[beat, x, y_top, y_h], ...]
                    let mut playheads = Vec::new();
                    if let Some(arr) = r.get("playheads").and_then(|v| v.as_array()) {
                        for page_arr in arr {
                            let mut pa = Vec::new();
                            if let Some(pts) = page_arr.as_array() {
                                for pt in pts {
                                    let b = pt.get(0).and_then(|v| v.as_f64()).unwrap_or(0.0) as f32;
                                    let x = pt.get(1).and_then(|v| v.as_f64()).unwrap_or(0.0) as f32;
                                    let yt = pt.get(2).and_then(|v| v.as_f64()).unwrap_or(0.0) as f32;
                                    let yh = pt.get(3).and_then(|v| v.as_f64()).unwrap_or(0.18) as f32;
                                    pa.push((b, x, yt, yh));
                                }
                            }
                            playheads.push(pa);
                        }
                    }
                    let n = pages.len() as i32;
                    *slock(&pg) = pages.clone(); *slock(&bt) = beats; *slock(&rt) = ratios;
                    *slock(&phs) = playheads;
                    app.set_score_playhead_x(-1.0);
                    app.set_score_pages(n);
                    app.set_score_full_mode(true);
                    app.set_score_zoom_pct(100.0);
                    app.set_score_follow_on(false);
                    // 音频检测的真实记谱 bpm：红线换算基准 + 全局速度默认显示值。
                    // 谱面 tempo（如 154.86）只是记谱网格，不能当真实速度显示。
                    if let Some(rb) = r.get("real_bpm").and_then(|v| v.as_f64()) {
                        if rb > 0.0 {
                            *slock(&bb2) = rb;
                            if !*slock(&bm2) {
                                *slock(&rbp) = rb;
                                app.set_bpm(format!("{:.1}", rb).into());
                                app.set_bpm_value(rb as f32);
                            } else {
                                // 用户手动设过全局 BPM：谱面时间刻度保持用户值，不被重新制谱覆盖
                                *slock(&rbp) = app.get_bpm().replace(" BPM", "").trim().parse::<f64>().unwrap_or(rb);
                            }
                        }
                    }
                    let mode_used = r.get("mode").and_then(|v| v.as_str()).unwrap_or("fast");
                    app.set_score_mode_label(if mode_used.starts_with("duet") { "完整·DuET(非商用)" } else { "快速·music21" }.into());
                    if n > 0 { show_score_page(&app, &pages, &slock(&rt).clone(), 1); }
                    // 简化视图的音符数据也取一份（供「简化谱」切换）；mid 已生成，score_notes 很快
                    let u2 = ui_done.clone();
                    spawn_task(
                        move || call_backend("score_notes", serde_json::json!({"midi": mid2}), None::<fn(i32, String)>),
                        move |r2| if let Some(app) = u2.upgrade() {
                            let mut list = Vec::new();
                            if let Some(arr) = r2.get("notes").and_then(|v| v.as_array()) {
                                for x in arr {
                                    list.push(ScoreNote{
                                        step: x["step"].as_str().unwrap_or("C").into(),
                                        oct: x["oct"].as_i64().unwrap_or(4) as i32,
                                        alter: x["alter"].as_i64().unwrap_or(0) as i32,
                                        diatonic: x["diatonic"].as_i64().unwrap_or(0) as i32,
                                        beat: x["beat"].as_f64().unwrap_or(0.0) as f32,
                                        start: x["start"].as_f64().unwrap_or(0.0) as f32,
                                        dur: x["dur"].as_f64().unwrap_or(0.0) as f32,
                                        beats: x["beats"].as_f64().unwrap_or(0.0) as f32,
                                    });
                                }
                            }
                            app.set_score_notes(slint::ModelRc::new(slint::VecModel::from(list)));
                        },
                    );
                }
                app.set_note_busy(false);
                let mut tr = app.get_tracks();
                if let Some(mut row) = tr.row_data(idx) {
                    if ok { row.has_midi = true; }
                    row.score_busy = false; row.score_pct = 0;   // 制谱结束，按钮恢复「乐谱」
                    tr.set_row_data(idx, row);
                }
                if !ok {
                    let e = r.get("error").and_then(|v| v.as_str()).unwrap_or("生成失败");
                    app.set_status(format!("谱面失败: {}", e).into());
                }
                app.invoke_set_view(2);
                }
            },
        );
    }

    { let od=outdir.clone(); let names=names.clone(); let u=ui.clone(); let paths=paths.clone();
      let sp = score_pages.clone(); let sb = score_beats.clone(); let sr = score_ratios.clone(); let sc = score_ctx.clone();
      let sph = score_playheads.clone(); let srbp = score_real_bpm.clone();
      let bbv = base_bpm.clone(); let bmv = bpm_manual.clone();
      let tqv=trans_queue.clone(); let trunv=trans_running.clone();
      let tactv=trans_active.clone(); let tdspv=trans_dispatch.clone();
      app.on_view_score(move |idx| {
        let u=u.clone(); let od=od.clone(); let names=names.clone(); let paths=paths.clone();
        let sp=sp.clone(); let sb=sb.clone(); let sr=sr.clone(); let sc=sc.clone(); let sph=sph.clone(); let srbp=srbp.clone();
        let bbv=bbv.clone(); let bmv=bmv.clone();
        let tqv=tqv.clone(); let trunv=trunv.clone(); let tactv=tactv.clone(); let tdspv=tdspv.clone();
        guard("view_score", move || {
            // 只有 timer 的内部派发才真正启动制谱；用户点击一律入队，与音符转录共用同一条串行队列
            let dispatch = { let mut d=slock(&tdspv); let v=*d; *d=0; v };
            if dispatch != 2 {
                let mut q=slock(&tqv);
                if *slock(&tactv)==Some((idx,2)) || q.contains(&(idx,2)) {
                    if let Some(x)=u.upgrade(){x.set_status("该音轨已在制谱队列中".into());}
                    return;
                }
                q.push((idx,2));
                let ahead = q.len()-1 + if *slock(&trunv) {1} else {0};
                drop(q);
                if let Some(x)=u.upgrade(){
                    let mut tr=x.get_tracks();
                    if let Some(mut row)=tr.row_data(idx as usize){row.score_busy=true;row.score_pct=-1;tr.set_row_data(idx as usize,row);}
                    x.set_status(format!("已加入制谱队列（前面还有 {} 个，串行执行）",ahead).into());
                    x.set_view_mode(2);
                }
                return;
            }
            *slock(&trunv)=true; *slock(&tactv)=Some((idx,2));
            if let Some(app) = u.upgrade() {
                request_score(&u, idx as usize, &od, &names, &paths, &sp, &sb, &sr, &sc, &sph, &srbp, &bbv, &bmv, &trunv, &tactv);
                app.set_view_mode(2);
            }
        });
      });
    }
    // Slint 报告 ScrollView 可视高度/内容高度 → 存回 UI 属性供 timer 自动滚动计算
    { let u=ui.clone(); app.on_score_viewport(move |vh, ch| {
        if let Some(app)=u.upgrade() {
            app.set_score_view_h(vh);
            app.set_score_content_h(ch);
        }
    }); }
    { let u=ui.clone(); app.on_score_zoom(move |d| guard("sz", || if let Some(u)=u.upgrade(){
        if u.get_score_full_mode() {
            // 出版级 SVG：缩放百分比 50/75/100/150/200
            let ls=[50.0f32,75.0,100.0,150.0,200.0];let cur=u.get_score_zoom_pct();
            let mut i=ls.iter().position(|x|*x>=cur-1.0).unwrap_or(2);i=(i as i32+d).clamp(0,4) as usize;u.set_score_zoom_pct(ls[i]);
        } else {
            let ls=[8.0f32,16.0,32.0,64.0,128.0];let cur=u.get_score_span();
            let mut i=ls.iter().position(|x|*x>=cur-0.5).unwrap_or(2);i=(i as i32+d).clamp(0,4) as usize;u.set_score_span(ls[i]);
        }
    })); }
    { let u=ui.clone(); app.on_score_follow(move |on| guard("sf", || if let Some(u)=u.upgrade(){
        u.set_score_follow_on(on);
        if on { u.set_score_view_start((u.get_score_play_beat()-u.get_score_span()*0.25).max(0.0)); }
    })); }
    { let u=ui.clone(); let srb_seek=score_real_bpm.clone(); app.on_score_seek(move |f| guard("ss", || if let Some(u)=u.upgrade(){
        let new_beat=u.get_score_view_start() as f64 + f as f64 * u.get_score_span() as f64;
        // 谱面拍 → 音频秒：与红线换算保持同一个全局 BPM
        let bpm={ let b=*slock(&srb_seek); if b>0.0 {b} else { u.get_bpm().replace(" BPM","").trim().parse::<f64>().unwrap_or(120.0) } };
        u.set_play_sec((new_beat*60.0/bpm).max(0.0) as f32);
    })); }
    // 出版级谱：翻页
    { let u=ui.clone(); let sp=score_pages.clone(); let sr=score_ratios.clone();
      let mpa2 = manual_page_at.clone();
      app.on_score_page_turn(move |d| guard("spt", || if let Some(app)=u.upgrade(){
        let pages=slock(&sp).clone(); let ratios=slock(&sr).clone();
        let cur=app.get_score_page(); let next=cur+d;
        if next>=1 && next<=pages.len() as i32 {
            *slock(&mpa2)=Some(std::time::Instant::now());
            show_score_page(&app,&pages,&ratios,next);
        }
      })); }
    // 出版谱 / 简化谱 切换（不重新制谱，只切视图）
    { let u=ui.clone(); app.on_score_toggle_mode(move || guard("stm", || if let Some(app)=u.upgrade(){
        app.set_score_full_mode(!app.get_score_full_mode());
    })); }
    // 制谱模式切换：快速(music21) / 完整(DuET)，重新生成当前轨谱面
    { let u=ui.clone(); let od=outdir.clone(); let names=names.clone(); let paths=paths.clone();
      let sp=score_pages.clone(); let sb=score_beats.clone(); let sr=score_ratios.clone(); let sc=score_ctx.clone();
      let sph2=score_playheads.clone(); let srbp2=score_real_bpm.clone();
      let bb2v=base_bpm.clone(); let bm2v=bpm_manual.clone();
      app.on_score_toggle_duet(move || guard("std", || if let Some(app)=u.upgrade(){
        let next=!app.get_score_duet();
        app.set_score_duet(next);
        let idx=slock(&sc).0;
        if next { app.set_status("切换完整制谱：DuET 较慢，模型为 CC BY-NC 非商用许可".into()); }
        // 走统一串行队列，避免与正在进行的转录/制谱并发
        app.invoke_view_score(idx as i32);
      })); }

    // ---- 导出弹框：每轨四格式 + 合并轨四格式 ----
    { let u=ui.clone(); let er=export_rows.clone();
      app.on_open_export(move || guard("open_export", || {
        let tracks = u.upgrade().map(|x| x.get_tracks()).unwrap_or_default();
        er.clear();
        for i in 0..tracks.row_count() {
            if let Some(t) = tracks.row_data(i) {
                er.push(ExportRow {
                    name: t.name, cn: t.cn, sel: true,
                    wav: true, flac: true, mp3: true, midi: t.has_midi, xml: t.has_midi,
                });
            }
        }
        // 合并默认关，格式默认 wav+MIDI
        if let Some(u)=u.upgrade(){
            u.set_export_merge_on(false);
            u.set_export_merge_wav(false); u.set_export_merge_flac(false);
            u.set_export_merge_mp3(false); u.set_export_merge_midi(true); u.set_export_merge_xml(true);
            u.set_show_export(true);
        }
      }));
    }
    { let er=export_rows.clone();
      app.on_export_toggle_sel(move |idx| guard("esel", || {
        let i=idx as usize;
        if let Some(mut r)=er.row_data(i){r.sel=!r.sel;er.set_row_data(i,r);}
      }));
    }
    { let er=export_rows.clone();
      app.on_export_toggle_fmt(move |idx, f| guard("efmt", || {
        let i=idx as usize;
        if let Some(mut r)=er.row_data(i){
            match f { 0=>r.wav=!r.wav, 1=>r.flac=!r.flac, 2=>r.mp3=!r.mp3, 3=>r.midi=!r.midi, 4=>r.xml=!r.xml, _=>{} }
            er.set_row_data(i,r);
        }
      }));
    }
    { let er=export_rows.clone();
      app.on_export_all(move |on| guard("eall", || {
        for i in 0..er.row_count(){if let Some(mut r)=er.row_data(i){r.sel=on;er.set_row_data(i,r);}}
      }));
    }
    { let u=ui.clone(); app.on_export_set_merge_on(move |on| guard("emon", || {
        if let Some(u)=u.upgrade(){u.set_export_merge_on(on);}
    })); }
    { let u=ui.clone(); app.on_export_set_merge_fmt(move |f| guard("emfmt", || {
        if let Some(u)=u.upgrade(){
            match f { 0=>u.set_export_merge_wav(!u.get_export_merge_wav()),
                      1=>u.set_export_merge_flac(!u.get_export_merge_flac()),
                      2=>u.set_export_merge_mp3(!u.get_export_merge_mp3()),
                      3=>u.set_export_merge_midi(!u.get_export_merge_midi()),
                      4=>u.set_export_merge_xml(!u.get_export_merge_xml()), _=>{} }
        }
    })); }
    { let u=ui.clone(); app.on_export_cancel(move || guard("ecancel", || {
        if let Some(u)=u.upgrade(){u.set_show_export(false);}
    })); }
    { let u=ui.clone(); let od=outdir.clone(); let er=export_rows.clone();
      app.on_export_confirm(move || guard("econfirm", || {
        // 从弹框 model 组装 rows（只导出 sel 的轨）
        let mut rows=Vec::new(); let mut any=false;
        for i in 0..er.row_count() {
            if let Some(r)=er.row_data(i) {
                if !r.sel { continue; }
                any = true;
                rows.push(serde_json::json!({"name":r.name.to_string(),"wav":r.wav,"flac":r.flac,"mp3":r.mp3,"midi":r.midi,"xml":r.xml}));
            }
        }
        if !any { if let Some(u)=u.upgrade(){u.set_status("请先勾选要导出的音轨".into());} return; }
        let dir=slock(&od).clone();
        let mut merge=serde_json::json!({"on":false});
        if let Some(u)=u.upgrade() {
            let on=u.get_export_merge_on();
            merge=serde_json::json!({"on":on,"wav":u.get_export_merge_wav(),"flac":u.get_export_merge_flac(),
                "mp3":u.get_export_merge_mp3(),"midi":u.get_export_merge_midi(),"xml":u.get_export_merge_xml()});
            u.set_show_export(false);
            u.set_status("导出中…".into());
        }
        let payload=serde_json::json!({"dir":dir,"rows":rows,"merge":merge});
        let up=u.clone(); let up2=u.clone();
        spawn_task(
            move || {
                let cb=up.clone();
                let prog=move |pct:i32,msg:String|{let u=cb.clone();
                    let _=slint::invoke_from_event_loop(move || if let Some(u)=u.upgrade(){
                        u.set_status(format!("{}  {}%",msg,pct).into());
                    });
                };
                call_backend("export", payload, Some(prog))
            },
            move |r| if let Some(u)=up2.upgrade(){
                if r.get("ok").and_then(|v|v.as_bool()).unwrap_or(false){
                    let outdir=r["outdir"].as_str().unwrap_or("");
                    let cnt=r["count"].as_i64().unwrap_or(0);
                    u.set_status(format!("导出完成 {} 个文件 → {}",cnt,outdir).into());
                }else{
                    let e=r.get("error").and_then(|v|v.as_str()).unwrap_or("?");
                    u.set_status(format!("导出失败: {}",e).into());
                }
            },
        );
      }));
    }

    // ---- 音轨更多菜单：App 层浮层，读取 menu-idx 执行重命名/复制/删除 ----
    { let u=ui.clone(); let ri=rename_idx.clone();
      app.on_open_track_menu(move |idx, mx, my| guard("menu_open", || {
        *slock(&ri)=idx as usize;
        if let Some(u)=u.upgrade(){
            let tr=u.get_tracks();
            let nm=tr.row_data(idx as usize).map(|r|r.cn.to_string()).unwrap_or_default();
            let hm=tr.row_data(idx as usize).map(|r|r.has_midi).unwrap_or(false);
            u.set_track_menu_name(nm.into()); u.set_track_menu_has_midi(hm);
            u.set_menu_x(mx); u.set_menu_y(my);   // 菜单跟着按钮弹
            u.set_track_menu_idx(idx); u.set_show_track_menu(true);
        }
      })); }
    { let u=ui.clone(); app.on_close_track_menu(move || guard("menu_close", || if let Some(u)=u.upgrade(){u.set_show_track_menu(false);})); }
    { let u=ui.clone(); let ri=rename_idx.clone();
      app.on_menu_rename(move || guard("menu_rn", || {
        let idx=*slock(&ri);
        if let Some(u)=u.upgrade(){
            u.set_show_track_menu(false);
            let cur=u.get_tracks().row_data(idx).map(|r|r.cn.to_string()).unwrap_or_default();
            u.set_rename_text(cur.into()); u.set_show_rename(true);
        }
      })); }
    { let ri=rename_idx.clone(); let uv=ui.clone();
      app.on_menu_view(move || guard("menu_view", || {
        let idx=*slock(&ri) as i32; uv.upgrade().map(|u|u.invoke_view(idx));
      })); }
    // 保留旧的 on_rename_track（兼容），重命名弹窗确认/取消仍在用
    { let u=ui.clone(); let ri=rename_idx.clone();
      app.on_rename_track(move |idx| guard("rn_open", || {
        *slock(&ri)=idx as usize;
        if let Some(u)=u.upgrade(){
            let cur=u.get_tracks().row_data(idx as usize).map(|r|r.cn.to_string()).unwrap_or_default();
            u.set_rename_text(cur.into()); u.set_show_rename(true);
        }
      })); }
    { let u=ui.clone(); let ri=rename_idx.clone();
      app.on_rename_cancel(move || guard("rn_cancel", || if let Some(u)=u.upgrade(){u.set_show_rename(false);})); }
    { let u=ui.clone(); let ri=rename_idx.clone();
      app.on_rename_confirm(move || guard("rn_ok", || {
        let idx=*slock(&ri);
        if let Some(u)=u.upgrade(){
            let txt=u.get_rename_text().to_string();
            let mut tr=u.get_tracks();
            if let Some(mut r)=tr.row_data(idx){ r.cn=txt.clone().into(); tr.set_row_data(idx,r); }
            u.set_show_rename(false); u.set_status(format!("已重命名为 {}",txt).into());
        }
      })); }
    // 复制音轨：复制该轨全部格式文件为 <name>_copy，并往列表加一行
    { let u=ui.clone(); let nm=names.clone(); let od=outdir.clone();
      app.on_duplicate_track(move |idx| {
        let u=u.clone(); let nm=nm.clone(); let od=od.clone();
        guard("dup", || {
            let dir=slock(&od).clone();
            let name=slock(&nm).get(idx as usize).cloned().unwrap_or_default();
            if name.is_empty(){return;}
            let mut made=0;
            for ext in ["wav","flac","mp3","mid"]{
                let src=format!("{}/{}.{}",dir,name,ext);
                let dst=format!("{}/{}_copy.{}",dir,name,ext);
                if std::path::Path::new(&src).exists() && std::fs::copy(&src,&dst).is_ok(){made+=1;}
            }
            if let Some(u)=u.upgrade(){
                let mut tr=u.get_tracks();
                if let Some(mut r)=tr.row_data(idx as usize){
                    r.cn=(r.cn.to_string()+" 副本").into();
                    tr.push_row(r);
                }
                u.set_status(format!("已复制 {}（{} 个文件）",name,made).into());
            }
        });
      }); }
    // 删除音轨：删文件 + 从列表移除
    { let u=ui.clone(); let nm=names.clone(); let mx=mixer.clone(); let od=outdir.clone(); let pb=paths.clone();
      app.on_delete_track(move |idx| {
        let u=u.clone(); let nm=nm.clone(); let mx=mx.clone(); let od=od.clone(); let pb=pb.clone();
        guard("del", || {
            let dir=slock(&od).clone();
            let name=slock(&nm).get(idx as usize).cloned().unwrap_or_default();
            if name.is_empty(){return;}
            let mut removed=0;
            for ext in ["wav","flac","mp3","mid"]{
                let f=format!("{}/{}.{}",dir,name,ext);
                if std::path::Path::new(&f).exists() && std::fs::remove_file(&f).is_ok(){removed+=1;}
            }
            if let Some(u)=u.upgrade(){
                let mut tr=u.get_tracks();
                if (idx as usize)<tr.row_count(){ tr.remove_row(idx as usize); }
                u.set_status(format!("已删除 {}（{} 个文件，重启提取可恢复）",name,removed).into());
            }
            // 重建混音（剩余轨）：从 names/paths 移除对应项
            { let mut n=slock(&nm); if (idx as usize)<n.len(){n.remove(idx as usize);} }
            { let mut p=slock(&pb); if (idx as usize)<p.len(){p.remove(idx as usize);} }
            if let Some(m)=mx.borrow_mut().as_mut(){
                if (idx as usize)<m.paths.len(){m.paths.remove(idx as usize);}
                if (idx as usize)<m.muted.len(){m.muted.remove(idx as usize);}
                if (idx as usize)<m.solo.len(){m.solo.remove(idx as usize);}
                if (idx as usize)<m.vols.len(){m.vols.remove(idx as usize);}
                if (idx as usize)<m.pans.len(){m.pans.remove(idx as usize);}
                rebuild_mixer(m, Duration::ZERO, false);
            }
        });
      }); }

    // 菜单里的「复制音轨」：读 menu-idx，复用复制逻辑
    { let u=ui.clone(); let ri=rename_idx.clone(); let nm2=names.clone(); let od2=outdir.clone();
      app.on_menu_duplicate(move || guard("menu_dup", || {
        let idx=*slock(&ri);
        if let Some(u)=u.upgrade(){ u.set_show_track_menu(false); }
        let dir=slock(&od2).clone();
        let name=slock(&nm2).get(idx).cloned().unwrap_or_default();
        if name.is_empty(){return;}
        let mut made=0;
        for ext in ["wav","flac","mp3","mid"]{
            let src=format!("{}/{}.{}",dir,name,ext);
            let dst=format!("{}/{}_copy.{}",dir,name,ext);
            if std::path::Path::new(&src).exists() && std::fs::copy(&src,&dst).is_ok(){made+=1;}
        }
        if let Some(u)=u.upgrade(){
            let mut tr=u.get_tracks();
            if let Some(mut r)=tr.row_data(idx){ r.cn=(r.cn.to_string()+" 副本").into(); tr.push_row(r); }
            u.set_status(format!("已复制 {}（{} 个文件）",name,made).into());
        }
      })); }
    // 菜单里的「删除音轨」：读 menu-idx，复用删除逻辑
    { let u=ui.clone(); let ri=rename_idx.clone(); let nm2=names.clone(); let od2=outdir.clone(); let mx2=mixer.clone(); let pb2=paths.clone();
      app.on_menu_delete(move || guard("menu_del", || {
        let idx=*slock(&ri);
        if let Some(u)=u.upgrade(){ u.set_show_track_menu(false); }
        let dir=slock(&od2).clone();
        let name=slock(&nm2).get(idx).cloned().unwrap_or_default();
        if name.is_empty(){return;}
        let mut removed=0;
        for ext in ["wav","flac","mp3","mid"]{
            let f=format!("{}/{}.{}",dir,name,ext);
            if std::path::Path::new(&f).exists() && std::fs::remove_file(&f).is_ok(){removed+=1;}
        }
        if let Some(u)=u.upgrade(){
            let mut tr=u.get_tracks();
            if idx<tr.row_count(){ tr.remove_row(idx); }
            u.set_status(format!("已删除 {}（{} 个文件，重启提取可恢复）",name,removed).into());
        }
        { let mut n=slock(&nm2); if idx<n.len(){n.remove(idx);} }
        { let mut p=slock(&pb2); if idx<p.len(){p.remove(idx);} }
        if let Some(m)=mx2.borrow_mut().as_mut(){
            if idx<m.paths.len(){m.paths.remove(idx);}
            if idx<m.muted.len(){m.muted.remove(idx);}
            if idx<m.solo.len(){m.solo.remove(idx);}
            if idx<m.vols.len(){m.vols.remove(idx);}
            if idx<m.pans.len(){m.pans.remove(idx);}
            rebuild_mixer(m, Duration::ZERO, false);
        }
      })); }

    // ---- 全局拍号 / 速度：默认来自解析出的真实值，修改后作用于全部音轨/音符/谱面 ----
    { let u=ui.clone(); app.on_open_timesig(move || guard("ots", || if let Some(u)=u.upgrade(){u.set_show_timesig(true);})); }
    { let u=ui.clone(); app.on_close_timesig(move || guard("cts", || if let Some(u)=u.upgrade(){u.set_show_timesig(false);})); }
    { let u=ui.clone(); let od=outdir.clone();
      let sp=score_pages.clone(); let sb=score_beats.clone(); let sr=score_ratios.clone();
      let sc=score_ctx.clone(); let sph=score_playheads.clone(); let srb=score_real_bpm.clone();
      let nm2=names.clone(); let pb2=paths.clone();
      let bb4=base_bpm.clone(); let bm4=bpm_manual.clone();
      app.on_set_timesig(move |s| {
        let u=u.clone(); let od=od.clone();
        let sp=sp.clone(); let sb=sb.clone(); let sr=sr.clone(); let sc=sc.clone();
        let sph=sph.clone(); let srb=srb.clone(); let nm2=nm2.clone(); let pb2=pb2.clone();
        let bb4=bb4.clone(); let bm4=bm4.clone();
        guard("sts", move || {
            let dir = slock(&od).clone();
            let sig = s.to_string();
            let _ = std::fs::write(format!("{}/.tmp/global_timesig.txt", ROOT), sig.clone());
            if let Some(x)=u.upgrade(){ x.set_time_signature(s); x.set_show_timesig(false); }
            if dir.is_empty() {
                if let Some(x)=u.upgrade(){ x.set_status(format!("拍号已设为 {}（提取后写入全部 MIDI）", sig).into()); }
                return;
            }
            let sig_done = sig.clone();
            let payload = serde_json::json!({"dir":dir,"timesig":sig});
            let u_done=u.clone();
            spawn_task(
                move || call_backend("set_tempo", payload, None::<fn(i32,String)>),
                move |r| if let Some(x)=u_done.upgrade(){
                    if r.get("ok").and_then(|v|v.as_bool()).unwrap_or(false) {
                        x.set_status(format!("拍号 {} 已应用到全部 {} 个 MIDI/音符/谱面", sig_done,
                            r.get("changed").and_then(|v|v.as_array()).map(|a|a.len()).unwrap_or(0)).into());
                        // 已打开的谱面立即按新拍号重排
                        if !slock(&sp).is_empty() {
                            let idx = slock(&sc).0;
                            x.invoke_view_score(idx as i32);   // 统一队列，串行重排谱面
                        }
                    } else {
                        x.set_status(format!("拍号修改失败: {}", r.get("error").and_then(|v|v.as_str()).unwrap_or("?")).into());
                    }
                },
            );
        });
      });
    }
    // ---- BPM 弹框：改 BPM = 改全局播放速度倍率（当前 BPM / 解析真实 BPM）----
    { let u=ui.clone(); let bb_open=base_bpm.clone(); app.on_open_tempo(move || guard("otp", || if let Some(u)=u.upgrade(){
        let cur = u.get_bpm_value();
        let base = *slock(&bb_open);
        let v = if cur > 0.0 { cur } else if base > 0.0 { base as f32 } else { 120.0 };
        u.set_bpm_value(v);
        u.set_show_tempo(true);
    })); }
    { let u=ui.clone(); app.on_close_tempo(move || guard("ctp", || if let Some(u)=u.upgrade(){u.set_show_tempo(false);})); }
    { let u=ui.clone(); app.on_bpm_delta(move |d| guard("bd", || if let Some(u)=u.upgrade(){
        let v = (u.get_bpm_value() + d as f32).max(20.0).min(400.0);
        u.set_bpm_value(v);
    })); }
    { let u=ui.clone(); let od=outdir.clone();
      let srb=score_real_bpm.clone(); let bb=base_bpm.clone(); let bm=bpm_manual.clone();
      let sp=score_pages.clone(); let sb=score_beats.clone(); let sr=score_ratios.clone();
      let sc=score_ctx.clone(); let sph=score_playheads.clone(); let srb2=score_real_bpm.clone();
      let nm=names.clone(); let pb=paths.clone();
      app.on_bpm_apply(move |_apply_all| {
        let u=u.clone(); let od=od.clone();
        let srb=srb.clone(); let bb=bb.clone(); let bm=bm.clone();
        let sp=sp.clone(); let sb=sb.clone(); let sr=sr.clone(); let sc=sc.clone();
        let sph=sph.clone(); let srb2=srb2.clone(); let nm=nm.clone(); let pb=pb.clone();
        guard("bpm_apply", || {
            let bpm = u.upgrade().map(|x| x.get_bpm_value()).unwrap_or(120.0) as f64;
            let base = *slock(&bb);
            // BPM 是全局「拍速」：驱动谱面红线/音符/卷帘的时间刻度。
            // 音频分轨始终按真实录制速度播放，绝不做 rodio 变速（会变调、声音发哑）。
            *slock(&srb) = bpm;
            *slock(&bm) = base > 0.0 && (bpm - base).abs() > 0.05;
            let _ = std::fs::write(format!("{}/.tmp/global_bpm.txt", ROOT), format!("{:.4}\n", bpm));
            let dir = slock(&od).clone();
            if let Some(x)=u.upgrade(){
                x.set_show_tempo(false);
                x.set_bpm(format!("{:.1}", bpm).into());
            }
            if dir.is_empty() {
                if let Some(x)=u.upgrade(){ x.set_status(format!("全局速度已设为 {:.1} BPM（提取后写入 MIDI）", bpm).into()); }
                return;
            }
            // MIDI 音符 tick 不动、tempo 改到新值 → 所有分轨的 MIDI/谱面速度同步变化
            let payload = serde_json::json!({"dir":dir,"bpm":bpm});
            spawn_task(
                move || call_backend("set_tempo", payload, None::<fn(i32,String)>),
                move |r| if let Some(x)=u.upgrade(){
                    if r.get("ok").and_then(|v|v.as_bool()).unwrap_or(false) {
                        x.set_status(format!("全局速度 {:.1} BPM 已应用到全部音符与谱面（音频不变调）", bpm).into());
                        // 已打开的谱面按新 BPM 重排，谱面速度标记与顶栏保持一致
                        if !slock(&sp).is_empty() {
                            let idx = slock(&sc).0;
                            x.invoke_view_score(idx as i32);   // 统一队列，串行重排谱面
                        }
                    } else {
                        x.set_status(format!("速度修改失败: {}", r.get("error").and_then(|v|v.as_str()).unwrap_or("?")).into());
                    }
                },
            );
        });
      });
    }

    // 空启动（未打开音频、无音轨）时不回填任何历史参数：拍号/速度/时间全部保持空态。
    // 只有真正完成提取后，才由提取回调写入解析出的真实 BPM / 拍号 / 时长。

    app.run().unwrap();
}
