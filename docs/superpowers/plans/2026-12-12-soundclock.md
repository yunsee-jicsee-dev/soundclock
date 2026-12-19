# SOUND CLOCK Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pi 4 + ST7735S LCD에서 닉시관 시계·Hz 감지·스펙트럼·매직아이를 방향키로 부드럽게 넘기고, 휘파람 음을 가상 F13~F19로 바꾸며, 한국어 알림 카드(시안 A)를 띄우는 `soundclock` 프로그램을 만든다.

**Architecture:** 파이썬 프로세스 하나에 스레드 다섯 개(소리 입력·분석·LCD·키보드·GTK 메인)를 둔다. 순수 로직(DSP 이식, YIN, 음 명령, 키 라우팅, 화면 상태)과 하드웨어 경계(parec, SPI/GPIO, evdev/uinput, GTK)를 분리해서, 순수 로직은 클라우드에서 전부 테스트하고 하드웨어 경계는 가짜 객체로 테스트한다. LCD 그리기 핵심은 C(`liblcdcore.so`, ctypes)로 만들고, 같은 규칙의 numpy 대체 구현과 픽셀 단위로 같은지 검증한다.

**Tech Stack:** Python 3.13, numpy, Pillow, pytest, C11(gcc) + ctypes, Mono `mcs`(골든 생성용), pycairo + PyGObject(Pango/GTK3, gtk-layer-shell), python-evdev, spidev/gpiozero(lgpio), PipeWire `parec`/`pactl`.

**Spec:** `docs/superpowers/specs/2026-12-12-soundclock-design.md`

## Global Constraints

- 대상: Raspberry Pi 4, Raspberry Pi OS trixie 64-bit, Python 3.13. 실행은 일반 사용자 권한, sudo는 `install.sh`에서만.
- 설치는 `cmdline.txt`를 절대 건드리지 않는다. `config.txt` 변경은 `raspi-config nonint do_spi 0`뿐이다.
- 오디오: `parec --format=float32le --rate=48000 --channels=1 --raw --latency-msec=20`. 분석 hop 1024, 스펙트럼 창 4096, YIN 창 2048, 70~4000Hz, 임계값 0.12, 유성음 = 비주기성 < 0.2 그리고 음량 > 게이트.
- 게이트 = max(−45 dBFS, 소음 바닥 + 12dB), 소음 바닥 = 최근 10초 RMS(dBFS)의 하위 10%.
- C# 이식값: FMIN 40, FMax = min(16000, 0.45·rate), 밴드 32개, 시작 감도 6.0dB, AdjustGain(+3/−12 dB/s, −24~+30), Smooth(상승 min(1, dt·30), 하강 1.6/s). 이식본은 원본과 rtol 1e-9 / atol 1e-12 이내.
- 음 명령: C D E F G A B → F13 F14 F15 F16 F17 F18 F19. |cent| ≤ 35, 유지 0.5초, 끊김 허용 0.06초, 재무장 0.15초, 전체 대기 1.0초, 키 탭 0.03초. 입력이 `desktop`이면 꺼짐. 가상 장치 이름 `soundclock-virtual`.
- LCD: 160×128 가로, RGB565 빅엔디언, SPI 기본 32,000,000Hz, 버스 0, CS 0, DC GPIO24, RST GPIO25, BL GPIO18. fps 기본 30, 최대 60. numpy 대체 구현이면 fps 상한 30.
- 모션: 화면 넘김 0.38초 ease-out cubic `1−(1−t)³`, LCD 토스트 0.25초 들어옴 / 1.6초 유지 / 0.3초 나감, 테마 크로스페이드 0.2초, 피크 하강 0.5/s.
- 자동 화면 전환: 유성음 1.0초 → 주파수 페이지, 조용 10초 → 시계, 수동 넘김 후 30초 동안 자동 전환 금지.
- LCD 조작 모드: 토글 키 `KEY_SCROLLLOCK`, `KEY_PAUSE`. 방향키·Enter·Esc만 소비하고 나머지는 가상 키보드로 다시 내보냄. 60초 무입력이면 자동 종료. Scroll Lock LED 표시.
- 알림 카드: 320×76px, 모서리 12, 테두리 1px, 원형 아이콘 32px, 제목 13px(굵기 500), 본문 12px, 진행 막대 3px. 들어옴 0.36초 ease-out cubic(슬라이드+페이드), 표시 4.0초, 나감 0.24초 ease-in cubic, 최대 3장, 밀림 0.22초, 마우스 올리면 멈춤, 클릭하면 닫힘, 여백 12px, 키보드 포커스 없음, 글꼴 Noto Sans CJK KR.
- 문구에 느낌표(!)와 "성공적으로"를 쓰지 않는다. 문구는 Task 12의 `copy.py`에 있는 그대로 쓴다.
- 테마(RGB): 닉시 주황 fg FF8A2A / dim 3A1A08 / accent FFD09A / bg 050302, VFD 청록 3FF0D0 / 0A2E28 / C8FFF4 / 020605, 게임보이 9BBC0F / 1F3A0C / E0F8A0 / 0F2A0F.
- 글꼴(OFL, 라이선스 파일 포함): Nixie One(큰 숫자), Galmuri11/Galmuri9(LCD 한글), Noto Sans CJK KR(카드).
- 경로: 설정 `~/.config/soundclock/config.toml`(`XDG_CONFIG_HOME` 존중), 상태 `~/.local/state/soundclock/state.json`(`XDG_STATE_HOME` 존중).
- 스레드 규칙: `ScreenController`는 LCD 스레드에서만, GTK는 메인 스레드에서만 만진다. `RingBuffer`와 `VirtualKeyboard`는 내부 잠금으로 스레드 안전하다.

## Review Focus

1. **웹캠 마이크가 빠지거나 parec이 죽음** → 프로그램은 계속 돌고, 3초 뒤 LCD에 "마이크 없음", 알림 카드 한 번, 1→2→5초 간격으로 재연결, 다시 꽂히면 정상 복귀. (Task 10 `test_source_lost_and_recovered`)
2. **LCD 조작 모드 중 키보드를 뽑았다 꽂음** → 예외 없이 그 장치를 버리고, 재스캔 때 새 키보드도 잡는다. 조작 모드 상태는 그대로 유지. (Task 11 `test_device_removed_while_grabbed`, `test_new_device_grabbed_in_lcd_mode`)
3. **config.toml 오타/잘못된 값** (숫자 자리에 글자, 없는 음 이름, 잘못된 키 이름, 회전 45) → 경고 후 기본값, 시작은 절대 실패하지 않음. (Task 1 `test_invalid_values_fall_back_with_warning`)
4. **벽시계 시간이 튐** (Pi 4는 RTC가 없어 부팅 후 NTP로 시간이 크게 점프) → 애니메이션은 monotonic 시계로 돌아가 튀지 않고, 시계 페이지는 새 시간만 보여줌. (Task 8 `test_wall_clock_jump_and_bad_dt`)
5. **데스크톱 세션이 없거나 gtk-layer-shell이 없음** (SSH로 실행, X11 세션) → 알림만 조용히 꺼지거나 일반 창으로 대체되고 나머지는 정상. (Task 12 `test_create_notifier_fallbacks`)

---

## 파일 구조

```
soundclock/                    # 저장소 루트 (Pi에서는 ~/soundclock)
├─ soundclock/
│  ├─ __init__.py  __main__.py  app.py  actions.py  sim.py
│  ├─ config.py      # Config/State 데이터클래스, TOML 읽기, 상태 저장
│  ├─ dsp.py         # C# Dsp + Smooth 이식
│  ├─ pitch.py       # YIN, 음이름, RMS, 적응형 게이트
│  ├─ analysis.py    # RingBuffer, Analyzer → AnalysisFrame
│  ├─ notecmd.py     # 음 유지 → Trigger
│  ├─ keyroute.py    # 키 라우팅 상태기계 (순수)
│  ├─ render/  core.py core_np.py core_c.py text.py themes.py pages.py screen.py
│  ├─ hw/      st7735.py audio.py keyboard.py
│  └─ desktop/ copy.py anim.py cardpaint.py notify.py
├─ lcdcore/  lcdcore.h lcdcore.c Makefile
├─ assets/fonts/  NixieOne-Regular.ttf Galmuri11.ttf Galmuri9.ttf OFL-*.txt
├─ autostart/soundclock.desktop   install.sh   uninstall.sh   README.md
└─ tests/  conftest.py test_*.py  golden/{extract_dsp.py, DspExtract.cs, Harness.cs, make_golden.sh, dsp_golden.json}
```

---

### Task 1: 저장소 뼈대 + 설정/상태

**Files:**
- Create: `soundclock/__init__.py` (`__version__ = "0.1.0"`), `soundclock/config.py`, `pytest.ini`(`testpaths = tests`), `tests/conftest.py`(저장소 루트를 `sys.path`에 추가), `.gitignore`(`__pycache__/`, `*.so`, `tests/out/`)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) LcdConfig(spi_bus=0, spi_cs=0, spi_hz=32_000_000, pin_dc=24, pin_rst=25, pin_bl=18, rotation=0, x_offset=0, y_offset=0, bgr=False, invert=False, fps=30)`
  - `AudioConfig(source="mic", mic_match="", a4_hz=440.0, gate_floor_db=-45.0, gate_margin_db=12.0)`
  - `NotesConfig(enabled=True, hold_s=0.5, cents_tol=35.0, gap_s=0.06, rearm_s=0.15, cooldown_s=1.0, keys={"C":"F13","D":"F14","E":"F15","F":"F16","G":"F17","A":"F18","B":"F19"}, run={})` (`run: dict[str, list[str]]`)
  - `UiConfig(clock_24h=True, auto_page=True, toggle_keys=("KEY_SCROLLLOCK","KEY_PAUSE"), lcd_mode_timeout_s=60.0)`
  - `Config(lcd, audio, notes, ui)`
  - `load_config(path: Path) -> tuple[Config, list[str]]` (두 번째 값은 경고 문장 목록)
  - `DEFAULT_CONFIG_TOML: str`, `default_config_path() -> Path`, `default_state_path() -> Path`
  - `@dataclass State(theme=0, page=0, source="mic", notes_enabled=True, auto_page=True, backlight=True)`, `State.from_config(cfg) -> State`, `load_state(path, cfg) -> State`, `save_state(state, path) -> None`

- [ ] **Step 1: 개발 환경 준비와 저장소 초기화**

Run:
```bash
cd /home/claude/soundclock && git init -q && git add docs && git commit -qm "docs: design and plan"
sudo apt-get install -y -qq libcairo2-dev libgirepository-2.0-dev gir1.2-pango-1.0 pkg-config shellcheck
pip install --break-system-packages -q pycairo PyGObject evdev
```
Expected: `python3 -c "import cairo, gi, evdev"` 오류 없음. (`libgirepository-2.0-dev`가 없으면 `libgirepository1.0-dev`)

- [ ] **Step 2: 실패하는 테스트 작성** — `tests/test_config.py`

```python
def test_missing_config_writes_default(tmp_path):
    p = tmp_path / "c" / "config.toml"
    cfg, warns = load_config(p)
    assert p.exists() and "[notes.keys]" in p.read_text()
    assert cfg.lcd.spi_hz == 32_000_000 and cfg.notes.keys["C"] == "F13" and warns == []

def test_overrides_parsed(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[lcd]\nspi_hz = 16000000\nrotation = 180\n[notes.keys]\nC = "F19"\n[notes.run]\nC = ["chromium"]\n[ui]\nclock_24h = false\n')
    cfg, warns = load_config(p)
    assert warns == [] and (cfg.lcd.spi_hz, cfg.lcd.rotation) == (16_000_000, 180)
    assert cfg.notes.keys["C"] == "F19" and cfg.notes.keys["D"] == "F14"     # 덮어쓴 음만 바뀜
    assert cfg.notes.run == {"C": ["chromium"]} and cfg.ui.clock_24h is False

def test_invalid_values_fall_back_with_warning(tmp_path):   # Review Focus 3
    p = tmp_path / "config.toml"
    p.write_text('[lcd]\nfps = "fast"\nrotation = 45\n[audio]\nsource = "radio"\n'
                 '[notes.keys]\nH = "F13"\nC = "F99"\n[ui]\ntoggle_keys = ["scroll"]\n[bogus]\nx = 1\n')
    cfg, warns = load_config(p)
    assert (cfg.lcd.fps, cfg.lcd.rotation, cfg.audio.source) == (30, 0, "mic")
    assert "H" not in cfg.notes.keys and cfg.notes.keys["C"] == "F13"
    assert cfg.ui.toggle_keys == ("KEY_SCROLLLOCK", "KEY_PAUSE")
    assert len(warns) >= 6

def test_unparseable_toml_returns_defaults(tmp_path):
    p = tmp_path / "config.toml"; p.write_text("[lcd\nfps=")
    cfg, warns = load_config(p)
    assert cfg == Config() and len(warns) == 1

def test_state_roundtrip_and_corrupt(tmp_path):
    cfg = Config(); p = tmp_path / "s" / "state.json"
    s = State.from_config(cfg); s.theme = 2; s.notes_enabled = False
    save_state(s, p)
    assert load_state(p, cfg) == s and not list(p.parent.glob("*.tmp"))
    p.write_text("{nope"); assert load_state(p, cfg) == State.from_config(cfg)
```

- [ ] **Step 3: 실패 확인** — Run: `python3 -m pytest tests/test_config.py -q` / Expected: ImportError

- [ ] **Step 4: `soundclock/config.py` 구현**

규칙: `tomllib`로 읽는다. 파일이 없으면 `DEFAULT_CONFIG_TOML`(한국어 주석, 모든 키와 기본값, `[notes.run]`은 `# C = ["chromium"]` 예시 주석만)을 쓰고 기본값을 돌려준다. 파싱 실패면 기본값 + 경고 1개. 검증 범위: `spi_hz` 1,000,000~62,500,000, 핀 0~27, `rotation` ∈ {0,180}, offset −10~10, `fps` 10~60, `source` ∈ {"mic","desktop"}, `a4_hz` 400~480, `keys`의 음 이름 ∈ C D E F G A B, 키 값 ∈ F13~F24(F20~F23이면 경고만 추가하고 허용), `run` 값은 비어 있지 않은 문자열 목록, `toggle_keys`는 `^KEY_[A-Z0-9_]+$`에 맞는 비어 있지 않은 목록, 나머지 실수 값은 0 초과. 잘못된 값 하나마다 경고 1개 + 그 값만 기본값. 모르는 섹션/키도 경고. `keys`는 기본표에 덮어쓰는 방식이다. `save_state`는 같은 폴더에 `.tmp`로 쓰고 `os.replace`.

- [ ] **Step 5: 통과 확인** — Run: `python3 -m pytest tests/test_config.py -q` / Expected: 5 passed

- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: config and state"`

---

### Task 2: C# DSP 이식 + 골든 테스트

**Files:**
- Create: `tests/golden/extract_dsp.py`, `tests/golden/DspExtract.cs`(생성 후 커밋), `tests/golden/Harness.cs`, `tests/golden/make_golden.sh`, `tests/golden/dsp_golden.json`(생성 후 커밋), `soundclock/dsp.py`
- Modify: `tests/conftest.py` (신호 도우미 추가)
- Test: `tests/test_dsp.py`

**Interfaces:**
- Produces (`soundclock/dsp.py`):
  `FMIN = 40.0`, `GAIN_DB_START = 6.0`, `clamp01(v) -> float`, `fmax(rate) -> float`, `band_edge(rate, i, count) -> float`, `band_center(rate, i, count) -> float`, `hann(n) -> np.ndarray[float64]`, `spectrum(samples, window) -> np.ndarray` (길이 n//2), `bands(mag, rate, gain_db, count) -> np.ndarray[float64]`, `adjust_gain(gain_db, max_level, dt) -> float`, `smooth(target, level, dt) -> None` (level을 제자리 수정), `overall(levels) -> float`, `hsv(h, s, v) -> tuple[int,int,int]`, `freq_label(f) -> str`
- Produces (`tests/conftest.py`): `sine(f, n, rate=48000, amp=0.5, phase_i=0) -> np.ndarray`, `lcg_noise(n, seed=12345, amp=0.25) -> np.ndarray`

- [ ] **Step 1: 원본 Dsp 추출 스크립트와 하네스 작성**

`extract_dsp.py <TaskbarPlayer.cs> <out.cs>`: `public static class Dsp`부터 중괄호 짝이 맞을 때까지 그대로 잘라, 맨 위에 `using System; using System.Drawing; using System.Globalization; using System.Text;`만 붙여 쓴다(네임스페이스 없음). `/home/claude/kit/TaskbarPlayer.cs`에서 한 번 생성해 `DspExtract.cs`를 커밋한다.
`Harness.cs`: 원본 `MainForm.Smooth`(TaskbarPlayer.cs 3259~3266행)를 **글자 그대로** `static void Smooth(double[] target, double[] level, double dt)`로 복사하고, 아래 입력으로 계산한 결과를 JSON으로 출력한다. 실수는 `ToString("R", CultureInfo.InvariantCulture)`.
- 신호(n=4096, rate=48000): `sine1k = 0.5*Math.Sin(2.0*Math.PI*1000*i/48000.0)`, `chord = 0.3·sin(220) + 0.2·sin(660) + 0.1·sin(5000)`(같은 식 형태), `noise`(LCG: `x = (1664525*x + 1013904223) mod 2^32`, seed 12345, `v = (x/2^32 − 0.5)*0.5`, 첫 값은 첫 갱신 뒤 x로), `silence`(0)
- 각 신호: `mag` 전체(2048개), `bands32_g6`(gain 6.0), `bands32_gm10`(gain −10.0), `bands5_g2`(gain 2.0, count 5)
- `hann8`, `hann4096_sum`, `band_edges_48k_32`(33개), `band_centers_48k_32`
- `adjust_gain`: 시작 6.0, dt 0.03, max_level 순서 `[0.99]*20 + [0.5]*40 + [0.02]*5 + [0.9]*5 + [1.0]*200` → 매 단계 값
- `smooth`: level 0 시작, target `[0.0,0.5,1.0,0.25]`로 dt 0.03 × 5회, 그다음 target 0으로 dt 0.05 × 10회 → 매 단계 level
- `overall`: `[]`, `[0.2,0.4]`, `[1.5,-1,0.5]` / `hsv`: (0,1,1), (120,1,1), (240,0.5,0.5), (-30,1,1), (725,0.3,0.9) / `freq_label`: 40, 999.4, 999.6, 1000, 1550, 16000

`make_golden.sh`: `mcs -r:System.Drawing.dll -out:/tmp/h.exe DspExtract.cs Harness.cs && mono /tmp/h.exe > dsp_golden.json`

- [ ] **Step 2: 골든 생성과 커밋** — Run: `bash tests/golden/make_golden.sh && python3 -c "import json;print(len(json.load(open('tests/golden/dsp_golden.json'))))"` / Expected: 키 개수 출력. `git add tests/golden && git commit -m "test: C# DSP golden data"`

- [ ] **Step 3: 실패하는 테스트 작성** — `tests/test_dsp.py`

```python
G = json.loads((Path(__file__).parent / "golden/dsp_golden.json").read_text())
SIG = {"sine1k": sine(1000, 4096), "chord": ..., "noise": lcg_noise(4096), "silence": np.zeros(4096)}  # 하네스와 같은 식

@pytest.mark.parametrize("name", list(SIG))
def test_spectrum_and_bands_match_csharp(name):
    mag = spectrum(SIG[name], hann(4096))
    np.testing.assert_allclose(mag, G[name]["mag"], rtol=1e-9, atol=1e-12)
    np.testing.assert_allclose(bands(mag, 48000, 6.0, 32), G[name]["bands32_g6"], rtol=1e-9, atol=1e-12)
    np.testing.assert_allclose(bands(mag, 48000, -10.0, 32), G[name]["bands32_gm10"], rtol=1e-9, atol=1e-12)
    np.testing.assert_allclose(bands(mag, 48000, 2.0, 5), G[name]["bands5_g2"], rtol=1e-9, atol=1e-12)

def test_scalar_helpers_match_csharp():  # hann8, hann sum, edges, centers, adjust_gain 시퀀스, smooth 시퀀스, overall, hsv, freq_label
    ...각각 assert_allclose(rtol=1e-9) 또는 == (hsv, freq_label)

def test_bands_finite_on_extremes():
    sq = np.sign(sine(100, 4096, amp=1.0)) * 1.0          # 클리핑된 사각파
    for x in (sq, np.full(4096, 0.3), np.zeros(4096)):
        b = bands(spectrum(x, hann(4096)), 48000, 30.0, 32)
        assert np.all(np.isfinite(b)) and b.min() >= 0 and b.max() <= 1
```

- [ ] **Step 4: 실패 확인** — Run: `python3 -m pytest tests/test_dsp.py -q` / Expected: ImportError

- [ ] **Step 5: `soundclock/dsp.py` 구현** — C# 코드를 줄 단위로 옮긴다. FFT는 `np.fft.rfft(samples*window)[: n//2]`. `bands`의 반올림은 C# `Math.Round`(짝수 반올림)와 같은 파이썬 `round`, 올림은 `math.ceil`, 거듭제곱은 `math.pow`, log2는 `math.log(x, 2.0)`처럼 원본과 같은 스칼라 연산을 쓴다.

- [ ] **Step 6: 통과 확인** — Run: `python3 -m pytest tests/test_dsp.py -q` / Expected: 모두 통과

- [ ] **Step 7: Commit** — `git commit -am "feat: port C# DSP with golden tests"` (새 파일은 `git add` 먼저)

---

### Task 3: 음높이(YIN), 음이름, 게이트

**Files:** Create `soundclock/pitch.py` / Test `tests/test_pitch.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) PitchResult(f0: float | None, aperiodicity: float)`
  - `yin(samples: np.ndarray, rate: int, fmin=70.0, fmax=4000.0, threshold=0.12) -> PitchResult`
  - `SOLFEGE = {"C":"도","D":"레","E":"미","F":"파","G":"솔","A":"라","B":"시"}`
  - `@dataclass(frozen=True) NoteInfo(midi: int, letter: str, octave: int, cents: int, solfege: str | None)` + 속성 `name -> f"{letter}{octave}"` (`letter`는 "C", "C#" … "B")
  - `note_of(f: float, a4_hz=440.0) -> NoteInfo`
  - `rms_dbfs(samples) -> float` (무음이면 −120.0)
  - `AdaptiveGate(floor_db=-45.0, margin_db=12.0, window_s=10.0)`, `.update(level_db: float, now: float) -> float` (현재 게이트 dB 반환)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
@pytest.mark.parametrize("f", [82.41, 110.0, 261.63, 440.0, 1046.5, 2093.0, 3000.0])
def test_yin_sine_within_1_cent(f):
    r = yin(sine(f, 2048), 48000)
    assert r.aperiodicity < 0.2 and abs(1200 * math.log2(r.f0 / f)) <= 1.0

def test_yin_sawtooth_no_octave_error():
    t = np.arange(2048) / 48000; saw = 0.4 * (2 * ((220 * t) % 1.0) - 1)
    assert abs(1200 * math.log2(yin(saw, 48000).f0 / 220)) <= 10

def test_yin_noise_and_dc_are_aperiodic():
    assert yin(lcg_noise(2048), 48000).aperiodicity >= 0.2
    r = yin(np.full(2048, 0.3), 48000); assert r.f0 is None or r.aperiodicity >= 0.2

def test_yin_silence():
    assert yin(np.zeros(2048), 48000).f0 is None

def test_note_of():
    a = note_of(440.0); assert (a.name, a.cents, a.solfege) == ("A4", 0, "라")
    c = note_of(523.25); assert (c.name, c.cents, c.solfege) == ("C5", 0, "도")
    s = note_of(466.16); assert (s.letter, s.solfege) == ("A#", None)
    assert note_of(445.0).cents == 20 and note_of(1046.5).name == "C6"

def test_rms_dbfs():
    assert abs(rms_dbfs(sine(1000, 4800, amp=1.0)) + 3.01) < 0.05 and rms_dbfs(np.zeros(10)) == -120.0

def test_adaptive_gate():
    g = AdaptiveGate()
    for i in range(500): v = g.update(-70.0, i * 0.0213)
    assert v == -45.0
    g2 = AdaptiveGate()
    for i in range(500): v = g2.update(-40.0, i * 0.0213)
    assert abs(v - (-28.0)) < 1e-9
```

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_pitch.py -q` / Expected: ImportError

- [ ] **Step 3: `pitch.py` 구현**
  - YIN: 적분 창 W = N/2(=1024), τ ∈ [floor(rate/fmax), min(ceil(rate/fmin), W−1)]. 차이함수 `d(τ) = e0 + eτ − 2·r(τ)`에서 r(τ)는 `x[:W]`와 `x`의 상호상관을 FFT(N+W 이상인 2의 거듭제곱 길이)로, 에너지 항은 누적합으로 계산한다. 누적평균정규화 `d'(τ)=d(τ)·τ/Σ_{1..τ}d`(누적합이 0이면 `d'=1`). 범위 안에서 처음으로 `d' < threshold`인 τ에서 시작해 이웃 최솟값까지 내려가고, 없으면 전체 최솟값을 쓴다. 비주기성 = 그 τ의 `d'`. 포물선 보간은 **원래 차이함수 d**의 세 점(τ−1, τ, τ+1)에 한다(d'에 하면 높은 음에서 치우침이 생겨 1 cent를 못 맞춤). f0 = rate/τ_보간. 총에너지가 0이면 `PitchResult(None, 1.0)`.
  - `note_of`: midi = round(69 + 12·log2(f/a4)), cents = round(1200·log2(f / (a4·2^((midi−69)/12)))), octave = midi//12 − 1.
  - `AdaptiveGate`: (시각, dB)를 deque에 넣고 window_s보다 오래된 것은 버린다. 소음 바닥 = `np.percentile(values, 10)`, 게이트 = max(floor_db, 바닥 + margin_db).

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_pitch.py -q` / Expected: 모두 통과

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: YIN pitch, note naming, adaptive gate"`

---

### Task 4: 링버퍼와 Analyzer

**Files:** Create `soundclock/analysis.py` / Test `tests/test_analysis.py`

**Interfaces:**
- Consumes: Task 2 `dsp.*`, Task 3 `yin`, `note_of`, `rms_dbfs`, `AdaptiveGate`, Task 1 `AudioConfig`
- Produces:
  - `RingBuffer(capacity: int)`: `.write(samples) -> None`, `.latest(n) -> np.ndarray[float64]`(모자라면 앞을 0으로 채움), `.total_written: int`. 모든 메서드는 내부 `threading.Lock`으로 보호된다.
  - `@dataclass(frozen=True) AnalysisFrame(t: float, level_db: float, gate_db: float, voiced: bool, f0: float | None, aperiodicity: float, hz_display: float | None, note: NoteInfo | None, bands: tuple[float, ...], overall: float, gain_db: float, stale: bool)`
  - `Analyzer(cfg: AudioConfig)` 상수 `RATE=48000, HOP=1024, FFT_N=4096, YIN_N=2048, BANDS=32`, `.process(buf: RingBuffer, now: float, dt: float, last_audio_at: float) -> AnalysisFrame`
  - `SILENT_FRAME: AnalysisFrame` (stale=True, 막대 0)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def feed(an, buf, x, t0=0.0):
    frames, t = [], t0
    for i in range(0, len(x) - 1023, 1024):
        buf.write(x[i:i+1024]); t += 1024/48000
        frames.append(an.process(buf, t, 1024/48000, last_audio_at=t))
    return frames

def test_a4_tone_is_voiced_and_named():
    an, buf = Analyzer(AudioConfig()), RingBuffer(8192)
    f = feed(an, buf, sine(440, 48000 // 2))[-1]
    assert f.voiced and f.note.name == "A4" and abs(f.note.cents) <= 2
    k = int(np.argmax(f.bands)); assert dsp.band_edge(48000, k, 32) <= 440 < dsp.band_edge(48000, k + 1, 32)

def test_silence_unvoiced():
    f = feed(Analyzer(AudioConfig()), RingBuffer(8192), np.zeros(24000))[-1]
    assert not f.voiced and f.hz_display is None and f.note is None

def test_stale_after_3s_without_audio():
    an, buf = Analyzer(AudioConfig()), RingBuffer(8192)
    f = an.process(buf, now=10.0, dt=0.02, last_audio_at=6.5)
    assert f.stale and max(f.bands) == 0.0

def test_gain_turns_down_for_loud_input():
    fr = feed(Analyzer(AudioConfig()), RingBuffer(8192), 0.9 * np.sign(sine(300, 48000 * 2)))
    assert fr[-1].gain_db < fr[0].gain_db

def test_display_hz_is_median_and_resets_after_unvoiced():
    an, buf = Analyzer(AudioConfig()), RingBuffer(8192)
    feed(an, buf, sine(440, 24000)); feed(an, buf, np.zeros(24000), t0=0.5)
    f = feed(an, buf, sine(880, 4096 * 2), t0=1.0)[-1]
    assert f.note.name == "A5"
```

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_analysis.py -q` / Expected: ImportError

- [ ] **Step 3: 구현** — `process` 순서: stale이면 `SILENT_FRAME`에 t만 바꿔 반환 → `latest(FFT_N)`로 spectrum/bands(현재 gain) → `gain_db = adjust_gain(gain_db, max(bands), dt)` → `latest(YIN_N)`로 `rms_dbfs`, 게이트 갱신, `yin` → voiced 판정 → voiced면 f0를 최근 5개 기록에 넣고 중앙값을 `hz_display`로, 0.3초 넘게 unvoiced면 기록 비움(`hz_display=None`) → `note = note_of(hz_display, a4)` → `overall(bands)`.

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_analysis.py -q` / Expected: 5 passed

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: analyzer"`

---

### Task 5: 음 명령 추적기

**Files:** Create `soundclock/notecmd.py` / Modify `tests/conftest.py` (`make_frame` 추가) / Test `tests/test_notecmd.py`

**Interfaces:**
- Consumes: `AnalysisFrame`, `NoteInfo`, `note_of`, `NotesConfig`
- Produces:
  - `@dataclass(frozen=True) Trigger(letter: str, key: str, note_name: str, hz: float, solfege: str)`
  - `NoteCommandTracker(cfg: NotesConfig)`, `.update(frame: AnalysisFrame, now: float, enabled: bool) -> Trigger | None`, 속성 `.hold_progress: float` (0~1)
  - conftest: `make_frame(hz: float | None, t: float, voiced=True) -> AnalysisFrame` (`note=note_of(hz)`, 나머지는 기본값)

- [ ] **Step 1: 실패하는 테스트 작성** (프레임 간격 0.02초)

```python
def run(tr, hz_at, t_end, enabled=True):
    out, t = [], 0.0
    while t <= t_end + 1e-9:
        hz = hz_at(t); trg = tr.update(make_frame(hz, t, voiced=hz is not None), t, enabled)
        if trg: out.append((round(t, 3), trg))
        t += 0.02
    return out

def test_hold_triggers_once():
    out = run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5, 1.2)
    assert len(out) == 1 and 0.5 <= out[0][0] <= 0.54
    assert (out[0][1].key, out[0][1].solfege, out[0][1].note_name) == ("F13", "도", "C6")

def test_sharp_and_out_of_tolerance_ignored():
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 554.37, 1.0) == []        # C#5
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 523.25 * 2 ** (40/1200), 1.0) == []

def test_gap_tolerance():
    ok = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.20 < t < 0.25 else 1046.5, 0.8)
    assert len(ok) == 1
    reset = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.20 < t < 0.29 else 1046.5, 1.0)
    assert len(reset) == 1 and 0.79 <= reset[0][0] <= 0.83   # 0.30부터 다시 0.5초

def test_glide_never_triggers():
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 440 * 2 ** (3 * t / 12), 3.0) == []

def test_rearm_and_cooldown():
    held = run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5, 3.0)
    assert len(held) == 1
    short = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.6 < t < 0.7 else 1046.5, 1.5)
    assert len(short) == 1                                   # 0.1초 끊김 < 0.15 재무장
    long_ = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.6 < t < 0.8 else 1046.5, 1.8)
    assert len(long_) == 2                                   # 0.16초 끊김 ≥ 0.15 → 재무장
    other = run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5 if t < 0.55 else 587.33, 1.8)
    assert [k.key for _, k in other] == ["F13", "F14"] and other[1][0] >= 1.5   # 대기 1.0초

def test_disabled_and_custom_keys():
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5, 1.0, enabled=False) == []
    cfg = NotesConfig(keys={**NotesConfig().keys, "C": "F19"})
    assert run(NoteCommandTracker(cfg), lambda t: 1046.5, 0.6)[0][1].key == "F19"

def test_hold_progress():
    tr = NoteCommandTracker(NotesConfig()); run(tr, lambda t: 1046.5, 0.24)
    assert 0.45 <= tr.hold_progress <= 0.52
```

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_notecmd.py -q` / Expected: ImportError

- [ ] **Step 3: 구현** — 상태: `cur`(지금 유지 중인 음 글자), `hold_start`, `last_match`, `fired`(마지막으로 발동한 글자, 재무장 전까지), `off_since`, `cooldown_until`.
```
match = voiced and note and note.solfege and |note.cents| <= tol → letter
fired 처리: letter == fired면 off_since=None, 아니면 off_since를 시작/유지하고 now-off_since >= rearm_s면 fired=None
letter가 있음: letter == cur면 last_match=now, 아니면 cur=letter, hold_start=last_match=now
letter가 없음: cur가 있고 now-last_match > gap_s면 cur=None
progress = (last_match-hold_start)/hold_s (cur가 있고 cur != fired일 때, 0~1로 자름) 아니면 0
cur가 있고 cur != fired이고 last_match-hold_start >= hold_s이고 now >= cooldown_until이면
   → Trigger 반환, fired=cur, off_since=None, cooldown_until=now+cooldown_s, cur=None, progress=0
enabled가 False면 상태를 모두 지우고 None
```

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_notecmd.py -q` / Expected: 모두 통과

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: note command tracker"`

---

### Task 6: lcdcore (C) + numpy 대체 구현

**Files:** Create `lcdcore/lcdcore.h`, `lcdcore/lcdcore.c`, `lcdcore/Makefile`, `soundclock/render/__init__.py`, `soundclock/render/core.py`, `soundclock/render/core_np.py`, `soundclock/render/core_c.py` / Test `tests/test_lcdcore.py`

**Interfaces:**
- Produces (C, `liblcdcore.so`):
```c
void lc_fill(uint16_t *fb, int w, int h, uint16_t c);
void lc_fill_rect(uint16_t *fb, int w, int h, int x, int y, int rw, int rh, uint16_t c);
void lc_blend_rect(uint16_t *fb, int w, int h, int x, int y, int rw, int rh, uint16_t c, int alpha);
void lc_blit_mask(uint16_t *fb, int w, int h, int x, int y, const uint8_t *mask, int mw, int mh, uint16_t c);
void lc_bars(uint16_t *fb, int w, int h, int x, int y, int bw, int gap, int maxh, int n,
             const uint8_t *levels, const uint8_t *peaks, uint16_t c_bar, uint16_t c_peak, uint16_t c_dim);
void lc_sector(uint16_t *fb, int w, int h, int cx16, int cy16, int rin16, int rout16, int a0_mdeg, int a1_mdeg, uint16_t c);
void lc_compose_h(uint16_t *dst, const uint16_t *a, const uint16_t *b, int w, int h, int offset);
void lc_crossfade(uint16_t *dst, const uint16_t *a, const uint16_t *b, int n, int alpha);
void lc_pack_be(const uint16_t *src, uint8_t *out, int n);
int  lc_spi_open(const char *path, int speed_hz);              /* fd 또는 -errno */
int  lc_spi_write(int fd, const uint8_t *buf, int len, int speed_hz); /* 0 또는 -errno */
void lc_spi_close(int fd);
```
- Produces (Python): `rgb565(r, g, b) -> int`, `load_core(prefer="c", lib_path: Path | None = None) -> Core`. `Core`는 `.name`("c" 또는 "numpy")과 메서드 `fill(fb,c)`, `fill_rect(fb,x,y,w,h,c)`, `blend_rect(fb,x,y,w,h,c,alpha)`, `blit_mask(fb,x,y,mask,c)`, `bars(fb,x,y,bw,gap,maxh,levels_u8,peaks_u8,c_bar,c_peak,c_dim)`, `sector(fb,cx16,cy16,rin16,rout16,a0_mdeg,a1_mdeg,c)`, `compose_h(dst,a,b,offset)`, `crossfade(dst,a,b,alpha)`, `pack_be(fb) -> bytes`를 가진다. 프레임버퍼는 `np.ndarray(shape=(h,w), dtype=uint16)`, C-contiguous. C 쪽은 `.spi_open/.spi_write/.spi_close`도 가진다(numpy 쪽은 없음).

**두 구현이 반드시 같아야 하는 규칙:**
- 섞기: 565를 r5/g6/b5로 풀고, 채널마다 `(src*a + dst*(255-a) + 127) / 255`(정수 나눗셈), a는 0~255로 자른 뒤 다시 묶는다.
- `blit_mask`: a==0이면 건너뜀, a==255면 그대로 씀, 그 외는 섞기. 모든 그리기는 화면 밖을 잘라낸다(음수 좌표 포함).
- `bars`: i번째 막대 x = x + i·(bw+gap). 먼저 (x, y, bw, maxh)를 c_dim으로 칠한다. 높이 hb = levels[i]·maxh/255(정수)를 아래에서부터 c_bar로 칠한다. peaks[i] > 0이면 ph = peaks[i]·maxh/255, 행 `max(y, y+maxh−ph−2)`부터 높이 2를 c_peak로 칠한다.
- `sector`: 각도는 밀리도, 0 = 12시 방향, 시계방향으로 증가. 화면 좌표(y 아래)에서 각도 θ의 방향 벡터 = (sin θ, −cos θ)이고, 이를 `round(·×16384)`로 한 번만 정수화한다. 원의 경계 상자 안의 픽셀마다 4×4 부분표본 위치 `(px·16 + 2 + 4·sx, py·16 + 2 + 4·sy)`를 쓴다. 부분표본이 안쪽인 조건: `rin16² ≤ dx²+dy² ≤ rout16²`(int64) 그리고 각도 조건(cross(a,b)=a.x·b.y−a.y·b.x; 범위 ≥ 360000이면 전부, ≤ 180000이면 cross(v0,p) ≥ 0 그리고 cross(p,v1) ≥ 0, 그보다 크면 cross(v1,p) > 0 그리고 cross(p,v0) > 0이 **아닌** 경우). 안쪽 개수 k로 알파 = k·255/16(정수) → 섞기.
- `compose_h`: offset을 0~w로 자른다. 각 행 = `a[offset:w] + b[0:offset]`.
- `crossfade`: `b`를 알파만큼 `a` 위에 섞기(같은 섞기 식).
- `pack_be`: `out[2i] = src[i] >> 8`, `out[2i+1] = src[i] & 0xFF`.
- `lc_spi_write`: `SPI_IOC_MESSAGE(1)`을 4096바이트씩, `speed_hz`·`bits_per_word=8` 지정. `lc_spi_open`은 mode 0, 8비트, 최대 속도 설정.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
@pytest.fixture(scope="session")
def cores():
    subprocess.run(["make", "-C", "lcdcore"], check=True)
    c = load_core("c"); n = load_core("numpy"); assert (c.name, n.name) == ("c", "numpy"); return c, n

def test_blend_formula_exact(cores):
    for core in cores:
        fb = np.zeros((4, 4), np.uint16); core.blend_rect(fb, 0, 0, 4, 4, 0xFFFF, 128)
        assert fb[0, 0] == (16 << 11) | (32 << 5) | 16

def test_random_ops_identical(cores):          # 연산 종류마다 200개씩, 화면 밖 좌표 포함
    c, n = cores; rng = np.random.default_rng(7)
    for case in range(200):
        a = rng.integers(0, 65536, (128, 160), dtype=np.uint16); b = a.copy()
        args = random_args_for(case, rng)        # fill_rect/blend_rect/blit_mask/bars/sector 를 돌아가며
        getattr(c, args.op)(a, *args.v); getattr(n, args.op)(b, *args.v)
        assert np.array_equal(a, b), args

def test_compose_crossfade_pack(cores):
    for core in cores:
        a = np.full((2, 4), 1, np.uint16); b = np.full((2, 4), 2, np.uint16); d = np.empty_like(a)
        core.compose_h(d, a, b, 0); assert (d == 1).all()
        core.compose_h(d, a, b, 4); assert (d == 2).all()
        core.compose_h(d, a, b, 1); assert d[0].tolist() == [1, 1, 1, 2]
        assert core.pack_be(np.array([[0x1234]], np.uint16)) == b"\x12\x34"

def test_sector_full_ring_symmetric(cores):
    for core in cores:
        fb = np.zeros((128, 160), np.uint16)
        core.sector(fb, 80*16, 64*16, 10*16, 40*16, 0, 360000, 0xFFFF)
        assert fb[64, 105] == fb[64, 55] == 0xFFFF            # 링 안쪽 (좌우 모두)
        assert fb[64, 80] == fb[64, 85] == 0                  # 안쪽 구멍

def test_fallback_when_lib_missing(tmp_path):
    with pytest.warns(UserWarning): assert load_core("c", lib_path=tmp_path / "none.so").name == "numpy"
```
(`random_args_for`는 테스트 파일 안의 도우미다. 연산을 `case % 5`로 고르고 좌표는 −20~180, 크기 0~60, 알파 0~255, 각도 0~400000, 색은 임의 값으로 뽑는다.)

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_lcdcore.py -q` / Expected: 실패 (make 또는 import)

- [ ] **Step 3: C 구현과 Makefile** — `CFLAGS = -O3 -std=c11 -fPIC -Wall -Wextra -Werror`, `liblcdcore.so: lcdcore.c lcdcore.h` → `$(CC) $(CFLAGS) -shared -o $@ lcdcore.c`. 프레임마다 메모리를 할당하지 않는다.

- [ ] **Step 4: Python 래퍼** — `core_c.py`는 ctypes 시그니처를 모두 선언하고 배열은 `np.ctypeslib.ndpointer`로 넘긴다(contiguous 확인). `core_np.py`는 위 규칙을 그대로 벡터화한다(sector는 경계 상자 안에서 부분표본 16개를 정수 배열로 계산). `load_core`는 `.so`를 못 찾거나 못 읽으면 `warnings.warn`(UserWarning) 후 numpy를 돌려준다. 기본 경로는 `<repo>/lcdcore/liblcdcore.so`.

- [ ] **Step 5: 통과 확인** — Run: `python3 -m pytest tests/test_lcdcore.py -q` / Expected: 모두 통과

- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: lcdcore C renderer with identical numpy fallback"`

---

### Task 7: 글꼴, 테마, 페이지 그리기

**Files:** Create `assets/fonts/*`, `soundclock/render/text.py`, `soundclock/render/themes.py`, `soundclock/render/pages.py` / Test `tests/test_pages.py`

**Interfaces:**
- Consumes: `Core`, `rgb565`, `AnalysisFrame`, `NoteInfo`, `State`
- Produces:
  - `FontBank(fonts_dir: Path)`, `.mask(text, face, size, glow=0) -> np.ndarray[uint8]`(캐시됨), `.measure(text, face, size) -> tuple[int, int]`. `face` ∈ {"nixie": NixieOne-Regular.ttf, "ui": Galmuri11.ttf, "small": Galmuri9.ttf}. "ui"/"small"은 안티에일리어싱 없이(`fontmode="1"`), "nixie"는 안티에일리어싱 + glow면 GaussianBlur(radius=glow)를 0.6배 해서 max 합성.
  - `@dataclass(frozen=True) Theme(name: str, fg: int, dim: int, accent: int, bg: int)` (RGB565), `THEMES: tuple[Theme, Theme, Theme]` (Global Constraints의 색)
  - `W, H = 160, 128`, `PAGE_NAMES = ("시계", "주파수", "스펙트럼", "매직아이", "설정")`, `SETTINGS_ITEMS = ("source", "notes_enabled", "auto_page", "backlight")`, `SETTINGS_LABELS = ("소리 입력", "소리 명령", "자동 화면 전환", "백라이트")`
  - `@dataclass View(wall: datetime, frame: AnalysisFrame | None, bars: np.ndarray, peaks: np.ndarray, eye: float, hold_progress: float, lcd_mode: bool, mic_missing: bool, clock_24h: bool, theme: Theme, state: State, settings_sel: int)`
  - `clock_text(wall: datetime, h24: bool) -> tuple[str | None, str]`, `date_text(wall) -> str`, `setting_value_text(key: str, state: State) -> str`
  - `render_page(core, fonts, fb, page: int, view: View) -> None`, `render_toast(core, fonts, fb, title, body, y: int, theme) -> None`, `render_badge(core, fonts, fb, theme) -> None`

- [ ] **Step 1: 글꼴 받기** — Nixie One은 google/fonts 저장소의 `ofl/nixieone/NixieOne-Regular.ttf`와 `OFL.txt`, 갈무리는 `npm pack galmuri` 패키지(또는 GitHub 릴리스)의 `Galmuri11.ttf`, `Galmuri9.ttf`와 `ofl.md`. 라이선스는 `assets/fonts/OFL-NixieOne.txt`, `OFL-Galmuri.md`로 저장. 확인: `python3 -c "from PIL import ImageFont as F; print(F.truetype('assets/fonts/Galmuri11.ttf',12).getbbox('도레미'))"`가 폭이 0이 아닌 상자를 출력.

- [ ] **Step 2: 실패하는 테스트 작성**

```python
def test_clock_and_date_text():
    d = datetime(2026, 12, 12, 15, 5)
    assert clock_text(d, True) == (None, "15:05") and clock_text(d, False) == ("오후", "3:05")
    assert clock_text(datetime(2026, 1, 1, 0, 0), False) == ("오전", "12:00")
    assert date_text(d) == "12월 12일 토요일"

def test_setting_values():
    s = State(); assert setting_value_text("source", s) == "마이크"
    s.source = "desktop"; s.backlight = False
    assert setting_value_text("source", s) == "Pi 소리" and setting_value_text("backlight", s) == "꺼짐"

@pytest.mark.parametrize("page", range(5))
@pytest.mark.parametrize("ti", range(3))
def test_every_page_renders(page, ti, tmp_path):
    core, fonts = load_core("numpy"), FontBank(FONTS)
    fb = np.zeros((128, 160), np.uint16)
    render_page(core, fonts, fb, page, sample_view(theme=THEMES[ti], hz=1046.5))
    assert (fb != THEMES[ti].bg).sum() > 300
    save_png(fb, Path("tests/out") / f"p{page}_t{ti}.png")      # 눈으로 확인용, 커밋하지 않음

def test_freq_page_quiet_vs_voiced():
    a, b = render(1, sample_view(hz=None)), render(1, sample_view(hz=1046.5))
    assert not np.array_equal(a, b)
```
(`FONTS`, `sample_view(**kw)`, `render(page, view)`, `save_png(fb, path)`은 테스트 파일 안의 도우미다. `save_png`는 RGB565를 RGB888로 바꿔 3배 nearest로 저장한다.)

- [ ] **Step 3: 실패 확인** — Run: `python3 -m pytest tests/test_pages.py -q` / Expected: ImportError

- [ ] **Step 4: 구현** — 배치는 승인한 시안을 따른다(좌표 단위 px).
  - 공통: 왼쪽 위 (6, 3)에 페이지 이름("ui"), 오른쪽 위 (147, 6) 반지름 3의 레벨 점(유성음이면 fg, 아니면 dim). `mic_missing`이면 점 대신 "마이크 없음"("small", accent, 오른쪽 정렬). 아래 가운데 페이지 점 5개(5×2px, 간격 9, 현재는 accent).
  - 시계: "nixie" 크기 46, glow 2. 숫자 칸마다 0~9를 dim으로 겹친 유령 숫자 위에 현재 숫자를 fg로. 콜론은 짝수 초에만. 초 두 자리("ui", accent) 오른쪽 아래. 12시간제면 prefix("오전/오후")를 숫자 왼쪽 위에. `date_text`는 가운데 y≈104.
  - 주파수: `hz_display`가 있으면 Hz 정수("nixie" 34, fg) + "Hz"(accent), `"{note.name} {solfege}"`(반음이면 solfege 생략), cent 막대(x 20~140, 가운데 눈금, 바늘 x = 80 + cents/50·58, |cents| < 8이면 accent), 아래에 `f"{cents:+d}¢"`, `hold_progress > 0`이면 맨 아래 2px 진행 막대. 없으면 "---"(dim) + "조용해요".
  - 스펙트럼: `bars(fb, 0, 20, 4, 1, 86, levels_u8, peaks_u8, fg, accent, dim)`, 눈금 "100", "1k", "10k"는 `band_edge`로 x를 계산해 "small"로.
  - 매직아이: 중심 (80, 62), 바깥 반지름 44, 안쪽 0. 먼저 dim으로 전체 원, 그림자 폭 g = (1 − min(1, eye·1.2))·92° + 5°, `sector(…, a0 = g/2, a1 = 360° − g/2, fg)`, 가운데 반지름 12의 bg 원, 아래에 `f"{round(eye*100)}%"`.
  - 설정: 4줄(라벨 왼쪽, 값 오른쪽), 선택 줄은 fg 배경 + bg 글자.
  - `render_toast`: (14, y, 132, 28) bg 채움 + 1px fg 테두리, 제목(accent)과 본문(fg) 두 줄("ui"). `render_badge`: 오른쪽 위에 "조작"(bg 글자, accent 배경, "small").
  - 막대값 → u8: `np.clip(np.rint(v*255), 0, 255).astype(np.uint8)`.

- [ ] **Step 5: 통과 확인과 눈으로 보기** — Run: `python3 -m pytest tests/test_pages.py -q` / Expected: 모두 통과. `tests/out/*.png` 15장을 열어 시안과 비슷한지 확인한다.

- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: fonts, themes, LCD pages"`

---

### Task 8: 화면 컨트롤러 (넘김·토스트·자동 전환·부드러움)

**Files:** Create `soundclock/render/screen.py` / Test `tests/test_screen.py`

**Interfaces:**
- Consumes: Task 6 `Core`, Task 7 `FontBank`, `THEMES`, `render_page`, `render_toast`, `render_badge`, `View`, `SETTINGS_ITEMS`, `SETTINGS_LABELS`, `setting_value_text`, Task 2 `dsp.smooth`, Task 1 `State`, `UiConfig`
- Produces:
  - `@dataclass(frozen=True) SettingsChange(key: str, value: object)` (`key` ∈ "theme", "source", "notes_enabled", "auto_page", "backlight")
  - `ScreenController(core, fonts, state: State, ui: UiConfig)`
    - `.nav(delta: int, now: float) -> None` (슬라이드 중이면 무시, `state.page`를 바꿈, 수동 시각 기록)
    - `.up_down(delta: int, now: float) -> SettingsChange | None` (설정 페이지면 선택 이동 후 None, 그 외면 `state.theme` 순환 + 크로스페이드 + 토스트("테마 바뀜", 이름) + `SettingsChange("theme", idx)`)
    - `.enter(now: float) -> SettingsChange | None` (설정 페이지에서만. 다음 값을 계산해 반환하고 **state는 바꾸지 않음**. source는 mic↔desktop, 나머지는 bool 반전)
    - `.toast(title: str, body: str, now: float) -> None` (대기열 최대 3개, 넘치면 가장 오래된 것 버림)
    - `.set_lcd_mode(on: bool) -> None`
    - `.frame(now: float, wall: datetime, analysis: AnalysisFrame | None, hold_progress: float, mic_missing: bool) -> np.ndarray` (보낼 프레임버퍼 (128,160) uint16)
  - 상수 `SLIDE_S=0.38, TOAST_IN_S=0.25, TOAST_HOLD_S=1.6, TOAST_OUT_S=0.3, FADE_S=0.2, AUTO_ON_S=1.0, AUTO_OFF_S=10.0, MANUAL_HOLD_S=30.0, PEAK_FALL=0.5`
  - 테스트가 읽는 속성: `.state`, `.sliding: bool`, `.slide_offset: int`, `.toasts: list[Toast]`(`@dataclass Toast(title: str, body: str)`, 0번이 지금 보이는 것), `.toast_y: int`, `.settings_sel: int`, `.last_dt: float`, `.bars_level: np.ndarray`(32개)

- [ ] **Step 1: 실패하는 테스트 작성** (`ctl()`은 numpy 코어 + FontBank + `State()` + `UiConfig()`로 만드는 테스트 도우미, `vf(t)`는 유성음 프레임, `qf(t)`는 무음 프레임, `steps(s, t0, t1, dt=0.05, f=None)`는 t0 다음부터 t1까지 dt 간격으로 `s.frame(t, WALL, f, 0, False)`를 부르는 도우미. dt가 0.1초로 잘리므로 시간은 항상 이 도우미로 진행한다.)

```python
def test_slide_timing_and_nav_ignored_while_sliding():
    s = ctl(); s.frame(0.0, WALL, None, 0, False)
    s.nav(+1, 0.0); s.nav(+1, 0.0)                       # 두 번째는 무시
    assert s.state.page == 1 and s.sliding
    steps(s, 0.0, 0.19, dt=0.019); assert 130 <= s.slide_offset <= 150     # e(0.5) = 0.875
    steps(s, 0.19, 0.45); assert not s.sliding and s.state.page == 1

def test_auto_switch_and_manual_hold():
    s = ctl(); t = 0.0
    while t < 1.2: s.frame(t, WALL, vf(t), 0, False); t += 0.05
    assert s.state.page == 1                              # 시계 → 주파수
    while t < 12.0: s.frame(t, WALL, qf(t), 0, False); t += 0.05
    assert s.state.page == 0                              # 10초 조용 → 시계
    s.nav(+1, t); s.nav(+1, t + 0.5)                      # 수동으로 스펙트럼(2)
    for k in range(int(40 / 0.05)): s.frame(t + 1 + k * 0.05, WALL, vf(0), 0, False)
    assert s.state.page == 2                              # 수동 페이지에서는 자동 전환 없음

def test_toast_lifecycle_and_queue():
    s = ctl(); s.frame(0.0, WALL, None, 0, False)
    for i in range(5): s.toast(f"t{i}", "b", 0.0)
    assert [x.title for x in s.toasts] == ["t2", "t3", "t4"]
    steps(s, 0.0, 0.1); assert -30 < s.toast_y < 4
    steps(s, 0.1, 1.0); assert s.toast_y == 4
    steps(s, 1.0, 2.3); assert s.toasts[0].title == "t3"          # t2는 0.25+1.6+0.3초 뒤 끝남

def test_theme_change_and_settings_enter():
    s = ctl(); ch = s.up_down(+1, 0.0)
    assert ch == SettingsChange("theme", 1) and s.state.theme == 1 and s.toasts[-1].body == THEMES[1].name
    s.state.page = 4; assert s.up_down(+1, 1.0) is None and s.settings_sel == 1
    assert s.enter(1.0) == SettingsChange("notes_enabled", False) and s.state.notes_enabled is True

def test_wall_clock_jump_and_bad_dt():               # Review Focus 4
    s = ctl(); s.frame(100.0, datetime(2026, 1, 1, 9, 0), None, 0, False)
    s.nav(+1, 100.0)
    s.frame(99.0, datetime(2026, 12, 12, 21, 0), None, 0, False)    # monotonic이 뒤로 감
    s.frame(5000.0, datetime(2026, 12, 12, 21, 0), None, 0, False)  # 크게 앞으로
    assert s.last_dt <= 0.1 and s.state.page == 1

def test_smoothing_runs_per_frame_dt():
    a, b = ctl(), ctl(); f = vf(0.0)
    for k in range(30): a.frame(k / 30, WALL, f, 0, False)
    for k in range(60): b.frame(k / 60, WALL, f, 0, False)
    np.testing.assert_allclose(a.bars_level, b.bars_level, atol=0.02)
```

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_screen.py -q` / Expected: ImportError

- [ ] **Step 3: 구현** — 규칙:
  - `dt = clamp(now − last, 0, 0.1)`. 애니메이션 시간은 dt를 쌓아서 쓰고 `now`를 직접 빼지 않는다. 벽시계는 표시에만 쓴다.
  - 슬라이드: `p = 진행/SLIDE_S`, `e = 1−(1−p)³`, `offset = round(e·160)`. +1이면 `compose_h(dst, old, new, offset)`, −1이면 `compose_h(dst, new, old, 160−offset)`.
  - 자동 전환(`state.auto_page`가 켜져 있을 때만): 페이지 0에서 유성음이 AUTO_ON_S 이상 이어지고 수동 넘김 후 MANUAL_HOLD_S가 지났으면 +1로 넘기고 "자동으로 들어옴" 표시. 그렇게 들어온 페이지 1에서 무음이 AUTO_OFF_S 이어지면 −1로 시계로. 다른 페이지에서는 자동 전환하지 않는다.
  - 막대: 대상 = `analysis.bands`(없으면 0), `dsp.smooth(target, bars_level, dt)`, 피크 = max(막대, 피크 − PEAK_FALL·dt), 매직아이 = 같은 smooth를 `overall`에 1칸짜리로.
  - 토스트 y: 들어올 때 −30 → 4(ease-out cubic), 유지, 나갈 때 4 → −30.
  - 테마 크로스페이드: 이전 테마로 그린 프레임과 새 테마 프레임을 `alpha = round(p·255)`로 `crossfade`.
  - 조작 모드면 `render_badge`.

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_screen.py -q` / Expected: 모두 통과

- [ ] **Step 5: 프레임 시간 확인** — C 코어로 넘김 중인 프레임 300개를 그리는 시간을 재는 한 줄 스크립트를 실행한다. Expected: 클라우드에서 평균 4ms 미만(Pi에서는 8ms 미만이 목표이므로 Pi 점검 때 다시 잰다).

- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: screen controller with motion"`

---

### Task 9: ST7735S 드라이버

**Files:** Create `soundclock/hw/__init__.py`, `soundclock/hw/st7735.py` / Test `tests/test_st7735.py`

**Interfaces:**
- Consumes: `LcdConfig`, `Core`
- Produces:
  - 프로토콜 `SpiBus.write(data: bytes) -> None`, `Pins.dc(v: bool)`, `.rst(v: bool)`, `.bl(v: bool)`
  - `ST7735S(spi: SpiBus, pins: Pins, cfg: LcdConfig, sleep=time.sleep)`, `W=160`, `H=128`, `.init() -> None`, `.show(frame_be: bytes) -> None`(길이가 40960이 아니면 `ValueError`), `.backlight(on: bool) -> None`
  - `test_pattern_fb(core) -> np.ndarray` (흰·노·청록·초·자홍·빨·파·검 세로 막대 8개(20px씩) → 1px 흰 테두리 → (1,1)부터 4×4 빨간 표시, 이 순서로 그림)
  - `open_display(cfg: LcdConfig, core: Core) -> ST7735S` (실제 하드웨어: C 코어면 `lc_spi_*`, 아니면 `spidev.SpiDev.writebytes2`. 핀은 gpiozero `DigitalOutputDevice`)

- [ ] **Step 1: 실패하는 테스트 작성** (`FakeSpi`는 `(dc, bytes)` 기록, `FakePins`는 핀 변화 기록)

```python
def cmds(log): return [b[0] for dc, b in log if dc is False]

def test_init_sequence_order_and_values():
    log = []; d = ST7735S(FakeSpi(log), FakePins(log), LcdConfig(), sleep=lambda s: None); d.init()
    assert cmds(log)[:3] == [0x01, 0x11, 0xB1] and cmds(log)[-2:] == [0x13, 0x29]
    assert data_after(log, 0x36) == b"\xA0" and data_after(log, 0x3A) == b"\x05" and 0x20 in cmds(log)

@pytest.mark.parametrize("rot,bgr,inv,mad,invcmd", [(0, False, False, 0xA0, 0x20), (180, True, True, 0x68, 0x21)])
def test_madctl_and_invert(rot, bgr, inv, mad, invcmd):
    log = []; ST7735S(FakeSpi(log), FakePins(log), LcdConfig(rotation=rot, bgr=bgr, invert=inv), sleep=lambda s: None).init()
    assert data_after(log, 0x36) == bytes([mad]) and invcmd in cmds(log)

def test_show_window_offsets_and_data():
    log = []; d = ST7735S(FakeSpi(log), FakePins(log), LcdConfig(x_offset=1, y_offset=2), sleep=lambda s: None)
    d.show(bytes(40960))
    assert data_after(log, 0x2A) == bytes([0, 1, 0, 160]) and data_after(log, 0x2B) == bytes([0, 2, 0, 129])
    dc, data = log[-1]; assert dc is True and len(data) == 40960 and cmds(log)[-1] == 0x2C
    with pytest.raises(ValueError): d.show(b"\x00")

def test_pattern_has_red_corner():
    fb = test_pattern_fb(load_core("numpy")); assert fb[1, 1] == rgb565(255, 0, 0) and fb[0, 80] == 0xFFFF
```
(`data_after(log, cmd)`는 그 명령 바로 다음의 DC=high 데이터를 돌려주는 도우미.)

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_st7735.py -q` / Expected: ImportError

- [ ] **Step 3: 구현** — 초기화 순서(명령, 데이터, 대기 ms): `01`—150, `11`—120, `B1 01 2C 2D`, `B2 01 2C 2D`, `B3 01 2C 2D 01 2C 2D`, `B4 07`, `C0 A2 02 84`, `C1 C5`, `C2 0A 00`, `C3 8A 2A`, `C4 8A EE`, `C5 0E`, 반전(`20` 또는 `21`), `36 <MADCTL>`, `3A 05`, `E0 02 1C 07 12 37 32 29 2D 29 25 2B 39 00 01 03 10`, `E1 03 1D 07 06 2E 2C 29 2D 2E 2E 37 3F 00 00 02 10`, `13`—10, `29`—100. 시작 전 RST low 10ms → high 120ms. MADCTL = (rotation 0 → `0xA0`, 180 → `0x60`) | (bgr면 `0x08`). `show`: `2A [x0>>8, x0&FF, x1>>8, x1&FF]`(x0 = x_offset, x1 = 159 + x_offset), `2B` 같은 방식(y: 0~127 + y_offset), `2C`, 그다음 DC high로 데이터. 명령은 DC low, 명령 데이터는 DC high로 보낸다.

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_st7735.py -q` / Expected: 모두 통과

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: ST7735S driver"`

---

### Task 10: 소리 입력 (parec)

**Files:** Create `soundclock/hw/audio.py` / Test `tests/test_audio.py`, `tests/fixtures/pactl_sources.json`

**Interfaces:**
- Consumes: `RingBuffer`
- Produces:
  - `@dataclass(frozen=True) SourceInfo(name: str, description: str, is_monitor: bool)`
  - `parse_pactl_json(text: str) -> list[SourceInfo]` (`pactl --format=json list sources`의 `name`, `description`, `monitor_of_sink`(없거나 null이면 이름이 `.monitor`로 끝나는지로 판단))
  - `pick_device(sources: list[SourceInfo], mode: str, mic_match: str) -> str`
  - `parec_argv(device: str) -> list[str]` = `["parec", f"--device={device}", "--format=float32le", "--rate=48000", "--channels=1", "--raw", "--latency-msec=20"]`
  - `bytes_to_samples(chunk: bytes, carry: bytes) -> tuple[np.ndarray, bytes]`
  - `BACKOFF = (1.0, 2.0, 5.0)`, `MISSING_AFTER_S = 3.0`
  - `AudioSource(buf, get_mode: Callable[[], tuple[str, str]], spawn=subprocess.Popen, list_sources: Callable[[], list[SourceInfo]] = ..., clock=time.monotonic, sleep=time.sleep)` — `threading.Thread`. `get_mode()`는 `(source, mic_match)`를 돌려준다. 속성 `last_audio_at: float`, `status: str`("ok", "connecting", "missing"), `backoff_index: int`, 메서드 `.stop()`, `.restart()`, 그리고 `.step() -> None`(한 번의 읽기/재연결 판단. `run`은 이것을 반복할 뿐)
  - `list_inputs_text() -> str` (`--list-inputs` 출력용)

- [ ] **Step 1: 실패하는 테스트 작성** (픽스처: 웹캠 "HD Web Camera Analog Stereo", 캡처기 "USB Video Analog Stereo", 출력 모니터 1개)

```python
def test_pick_device():
    src = parse_pactl_json(FIX.read_text())
    webcam = next(s for s in src if "Camera" in s.description).name
    assert pick_device(src, "mic", "") == webcam
    assert pick_device(src, "mic", "usb video") == next(s for s in src if "USB Video" in s.description).name
    assert pick_device(src, "desktop", "") == "@DEFAULT_MONITOR@"
    assert pick_device([], "mic", "") == "@DEFAULT_SOURCE@"

def test_parec_argv_exact():
    assert parec_argv("x") == ["parec", "--device=x", "--format=float32le", "--rate=48000",
                               "--channels=1", "--raw", "--latency-msec=20"]

def test_bytes_to_samples_carries_partial():
    raw = np.arange(5, dtype="<f4").tobytes()
    a, carry = bytes_to_samples(raw[:7], b""); b, carry2 = bytes_to_samples(raw[7:], carry)
    assert a.tolist() == [0.0] and b.tolist() == [1, 2, 3, 4] and carry2 == b""

def test_source_lost_and_recovered():                  # Review Focus 1
    clock = FakeClock(); procs = ScriptedSpawn([DeadProc(), DeadProc(), DeadProc(), LiveProc(seconds=2)])
    src = AudioSource(RingBuffer(8192), lambda: ("mic", ""), spawn=procs, list_sources=lambda: [],
                      clock=clock, sleep=clock.advance)
    for _ in range(3): src.step()                      # 첫 연결은 바로, 실패 뒤에만 기다림
    assert clock.sleeps == [1.0, 2.0] and src.status == "missing"
    src.step()
    assert clock.sleeps == [1.0, 2.0, 5.0] and src.status == "ok"
    assert src.last_audio_at == clock.now and src.backoff_index == 0
```
(`FakeClock`(`now`, `advance(s)`가 `sleeps`에 기록), `ScriptedSpawn`(호출마다 다음 가짜 프로세스를 돌려줌), `DeadProc`(stdout이 바로 EOF), `LiveProc`(float32 데이터를 내놓음)은 테스트 파일 안의 도우미.)

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_audio.py -q` / Expected: ImportError

- [ ] **Step 3: 구현** — `pick_device("mic")`: `mic_match`가 있으면 모니터가 아닌 소스 중 이름이나 설명에 (대소문자 무시) 포함된 첫 번째. 없으면 설명에 "camera", "webcam", "web cam"이 들어간 첫 번째, 그것도 없으면 `@DEFAULT_SOURCE@`. `step()`: 프로세스가 없으면, 앞선 실패가 있었을 때만 `BACKOFF[min(backoff_index − 1, 2)]`만큼 sleep한 뒤 `get_mode()`와 `list_sources()`로 장치를 골라 spawn. stdout을 읽어 샘플이 나오면 버퍼에 쓰고 `last_audio_at = clock()`, `status="ok"`, `backoff_index = 0`. EOF면 프로세스를 정리하고 `backoff_index += 1`. step 끝에서 `clock() − last_audio_at ≥ MISSING_AFTER_S`면 `status="missing"`(`last_audio_at`의 시작값은 생성 시각). `restart()`는 프로세스를 끝내 다음 step에서 새 모드로 다시 연다(백오프 없이).

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_audio.py -q` / Expected: 모두 통과

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: parec audio source with reconnect"`

---

### Task 11: 키 라우팅 + 키보드/가상 키보드

**Files:** Create `soundclock/keyroute.py`, `soundclock/hw/keyboard.py` / Test `tests/test_keyroute.py`, `tests/test_keyboard.py`

**Interfaces:**
- Produces (`keyroute.py`, 순수):
  - `@dataclass(frozen=True) KeyEvent(code: str, value: int, t: float)` (value 0 뗌, 1 누름, 2 반복)
  - `class Act(Enum): PASS, CONSUME, FORWARD`, `@dataclass(frozen=True) Route(act: Act, command: str | None = None)` (command ∈ "toggle", "left", "right", "up", "down", "enter", "exit")
  - `KeyRouter(toggle_keys: tuple[str, ...], timeout_s=60.0)`, 속성 `lcd_mode: bool`, `.handle(ev) -> Route`, `.tick(now) -> str | None`("exit"), `.set_mode(on: bool, now: float) -> list[str]`(끌 때 가상 키보드에서 떼야 할 키 목록)
- Produces (`hw/keyboard.py`):
  - `VIRTUAL_NAME = "soundclock-virtual"`
  - `VirtualKeyboard(uinput_factory=evdev.UInput)`: `.tap(key: str, hold_s=0.03)`("F13" 같은 이름), `.emit(code: str, value: int)`, `.release(codes: list[str])`. 모든 메서드는 `threading.Lock`으로 보호.
  - `find_keyboards(list_devices=evdev.list_devices, open_device=evdev.InputDevice) -> list` (`KEY_A`가 있고 `KEY_SCROLLLOCK`나 `KEY_PAUSE`가 있으며 이름이 `VIRTUAL_NAME`이 아닌 장치)
  - `KeyboardManager(router, vk, on_command: Callable[[str], None], finder=find_keyboards, clock=time.monotonic)` — `threading.Thread`. 속성 `.router`, `.devices: list`, 메서드 `.poll_once(timeout: float) -> None`(테스트용), `.rescan() -> None`, `.on_mode(on: bool) -> None`(router 모드 전환 + 모든 장치 grab/ungrab + `LED_SCROLLL` + 끌 때 `vk.release(...)`), `.stop() -> None`(모든 grab 해제, LED 끔)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
T = ("KEY_SCROLLLOCK", "KEY_PAUSE")
def test_passive_mode_passes_everything_and_toggle_enters():
    r = KeyRouter(T)
    assert r.handle(KeyEvent("KEY_LEFT", 1, 0)) == Route(Act.PASS)
    assert r.handle(KeyEvent("KEY_SCROLLLOCK", 1, 0)) == Route(Act.PASS, "toggle")

def test_lcd_mode_routing():
    r = KeyRouter(T); r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_LEFT", 1, 1)) == Route(Act.CONSUME, "left")
    assert r.handle(KeyEvent("KEY_LEFT", 2, 1)) == Route(Act.CONSUME)
    assert r.handle(KeyEvent("KEY_ENTER", 1, 1)) == Route(Act.CONSUME, "enter")
    assert r.handle(KeyEvent("KEY_ESC", 1, 1)) == Route(Act.CONSUME, "exit")
    assert r.handle(KeyEvent("KEY_A", 1, 1)) == Route(Act.FORWARD)
    assert r.handle(KeyEvent("KEY_PAUSE", 1, 1)) == Route(Act.CONSUME, "toggle")

def test_keys_held_across_mode_switch():
    r = KeyRouter(T)
    r.handle(KeyEvent("KEY_RIGHT", 1, 0))                       # 모드 전에 누름
    r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_RIGHT", 0, 0.1)) == Route(Act.FORWARD)   # 뗌은 앱에 보내야 함
    r.handle(KeyEvent("KEY_LEFTSHIFT", 1, 0.2))                 # 모드 중 FORWARD로 누름
    assert r.set_mode(False, 0.3) == ["KEY_LEFTSHIFT"]          # 끌 때 가상 키보드에서 뗌

def test_timeout_exit():
    r = KeyRouter(T, timeout_s=60); r.set_mode(True, 0)
    r.handle(KeyEvent("KEY_LEFT", 1, 30))
    assert r.tick(89) is None and r.tick(90.1) == "exit"
```
`tests/test_keyboard.py` (가짜 장치: `name`, `capabilities()`, `read()`, `grab()`, `ungrab()`, `set_led()` 기록, `fileno()`):
```python
def test_device_removed_while_grabbed():               # Review Focus 2
    dev = FakeDev("kbd"); mgr = manager_with([dev]); mgr.rescan()
    mgr.on_mode(True); assert dev.grabbed
    dev.fail_next_read(OSError(errno.ENODEV, "gone"))
    mgr.poll_once(0); assert dev not in mgr.devices and mgr.router.lcd_mode is True

def test_new_device_grabbed_in_lcd_mode():
    a, b = FakeDev("a"), FakeDev("b"); found = [a]; mgr = manager_with(found); mgr.rescan(); mgr.on_mode(True)
    found.append(b); mgr.rescan(); assert b.grabbed and b.leds == {"LED_SCROLLL": True}

def test_virtual_device_is_ignored_and_stop_ungrabs():
    v = FakeDev(VIRTUAL_NAME); k = FakeDev("kbd"); mgr = manager_with([v, k]); mgr.rescan()
    assert mgr.devices == [k]; mgr.on_mode(True); mgr.stop(); assert not k.grabbed and k.leds["LED_SCROLLL"] is False
```
(`manager_with(found)`는 `KeyboardManager(KeyRouter(T), FakeVK(), on_command=[].append, finder=lambda: list(found))`를 만드는 도우미.)

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_keyroute.py tests/test_keyboard.py -q` / Expected: ImportError

- [ ] **Step 3: 구현** — 라우터 규칙: 비조작 모드에서는 모든 이벤트가 PASS이고, 토글 키 누름(1)에만 command "toggle". 눌린 키 집합을 계속 추적한다. 조작 모드에서: 토글 키는 누름이면 CONSUME+"toggle", 그 외 CONSUME. 방향키(`KEY_LEFT/RIGHT/UP/DOWN`) 누름은 CONSUME+방향, 반복·뗌은 CONSUME. 단, **모드에 들어오기 전부터 눌려 있던 키의 뗌은 FORWARD**. `KEY_ENTER`/`KEY_KPENTER` 누름은 "enter", `KEY_ESC` 누름은 "exit"(둘 다 CONSUME). 나머지는 FORWARD이고, FORWARD로 누른 키를 기록해 `set_mode(False)`가 반환한다. LCD 명령이 나올 때마다 타이머를 갱신한다. 매니저: `select`로 모든 장치 fd를 기다리고, 이벤트를 `KeyEvent`로 바꿔 라우팅한다. FORWARD면 `vk.emit`, command면 `on_command`(그중 "toggle"과 "exit"는 매니저가 먼저 `on_mode`를 처리). `OSError`(ENODEV 등)는 장치를 목록에서 빼고 넘어간다. 2초마다 `rescan`. `poll_once`마다 `router.tick`. SIGTERM은 App이 처리해 `stop()`을 부른다.

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest tests/test_keyroute.py tests/test_keyboard.py -q` / Expected: 모두 통과

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: key routing, keyboard grab, virtual keyboard"`

---

### Task 12: 한국어 알림 카드 (시안 A)

**Files:** Create `soundclock/desktop/__init__.py`, `soundclock/desktop/copy.py`, `soundclock/desktop/anim.py`, `soundclock/desktop/cardpaint.py`, `soundclock/desktop/notify.py` / Test `tests/test_copy.py`, `tests/test_cardpaint.py`, `tests/test_notify.py`

**Interfaces:**
- Produces (`copy.py` — 아래 문자열을 그대로):
```python
LCD_MODE_ON  = ("LCD 조작 모드", "방향키가 LCD로 가요 · 같은 키를 다시 누르면 꺼져요")
LCD_MODE_OFF = ("LCD 조작 모드 끝", "방향키가 다시 평소대로 동작해요")
MIC_MISSING  = ("마이크를 찾을 수 없어요", "웹캠이 꽂혀 있는지 확인해 주세요")
NOTES_OFF    = ("소리 명령 꺼짐", "설정 화면에서 다시 켤 수 있어요")
def note_trigger(solfege, key, note_name, hz, ran_prog: str | None) -> tuple[str, str]
    # ("도 감지 · F13", "C6 · 1046Hz를 0.5초 유지했어요") / ran_prog가 있으면 본문 "chromium 실행했어요"
def run_failed(solfege, key) -> tuple[str, str]   # ("명령을 실행하지 못했어요", "도(F13)에 연결한 명령을 확인해 주세요")
def lcd_trigger(note_name, key) -> tuple[str, str]   # ("C6 감지", "F13 실행")
def lcd_setting(label, value) -> tuple[str, str]      # ("소리 명령", "꺼짐")
ALL_STATIC = (LCD_MODE_ON, LCD_MODE_OFF, MIC_MISSING, NOTES_OFF)
```
- Produces (`anim.py`, 순수): `ENTER_S=0.36, SHOW_S=4.0, EXIT_S=0.24, PUSH_S=0.22, MAX_CARDS=3, MARGIN=12, GAP=8, CARD_W=320, CARD_H=76`, `ease_out_cubic(p)`, `ease_in_cubic(p)`, `CardTimeline(shown_at)`: `.pause(now)`, `.resume(now)`, `.dismiss(now)`, `.x_offset(now) -> float`(0이면 제자리, `CARD_W+MARGIN`이면 화면 밖), `.opacity(now) -> float`, `.progress(now) -> float`(1→0), `.done(now) -> bool`, `stack_tops(n: int) -> list[int]`(위에서부터 카드 y: `MARGIN + i·(CARD_H+GAP)`)
- Produces (`cardpaint.py`): `paint_card(cr, title, body, progress, dark: bool, family="Noto Sans CJK KR") -> None`(원점에서 320×76), `render_card_png(path, title, body, progress, dark) -> None`
- Produces (`notify.py`): 프로토콜 `Notifier.show(title: str, body: str) -> None`(아무 스레드에서나 호출 가능), `HeadlessNotifier`, `GtkNotifier`, `create_notifier(env=os.environ, import_gtk=_import_gtk) -> Notifier`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_copy_rules():
    assert note_trigger("도", "F13", "C6", 1046.5, None) == ("도 감지 · F13", "C6 · 1046Hz를 0.5초 유지했어요")
    assert note_trigger("도", "F13", "C6", 1046.5, "chromium")[1] == "chromium 실행했어요"
    assert run_failed("도", "F13") == ("명령을 실행하지 못했어요", "도(F13)에 연결한 명령을 확인해 주세요")
    texts = [s for pair in ALL_STATIC for s in pair] + list(note_trigger("레", "F14", "D5", 587.3, None))
    assert not any("!" in s or "성공적으로" in s for s in texts)

def test_timeline():
    tl = CardTimeline(0.0)
    assert tl.x_offset(0.0) == CARD_W + MARGIN and tl.opacity(0.0) == 0
    assert tl.x_offset(0.36) == 0 and tl.opacity(0.36) == 1
    assert abs(tl.progress(0.36 + 2.0) - 0.5) < 1e-9
    tl.pause(1.0); tl.resume(3.0); assert abs(tl.progress(3.0) - tl.progress(1.0)) < 1e-9   # 멈춘 동안 그대로
    assert not tl.done(0.36 + 4.0 + 2.0) and tl.done(0.36 + 4.0 + 2.0 + 0.24 + 0.01)
    tl2 = CardTimeline(0.0); tl2.dismiss(1.0); assert tl2.done(1.25)
    assert stack_tops(3) == [12, 96, 180]

def test_card_png(tmp_path):
    p = tmp_path / "c.png"; render_card_png(p, "도 감지 · F13", "C6 · 1046Hz를 0.5초 유지했어요", 0.5, dark=False)
    im = Image.open(p); assert im.size == (320, 76)
    assert im.getpixel((28, 28))[3] == 255 and im.getpixel((0, 0))[3] < 255         # 모서리는 둥글게 투명
    assert any(im.getpixel((x, 73))[2] > 150 for x in range(0, 150))                 # 진행 막대(강조 파랑)

def test_create_notifier_fallbacks():                    # Review Focus 5
    assert isinstance(create_notifier(env={}), HeadlessNotifier)
    def broken(): raise ImportError("no gi")
    assert isinstance(create_notifier(env={"WAYLAND_DISPLAY": "wayland-0"}, import_gtk=broken), HeadlessNotifier)
```

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_copy.py tests/test_cardpaint.py tests/test_notify.py -q` / Expected: ImportError

- [ ] **Step 3: `copy.py`, `anim.py`, `cardpaint.py` 구현** — 카드 색: 밝음 = 배경 #FFFFFF, 테두리 rgba(0,0,0,0.18), 제목 #1F1F1F, 본문 #5E5E5E, 강조 #378ADD, 아이콘 배경 = 강조 14% 투명도. 어두움 = 배경 #1F1F1F, 테두리 rgba(255,255,255,0.18), 제목 #EDEDED, 본문 #A3A3A3, 강조 #85B7EB. 배치: 안쪽 여백 12, 아이콘 원 지름 32를 (12,12)에, 그 안에 강조색 사인파 선(1.5px, 한 주기 반). 글자 x = 54, 제목 13px(굵기 500), 본문 12px, 최대 폭 254, 본문은 최대 2줄 + 말줄임(Pango, 단어 단위 줄바꿈). 진행 막대 y = 73, 높이 3, 폭 = 320·progress. 전체를 반지름 12 둥근 사각형으로 자른다. `x_offset`은 들어올 때 `(1−ease_out(p))·(CARD_W+MARGIN)`, 나갈 때 `ease_in(p)·(CARD_W+MARGIN)`. 4.0초가 다 차거나 `dismiss`하면 나가기 시작한다.

- [ ] **Step 4: `notify.py` 구현** — `create_notifier`: `WAYLAND_DISPLAY`와 `DISPLAY`가 둘 다 없으면 Headless. `import_gtk()` 실패면 경고 + Headless. Wayland에서 `GtkLayerShell` typelib이 없으면 경고 후 일반 창 모드. `GtkNotifier.show`는 `GLib.idle_add`로 메인 스레드에 넘긴다. 카드 하나당 창 하나: RGBA visual, app_paintable, `draw` 신호에서 `paint_card` + 전체 투명도. layer-shell이면 `init_for_window`, 레이어 OVERLAY, TOP·RIGHT 고정, 여백 top = `stack_tops`의 값 + 0, right = 12, 키보드 모드 NONE, exclusive zone 0. 매 프레임(`add_tick_callback`) 오른쪽 여백 = 12 − x_offset(layer-shell) 또는 `move()`(X11)로 위치를 맞추고, 새 카드는 맨 위, 기존 카드는 0.22초 동안 아래로 밀린다(ease-out). 4장째가 오면 가장 오래된 카드에 `dismiss`. enter/leave 신호로 `pause/resume`, 클릭이면 `dismiss`. 어두운 테마 = `Gtk.Settings.get_default()`의 `gtk-application-prefer-dark-theme` 또는 테마 이름에 "dark" 포함.

- [ ] **Step 5: 통과 확인** — Run: `python3 -m pytest tests/test_copy.py tests/test_cardpaint.py tests/test_notify.py -q` / Expected: 모두 통과. `render_card_png`로 밝음/어두움 두 장을 만들어 시안 A와 비교한다.

- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: Korean notification card A"`

---

### Task 13: 앱 조립, 명령 실행, CLI, 시뮬레이션

**Files:** Create `soundclock/actions.py`, `soundclock/app.py`, `soundclock/sim.py`, `soundclock/__main__.py` / Test `tests/test_actions.py`, `tests/test_app.py`, `tests/test_sim.py`

**Interfaces:**
- Consumes: 앞 Task의 모든 Produces
- Produces:
  - `run_detached(argv: list[str]) -> bool` (`Popen(argv, start_new_session=True, stdin/stdout/stderr=DEVNULL)`, `OSError`면 False)
  - `App(cfg, state, state_path, *, display, audio, keyboard, vk, notifier, core, fonts, clock=time.monotonic, wall=datetime.now)`:
    속성 `.cfg`, `.state`, `.state_path`, `.screen: ScreenController`, `.lcd_mode: bool`, 메서드 `.handle_trigger(t: Trigger) -> None`, `.handle_lcd_command(cmd: str, now: float) -> None`, `.apply_setting(ch: SettingsChange) -> None`, `.on_mic_status(status: str) -> None`, 속성 `.notes_enabled -> bool`(= `state.notes_enabled and state.source == "mic"`), `.start() -> None`, `.stop() -> None`. 테스트에서는 스레드 없이 이 메서드들을 직접 부르고, 그때 화면 호출은 `screen`에 바로 적용된다(`start()` 뒤에만 LCD 스레드 대기열을 거침).
  - `run_sim(out_dir: Path, seconds=8.0, fps=10, core: Core | None = None) -> list[Trigger]`
  - CLI: `python3 -m soundclock [--config PATH] [--sim DIR [--seconds N]] [--list-inputs] [--test-pattern] [--no-lcd] [--no-desktop] [--verbose]`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_run_detached():
    assert run_detached(["true"]) is True and run_detached(["/nonexistent/x"]) is False

def test_trigger_flow_with_run_and_failure(tmp_path):
    app, f = make_app(tmp_path, run={"C": ["true"], "D": ["/nonexistent/x"]})
    app.handle_trigger(Trigger("C", "F13", "C6", 1046.5, "도"))
    assert f.vk.taps == ["F13"] and f.notifier.shown[-1] == ("도 감지 · F13", "true 실행했어요")
    assert f.screen_toasts[-1] == ("C6 감지", "F13 실행")
    app.handle_trigger(Trigger("D", "F14", "D5", 587.3, "레"))
    assert f.notifier.shown[-1] == ("명령을 실행하지 못했어요", "레(F14)에 연결한 명령을 확인해 주세요")

def test_settings_apply_persist_and_side_effects(tmp_path):
    app, f = make_app(tmp_path)
    app.apply_setting(SettingsChange("source", "desktop"))
    assert f.audio.restarts == 1 and app.notes_enabled is False and load_state(app.state_path, app.cfg).source == "desktop"
    app.apply_setting(SettingsChange("backlight", False)); assert f.display.backlight_calls[-1] is False
    app.apply_setting(SettingsChange("notes_enabled", False)); assert f.notifier.shown[-1] == NOTES_OFF

def test_lcd_mode_and_mic_notifications(tmp_path):
    app, f = make_app(tmp_path)
    app.handle_lcd_command("toggle", 0.0); assert f.notifier.shown[-1] == LCD_MODE_ON
    app.handle_lcd_command("exit", 1.0);   assert f.notifier.shown[-1] == LCD_MODE_OFF
    app.on_mic_status("missing"); app.on_mic_status("missing"); app.on_mic_status("ok"); app.on_mic_status("missing")
    assert f.notifier.shown.count(MIC_MISSING) == 2              # 끊길 때마다 한 번씩

def test_sim_end_to_end(tmp_path):
    trig = run_sim(tmp_path, seconds=8.0, fps=10)
    assert [(t.key, t.solfege) for t in trig] == [("F13", "도")]
    assert len(list(tmp_path.glob("frame_*.png"))) >= 80 and (tmp_path / "sheet.png").exists()
```
(`make_app(tmp_path, run=None)`은 가짜 display/audio/keyboard/vk/notifier와 numpy 코어로 `App`을 만들고, `f.screen_toasts`로 화면 토스트 대기열을 보여주는 도우미.)

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_actions.py tests/test_app.py tests/test_sim.py -q` / Expected: ImportError

- [ ] **Step 3: 구현**
  - `App.start()`: 오디오 스레드, 분석 스레드(`RingBuffer.total_written`이 HOP만큼 늘 때까지 최대 30ms 기다림 → `Analyzer.process` → `NoteCommandTracker.update(…, enabled=self.notes_enabled)` → Trigger면 `handle_trigger` → 최신 `AnalysisFrame` 교체 → `audio.status`가 바뀌었으면 `on_mic_status`), LCD 스레드(fps 주기, C 코어가 아니면 상한 30. 키 명령 대기열을 먼저 비우고 `screen.frame(..., mic_missing = audio.status == "missing")` → `core.pack_be` → `display.show`), 키보드 스레드를 시작한다. `ScreenController` 호출은 전부 LCD 스레드에서 하고, 다른 스레드는 대기열에 넣는다. 키보드 매니저의 `on_command`가 "toggle", "exit"(시간 초과 포함)를 보내면 App은 `lcd_mode`를 맞추고 화면 배지와 알림을 처리한다(grab은 매니저가 이미 처리함).
  - `handle_trigger`: `vk.tap(key)` → `cfg.notes.run`에 그 글자가 있으면 `run_detached` → 결과에 따라 `note_trigger`(ran_prog = argv[0]의 basename) 또는 `run_failed`를 알림 → `lcd_trigger`를 화면 토스트로.
  - `handle_lcd_command`: "toggle"(켜기/끄기)·"exit" → `screen.set_lcd_mode` + 알림 ON/OFF. "left/right" → `nav(∓1/±1)`, "up/down" → `up_down` → 결과를 `apply_setting`, "enter" → `enter` → `apply_setting` + `lcd_setting` 토스트.
  - `apply_setting`: state 갱신(theme 포함) → `save_state` → source면 `audio.restart()`, backlight면 `display.backlight`, notes_enabled False면 `NOTES_OFF` 알림.
  - `stop()`: 키보드 `stop()`(grab 해제), 오디오 정지, 화면을 검게 보내고 백라이트 끔.
  - `__main__`: SIGINT/SIGTERM → `app.stop()`. 알리미가 GTK면 `GLib.MainLoop().run()`, 아니면 `signal.pause()` 반복. `--no-lcd`면 가짜 display(아무것도 안 함), `--no-desktop`이면 Headless. 시작 시 `load_config` 경고를 stderr로 출력.
  - `run_sim`: 스레드 없이 결정적으로 돈다. 합성 소리: 0~1초 무음, 1~4초 C6(1046.5Hz, 5Hz 비브라토 ±15 cent, 진폭 0.4), 4~5초 무음, 5~6초 440→880Hz 미끄러짐, 6~8초 무음. 키 스크립트: 6.0초 "toggle", 6.2초 "right", 6.6초 "right", 7.0초 "up". 프레임마다 3배 확대 PNG(`frame_0001.png`…)와 마지막에 12열 축소 모아보기 `sheet.png`.

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest -q` / Expected: 전체 통과

- [ ] **Step 5: 시뮬레이션 눈으로 보기** — Run: `python3 -m soundclock --sim /tmp/sim --seconds 8` / Expected: `/tmp/sim/sheet.png`에서 시계 → 주파수(C6 도, 진행 막대) → F13 토스트 → 미끄러짐 → 조작 배지 → 스펙트럼 → 매직아이 → 테마 변경이 보인다.

- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: app wiring, CLI, simulation"`

---

### Task 14: 설치 스크립트, 자동 실행, README, Pi로 전달

**Files:** Create `install.sh`, `uninstall.sh`, `autostart/soundclock.desktop`, `README.md` / Test `tests/test_scripts.py`

**Interfaces:**
- Consumes: CLI(Task 13), `lcdcore/Makefile`(Task 6)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_scripts_are_valid_and_safe():
    for s in ("install.sh", "uninstall.sh"):
        subprocess.run(["bash", "-n", s], check=True)
        if shutil.which("shellcheck"): subprocess.run(["shellcheck", s], check=True)
        assert "cmdline.txt" not in Path(s).read_text()
    text = Path("install.sh").read_text()
    for pkg in ("python3-numpy", "python3-pil", "python3-spidev", "python3-evdev", "python3-gi",
                "gir1.2-gtk-3.0", "gir1.2-gtklayershell-0.1", "python3-gpiozero", "python3-lgpio",
                "fonts-noto-cjk", "pulseaudio-utils", "build-essential", "python3-cairo", "python3-gi-cairo"):
        assert pkg in text
    assert "raspi-config nonint do_spi 0" in text and 'KERNEL=="uinput", GROUP="input", MODE="0660"' in text

def test_autostart_entry():
    d = Path("autostart/soundclock.desktop").read_text()
    assert "Exec=" in d and "python3 -m soundclock" in d and "Type=Application" in d
```

- [ ] **Step 2: 실패 확인** — Run: `python3 -m pytest tests/test_scripts.py -q` / Expected: FAIL (파일 없음)

- [ ] **Step 3: 구현**
  - `install.sh`(`set -euo pipefail`, 여러 번 실행해도 안전): apt 설치(위 테스트의 목록. 설계 문서 목록에 `python3-cairo`, `python3-gi-cairo`를 더했다 — 카드를 Cairo로 그리는 데 필요하다) → `sudo raspi-config nonint do_spi 0` → udev 규칙 `/etc/udev/rules.d/99-soundclock-uinput.rules` + `/etc/modules-load.d/soundclock.conf`(`uinput`) + `udevadm control --reload && udevadm trigger` + `modprobe uinput` → `sudo usermod -aG input,spi,gpio,audio "$USER"` → `make -C lcdcore` → `~/.config/autostart/soundclock.desktop` 설치(Exec에 저장소 절대경로 `cd <repo> && python3 -m soundclock`) → `~/.config/labwc/autostart`가 있고 XDG 자동 실행이 꺼진 환경이면 한 줄 추가(중복 검사) → "다시 로그인하거나 재부팅해 주세요" 안내.
  - `uninstall.sh`: udev 규칙, modules-load 파일, 자동 실행 항목, labwc autostart의 해당 줄만 지운다. apt 패키지와 그룹은 그대로 두고 그 사실을 안내한다.
  - `README.md`(한국어): 무엇인지, 배선 표(VCC 3.3V, GND, SCL→GPIO11, SDA→GPIO10, CS→GPIO8, DC→GPIO24, RST→GPIO25, BL→GPIO18), 설치(`bash install.sh`), 키(Scroll Lock/Pause, ←→, ↑↓, Enter, Esc), 음 명령 표(도 F13 … 시 F19, "실제 키 이름(wev)" 열은 Pi 점검 후 채움), 설정 파일 예시, 문제 해결(`--test-pattern`, `--list-inputs`, SPI 16MHz로 낮추기, F20~F23을 피한 이유).

- [ ] **Step 4: 통과 확인** — Run: `python3 -m pytest -q` / Expected: 전체 통과

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: install, autostart, README"`

- [ ] **Step 6: Pi로 전달** — 사용자에게 Pi에서 `mkdir -p ~/soundclock`을 부탁하고 `device_request_folder_access(["~/soundclock"])`로 접근을 받는다. 저장소 파일(`.git`, `tests/out` 제외)을 `device_commit_files`로 50개씩 나눠 넣는다. 연결이 안 되면 `soundclock.zip`을 보낸다. 시뮬레이션 `sheet.png`도 같이 보낸다.

- [ ] **Step 7: Pi 점검 목록 전달** — 사용자에게: `bash install.sh` → 재로그인 → `python3 -m soundclock --test-pattern`(빨간 표시가 왼쪽 위, 테두리가 다 보이게 `x_offset/y_offset/bgr` 조정) → `--list-inputs`(웹캠 마이크 확인) → 보통 실행 → 휘파람 "도" → `wev`로 F13 이름 확인 → Scroll Lock 모드에서 글자 입력이 되는지 → 알림 카드가 패널 아래에 뜨는지 → `top`으로 CPU 확인. 결과를 받아 README 키 이름 열과 설정 기본값을 고친다.
