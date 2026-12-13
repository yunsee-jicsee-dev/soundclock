# SOUND CLOCK

라즈베리파이 4에 ST7735S 1.8인치 LCD(160×128)를 달아서 쓰는 소리 시계예요.

- **닉시관 시계** · **주파수(Hz)와 계이름** · **스펙트럼** · **매직아이** · **설정**, 다섯 화면을 키보드 방향키로 부드럽게 넘겨요.
- **휘파람이나 노래로 함수키 누르기**: 도·레·미·파·솔·라·시를 0.5초 유지하면 가상 키 F13~F19가 눌려요. 데스크톱 단축키나 `config.toml`의 명령에 연결해서 쓰면 돼요.
- **한국어 알림 카드**: 화면 오른쪽 위에 깔끔한 카드(시안 A)로 알려 줘요.
- **중국어(简体中文)** 화면과 알림도 들어 있어요. 설정 화면의 "언어"에서 바로 바꿀 수 있어요.
- **부드러운 모션**: 켤 때 CRT처럼 열리는 효과, 깊이감 있는 화면 넘김(빛 한 줄 + 그림자), 미끄러지는 설정 선택 막대, 굴러 바뀌는 값, 숨 쉬는 콜론, 스르르 바뀌는 닉시 숫자, 살짝 튕기는 토스트.

## 준비물

- Raspberry Pi 4, Raspberry Pi OS trixie 64-bit (데스크톱 labwc)
- ST7735S 160×128 SPI LCD
- USB 웹캠(마이크 달린 것) 또는 USB 마이크
- Scroll Lock 키나 Pause 키가 있는 키보드

## 배선

GB CAM(`gbcam_pi.py`)과 똑같은 배선이라, 이미 꽂아 둔 LCD를 그대로 쓰면 돼요.

| LCD 핀 | 라즈베리파이 (BCM) | 물리 핀 |
|---|---|---|
| VCC | 3.3V | 1 |
| GND | GND | 6 |
| SCL (SCK) | GPIO11 (SPI0 SCLK) | 23 |
| SDA (MOSI) | GPIO10 (SPI0 MOSI) | 19 |
| CS | GPIO8 (SPI0 CE0) | 24 |
| DC (A0) | GPIO25 | 22 |
| RST | GPIO24 | 18 |
| BL (LED, BLK) | 3.3V (17번 핀) | 17 |

- 백라이트가 3.3V에 바로 연결돼 있어서 끌 수는 없어요. 설정 화면의 "백라이트 꺼짐"은 화면을 검게 만드는 걸로 대신해요. 진짜로 끄고 싶으면 BL을 GPIO18(12번 핀)로 옮기고 `config.toml`에 `pin_bl = 18`을 적으면 돼요.
- SPI 속도도 GB CAM과 같은 24MHz가 기본이에요.
- GB CAM의 셔터 버튼(GPIO23, 16번 핀)은 SOUND CLOCK이 건드리지 않아요.
- 다른 핀에 꽂았다면 `config.toml`의 `[lcd]`에서 번호만 바꾸면 돼요.
- **LCD는 한 프로그램만 쓸 수 있어요.** GB CAM을 자동 실행 서비스로 켜 뒀다면 먼저 끄세요: `sudo systemctl disable --now gbcam` (웹캠 마이크는 GB CAM과 같이 써도 괜찮아요)

## 설치

```bash
cd ~/soundclock
bash install.sh
```

끝나면 **다시 로그인하거나 재부팅**해 주세요. `install.sh`가 하는 일:

1. 필요한 패키지 설치 (numpy, Pillow, spidev, evdev, GTK3, gtk-layer-shell, gpiozero, lgpio, Noto CJK 글꼴, parec 등)
2. `raspi-config`로 SPI 켜기 (부팅 설정은 이것만 바꾸고, `cmdline.txt` 같은 다른 부팅 파일은 건드리지 않아요)
3. 가상 키보드(uinput) 권한 규칙과 모듈 자동 로드
4. 내 계정을 `input`, `spi`, `gpio`, `audio` 그룹에 추가
5. LCD 그리기 모듈(C, `lcdcore/`) 빌드
6. 로그인하면 자동 실행 (`~/.config/autostart/soundclock.desktop`)

여러 번 실행해도 괜찮아요. 지우려면 `bash uninstall.sh` (패키지와 그룹은 그대로 남아요).

## 처음 점검 순서

1. `python3 -m soundclock --test-pattern` — 흰 테두리, 흰→검 세로 막대 8개, **왼쪽 위 빨간 점**이 보이면 맞아요. 테두리가 잘리면 `x_offset`/`y_offset`, 빨강·파랑이 바뀌면 `bgr = true`, 색이 뒤집히면 `invert = true`, 위아래가 뒤집히면 `rotation = 180`.
2. `python3 -m soundclock --list-inputs` — 웹캠 마이크가 "마이크 모드 기본값"으로 잡히는지 확인.
3. 로그인할 때 자동으로 켜진 것을 끄고(`pkill -f 'python3 -m soundclock'`) 터미널에서 `python3 -m soundclock`로 실행해 로그를 보면서, 휘파람으로 "도"를 0.5초. (한 번에 하나만 실행돼요)
4. `wev`를 켜 두고 F13이 어떤 이름으로 들어오는지 확인 (아래 표).
5. Scroll Lock을 누르고 방향키로 화면을 넘겨 보고, 그 상태에서 글자 입력이 평소처럼 되는지 확인.

## 화면

| 화면 | 내용 |
|---|---|
| 시계 | 닉시관 숫자(유령 숫자 포함), 초, 날짜 |
| 주파수 | Hz, 음이름과 계이름, cent 바늘, 유지 진행 막대 |
| 스펙트럼 | 32밴드 막대와 피크 |
| 매직아이 | 음량에 따라 그림자가 좁아지는 진공관 눈 |
| 설정 | 소리 입력(마이크/Pi 소리), 소리 명령, 자동 화면 전환, 백라이트, 언어(한국어/中文) |

소리가 1초 이어지면 시계 → 주파수로 자동 전환되고, 10초 조용하면 시계로 돌아와요. 손으로 넘긴 뒤 30초 동안은 자동 전환을 하지 않아요.

## 키

| 키 | 동작 |
|---|---|
| Scroll Lock 또는 Pause | LCD 조작 모드 켜기/끄기 (Scroll Lock LED가 켜져요) |
| ← → | 화면 넘기기 |
| 1 ~ 9 | 즐겨찾기 바로 가기: 1 시계 · 2 주파수 · 3 스펙트럼 · 4 매직아이 · 5 설정 · 6 알람 · 7 타이머 · 8 핀 목록 · 9 연결 목록 (숫자패드도 돼요. 설정 → 즐겨찾기 고르기에서 바꿔요) |
| ↑ ↓ | 테마 바꾸기 (설정 화면에서는 항목 고르기) |
| Enter | 설정 화면에서 값 바꾸기 |
| Esc | 조작 모드 끝 (60초 동안 아무것도 안 누르면 저절로 끝) |
| Del (숫자패드 Del/. 도) | 지우기: 목록에서는 고른 것, 편집 화면에서는 고치던 것을 바로 지워요 (0 두 번과 같아요) |

조작 모드에서도 방향키·Enter·Esc·숫자·Del 말고 다른 키는 평소대로 입력돼요.

## SOUND CLOCK 2: LCD 메뉴로만 다 하기

홈에서 Enter → 메뉴. 아래 것은 모두 LCD 화면과 방향키·Enter·0으로 만들고 고쳐요. `config.toml`이나 터미널 명령은 없어도 돼요 (있으면 그 항목은 LCD에서 보기만 해요).

| 하고 싶은 것 | 가는 곳 |
|---|---|
| 핀 등록 (전등·LED·릴레이·버튼·부저·서보 등) | GPIO → 핀 목록 → `+ 새 핀`, 고치기는 핀 상세 6쪽 |
| 장면 (여러 핀 한 번에) | GPIO → 장면 → `+ 새 장면` |
| "이럴 때 → 이렇게" 연결 | 소리 명령 → 연결 목록 → `+ 새 연결` (음·멜로디·박수·비밀 박자·모스·핀·시각·온도·큰 소리·알람·타이머 → 핀·장면·앱·알림·소리·모스·타이머·키) |
| 버튼·팬 핀 | GPIO → GPIO 설정 |
| 멜로디 배우기 | 소리 명령 → 멜로디 명령 → `+ 새 멜로디 배우기` (휘파람 2~5음을 두 번) |
| 비밀 박자 녹음 | 소리 명령 → 비밀 박자 → Enter (4~10번 두드리고 한 번 더) |
| 모스 듣기·보내기 | 소리 명령 → 모스 부호 (→ 보내기: 스피커 또는 핀) |
| 알람 (해 뜨기 포함) | 시계 → 알람 → `+ 새 알람` (시·분·반복·해 뜨기) |
| 타이머·스톱워치·뽀모도로·세계 시각·달력 | 시계 묶음 (타이머는 숫자 1~9로 1·3·5·10…60분) |
| 홈 시계 모양 6가지 | 시계 → 시계 모양 (←→ 고르고 Enter) |
| 음량·감도·모스 속도 / 정각 알림·알람 소리·해 뜨기 핀 | 설정 → 소리 설정 / 시계 설정 |
| ←→·숫자 1~9로 가는 즐겨찾기 9칸 | 설정 → 즐겨찾기 고르기 (0 두 번 = 기본으로) |

지우기: 핀·장면·연결·멜로디·예약·알람 목록에서 고르고 **Del**, 또는 편집 화면에서 **0 두 번**. 비밀 박자는 칸 고르고 Del. `config.toml`에서 만든 건 못 지워요.

알람이 울리면 Enter(또는 아무 키), Scroll Lock, GPIO 버튼, 휘파람 2초로 꺼요. ▼는 다시 울림이에요.

글자를 넣는 칸(Wi-Fi 비밀번호, 제로 주소)은 키보드로 바로 치면 돼요. 그동안은 어떤 키도 데스크톱으로 나가지 않아요. Backspace는 앞 글자, Del은 커서 글자를 지우고, Enter로 끝, Esc로 그만둬요. 키보드 없이 GPIO 버튼만 있어도 ↑↓로 글자를 고르고 ←→로 옮겨서 넣을 수 있어요. 비밀번호는 별표로 가리고 방금 친 글자만 잠깐 보여요.

## 제로 (Raspberry Pi Zero 2 W) 붙이기

제로를 Pi 4의 "두 번째 GPIO 상자"로 써요. 제로에 꽂은 전등·버튼·센서가 Pi 4의 핀처럼 핀 통계·장면·예약·연결에 그대로 들어가요. 제로에는 화면이 없어도 돼요. 설정은 모두 Pi 4 LCD에서 해요.

**잇는 길** (어느 것이든 돼요, 붙어 있는 동안 더 좋은 길이 생기면 저절로 옮겨요)

| 길 | 어떻게 | 메모 |
|---|---|---|
| USB 케이블 (추천) | 제로의 가운데 **USB(데이터)** 포트 → Pi 4 USB | 전원도 같이 가요. 바깥쪽 PWR IN 포트는 전원만이라 연결이 안 돼요. 설치할 때 `--usb` |
| 랜선 | USB 랜 어댑터 | 같은 공유기에 꽂으면 돼요 |
| Wi-Fi | 같은 집 Wi-Fi | 손님용 Wi-Fi는 기기끼리 막혀서 안 보여요 |

**처음 한 번**

1. Raspberry Pi Imager로 제로의 SD 카드를 만들어요 (Raspberry Pi OS Lite 64-bit, 설정에서 사용자·Wi-Fi·SSH 켜기).
2. 제로를 켜고 1분쯤 기다린 뒤, Pi 4 터미널에서:
   ```bash
   bash ~/soundclock/zero/push_to_zero.sh 사용자@제로이름.local --usb
   ```
   (제로에서 바로 하려면 `zero/` 폴더를 옮겨서 `bash install_zero.sh --usb`) 끝에 **짝 맺기 코드 6자리**가 나와요. 다시 보려면 제로에서 `python3 ~/.local/share/soundclock-zero/soundclock_zero.py --show-code`.
3. USB로 이을 거면 제로를 다시 켜고(설치가 물어봐요) 데이터 포트로 Pi 4에 꽂아요.
4. Pi 4 LCD: **메뉴 → 제로 → 제로 연결 → 찾기 · 짝 맺기** → 찾은 제로 고르기 → 코드 6자리(숫자 키 또는 ↑↓) → Enter. 안 보이면 같은 화면의 **주소로 찾기**에 IP나 `이름.local`을 넣어요.

**제로 묶음**

| 앱 | 하는 일 |
|---|---|
| 제로 연결 | 상태·지연, 켜고 끄기, 찾기·짝 맺기, 끊기면 핀(그대로/10초 뒤 끄기), USB로 인터넷 주기, 인터넷 길 되찾기, 짝 풀기, 도움말 5쪽 |
| 제로 상태 | 온도·CPU·메모리·켜진 지·전원(전압 부족·과열)·Wi-Fi·길, 5분 온도 그래프. 끊겼으면 까닭과 할 일 |
| 제로 핀 | 제로 핀 목록 (`+ 새 제로 핀`, Enter 켜고 끄기, → 자세히, Del 지우기). Pi 4 핀 목록의 `+ 새 핀`에서도 기기를 "제로"로 바꿀 수 있어요 |
| 제로 핀맵 | 제로 40핀의 지금 상태 (2초마다 제로에 물어봐요) |
| 제로 센서 | I2C 버스 1 주소(OLED·BME280 등 이름 추측)와 1-Wire 온도 센서 |
| 제로 네트워크 | 제로의 usb0·wlan0 주소, 인터넷 길, **Wi-Fi 바꾸기** |
| 제로 전원 | 에이전트 다시 시작·제로 다시 켜기·끄기 (한 번 묻고 해요) |

**끊겼을 때·조심할 것**

- Pi 4가 1~5초마다 다시 찾아요 (USB → 랜선 → Wi-Fi 순). 끊긴 동안 바꾼 핀 값은 기억했다가 다시 붙으면 맞춰요. "끊기면 핀"이 "끄기"면 제로가 10초 뒤 출력 핀을 모두 꺼요.
- 제로 Wi-Fi를 바꾼 뒤 2분 안에 Pi 4가 다시 닿지 않으면 제로가 **예전 Wi-Fi로 저절로 돌아가요**. 그래서 원격으로 바꿔도 제로를 잃지 않아요.
- 제로 전압이 부족하면 LCD에 알림이 떠요 (10분에 한 번). 짧고 굵은 데이터 케이블을 쓰거나 제로에 따로 전원을 주세요.
- USB로 꽂으면 Pi 4의 인터넷이 USB 쪽으로 새는 경우가 있어요. 그러면 알림이 뜨고, **제로 연결 → 인터넷 길 되찾기**(또는 **USB로 인터넷 주기**)로 고쳐요.
- 터미널(SSH)에서는 `python3 -m soundclock zero`로 연결 상태·길·온도·전원을, `python3 -m soundclock status`로 제로·인터넷 한 줄 요약을 볼 수 있어요.
- 짝 코드를 5번 틀리면 제로가 잠깐 잠가요 (1분부터 점점 길게). 짝은 열쇠로 지켜서, 같은 망의 다른 기기가 제로 핀을 바꿀 수 없어요.
- 제로에서 빼려면 제로에서 `uninstall_zero.sh`를 실행해요 (`push_to_zero.sh`로 설치했으면 `bash ~/soundclock-zero-setup/uninstall_zero.sh`). Pi 4 쪽은 제로 연결 → 짝 풀기.

## 연결: 네트워크·Wi-Fi·랜선·USB·블루투스

메뉴 → **연결** 묶음. 바꾸는 일(연결·끊기·꺼내기)은 한 번 묻고 하고, 제로가 그 길을 쓰고 있으면 미리 알려 줘요.

| 앱 | 하는 일 |
|---|---|
| 네트워크 | 인터넷 연결 여부, Wi-Fi·랜선·USB 인터페이스, 인터넷 길, 연결 알림 켜고 끄기, 최근 연결 일 20개 |
| Wi-Fi | 켜고 끄기, 주변 Wi-Fi(신호·자물쇠·저장됨), 골라서 비밀번호 넣고 연결, Del로 저장한 Wi-Fi 잊기 |
| 랜선 | 유선 포트(eth0·USB 랜): 주소·게이트웨이·DNS·속도·MAC, Enter로 연결/끊기 |
| USB 장치 | 꽂힌 장치와 종류·속도, 제로 표시, USB 메모리 **안전하게 꺼내기** |
| 블루투스 | 켜고 끄기, 짝 맺은 기기 연결/끊기 (새 기기 짝 맺기는 데스크톱에서) |

USB·랜선·Wi-Fi·인터넷이 바뀌면 LCD에 알림이 떠요(네트워크 → 연결 알림). 이 사건들은 "연결"의 조건으로도 쓸 수 있어요 (예: USB 꽂힘 → 알림, 인터넷 끊김 → 핀 켜기). 바꾸기는 NetworkManager(`nmcli`)·`udisksctl`·`bluetoothctl`을 써요. Raspberry Pi OS 데스크톱에는 다 들어 있어요.

## 소리 명령

음을 ±35 cent 안에서 0.5초 유지하면 키가 한 번 눌려요. 같은 음은 소리를 잠깐 끊었다가 다시 내야 또 눌리고, 한 번 누른 뒤 1초는 쉬어요. 소리 입력이 "Pi 소리"(desktop)면 꺼져요.

| 계이름 | 음 | 가상 키 | 실제 키 이름 (wev) |
|---|---|---|---|
| 도 | C | F13 | 예상 `XF86Tools` — Pi 점검 후 확정 |
| 레 | D | F14 | 예상 `XF86Launch5` — Pi 점검 후 확정 |
| 미 | E | F15 | 예상 `XF86Launch6` — Pi 점검 후 확정 |
| 파 | F | F16 | 예상 `XF86Launch7` — Pi 점검 후 확정 |
| 솔 | G | F17 | 예상 `XF86Launch8` — Pi 점검 후 확정 |
| 라 | A | F18 | 예상 `XF86Launch9` — Pi 점검 후 확정 |
| 시 | B | F19 | Pi 점검 후 확정 |

기본 키맵에서는 F13~F18이 위처럼 다른 이름으로 보일 수 있어서, labwc 단축키(`~/.config/labwc/rc.xml`)에는 `wev`에 나온 이름을 그대로 쓰면 돼요.

```xml
<keybind key="XF86Tools"><action name="Execute" command="chromium" /></keybind>
```

단축키 대신 `config.toml`의 `[notes.run]`에 바로 실행할 명령을 적어도 돼요.

## 설정 파일

`~/.config/soundclock/config.toml` — 처음 실행할 때 설명이 달린 기본 파일이 만들어져요. 값을 잘못 쓰면 그 값만 기본값으로 돌아가고 터미널에 경고가 나와요.

```toml
[lcd]
spi_hz = 24000000    # 화면이 깨지면 16000000
x_offset = 0         # --test-pattern을 보며 맞추기
bgr = false

[audio]
source = "mic"       # "mic" 또는 "desktop"
mic_match = ""       # 다른 마이크를 쓰려면 --list-inputs에 나온 이름의 일부

[notes.run]
C = ["chromium"]     # 도 → F13을 누르면서 chromium 실행
E = ["lxterminal"]

[ui]
clock_24h = false    # "오후 3:05"
language = "zh"      # 中文 (기본은 "ko")
```

설정 화면에서 바꾼 값(테마, 입력, 소리 명령 등)은 `~/.local/state/soundclock/state.json`에 저장돼요.

## 문제 해결

- **"이미 실행 중이에요"** — 자동 실행된 것이 돌고 있어요. `pkill -f 'python3 -m soundclock'`로 끄고 다시 실행하세요. `--test-pattern`도 마찬가지예요.
- **LCD가 하얗거나 깨짐** — `--test-pattern`으로 확인. GB CAM이 켜져 있으면 LCD를 못 열어요(`sudo systemctl disable --now gbcam`). 선이 길면 `spi_hz = 16000000`으로 낮추기. `make -C lcdcore`가 실패했으면 numpy로 그려서 30fps까지만 나와요.
- **"마이크 없음"** — `--list-inputs`로 장치 이름을 보고 `mic_match`에 일부를 적기. 웹캠을 다시 꽂으면 1→2→5초 간격으로 저절로 다시 연결돼요.
- **함수키가 안 눌림** — 다시 로그인했는지, `ls -l /dev/uinput`이 `input` 그룹인지, `groups`에 `input`이 있는지 확인.
- **조작 모드가 안 켜짐** — 키보드에 Scroll Lock/Pause가 없으면 `toggle_keys`에 다른 키 이름(예: `"KEY_RIGHTMETA"`)을 적기.
- **알림 카드가 안 뜸** — SSH로 실행하면 데스크톱이 없어서 카드는 꺼지고 로그에만 남아요. `gir1.2-gtklayershell-0.1`이 없으면 일반 창으로 떠요.
- **왜 F20~F23은 안 쓰나요?** — 기본 키맵에서 F20은 마이크 음소거, F21~F23은 터치패드 켜기/끄기로 쓰여서, 누르면 데스크톱이 그 동작을 해 버려요.

## 하드웨어 없이 돌려 보기

```bash
python3 -m soundclock --sim /tmp/sim
```

정해진 소리(무음 → C6 휘파람 → 미끄러지는 음)와 키 입력으로 8초를 돌려서 `/tmp/sim/frame_*.png`와 모아보기 `sheet.png`를 만들어요.

## 테스트

```bash
sudo apt install python3-pytest
python3 -m pytest
```

## 글꼴 라이선스

- Nixie One — SIL Open Font License 1.1 (`assets/fonts/OFL-NixieOne.txt`)
- Galmuri11 / Galmuri9 — SIL Open Font License 1.1 (`assets/fonts/OFL-Galmuri.md`)
- Fusion Pixel Font 12px/10px 简体中文 — SIL Open Font License 1.1 (`assets/fonts/OFL-FusionPixel*.txt`)
- Noto Sans CJK KR/SC — 시스템 패키지 `fonts-noto-cjk` (OFL)

## 中文说明

- 切换语言：在 LCD 操作模式下进入「设置」，选「语言」后按 Enter；或在 `~/.config/soundclock/config.toml` 的 `[ui]` 写 `language = "zh"`。
- 按键：Scroll Lock / Pause 进入或退出操作模式，← → 翻页，数字 1~5 直接跳到对应页面，↑ ↓ 换主题（设置页里选项目），Enter 修改设置，Esc 退出。
- 声音命令：用口哨把 Do Re Mi Fa Sol La Si 中的一个音保持 0.5 秒，就会按下虚拟键 F13~F19。
- Zero 2 W：在 Pi 4 上运行 `bash ~/soundclock/zero/push_to_zero.sh 用户@名称.local --usb`（或把 `zero/` 文件夹复制到 Zero 上运行 `bash install_zero.sh --usb`），记下最后显示的 6 位配对码；然后在 Pi 4 LCD「菜单 → Zero → 连接 Zero → 寻找 · 配对」中选择这台 Zero 并输入配对码。USB 线请接 Zero 中间的 USB 数据口（PWR IN 只供电）。
- Zero 换 Wi-Fi 后 2 分钟内 Pi 4 连不上，Zero 会自动恢复原来的 Wi-Fi。电压不足时 LCD 会提醒。
- 「连接」菜单：网络、Wi-Fi（输入密码连接、Del 忘记）、网线、USB 设备（安全弹出 U 盘）、蓝牙。文字输入框可直接用键盘输入，也可只用 ↑↓←→ 选字。
