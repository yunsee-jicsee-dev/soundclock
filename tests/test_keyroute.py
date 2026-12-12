from soundclock.keyroute import Act, KeyEvent, KeyRouter, Route

T = ("KEY_SCROLLLOCK", "KEY_PAUSE")


def test_passive_mode_passes_everything_and_toggle_enters():
    r = KeyRouter(T)
    assert r.handle(KeyEvent("KEY_LEFT", 1, 0)) == Route(Act.PASS)
    assert r.handle(KeyEvent("KEY_SCROLLLOCK", 1, 0)) == Route(Act.PASS, "toggle")
    assert r.handle(KeyEvent("KEY_SCROLLLOCK", 0, 0)) == Route(Act.PASS)
    assert r.lcd_mode is False                                   # 모드 전환은 매니저가 set_mode로


def test_lcd_mode_routing():
    r = KeyRouter(T)
    r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_LEFT", 1, 1)) == Route(Act.CONSUME, "left")
    assert r.handle(KeyEvent("KEY_LEFT", 2, 1)) == Route(Act.CONSUME, "left:rep")   # 2차: 반복도 넘김
    assert r.handle(KeyEvent("KEY_ENTER", 1, 1)) == Route(Act.CONSUME, "enter")
    assert r.handle(KeyEvent("KEY_KPENTER", 1, 1)) == Route(Act.CONSUME, "enter")
    assert r.handle(KeyEvent("KEY_ESC", 1, 1)) == Route(Act.CONSUME, "back")        # 2차: Esc = 뒤로
    assert r.handle(KeyEvent("KEY_A", 1, 1)) == Route(Act.FORWARD)
    assert r.handle(KeyEvent("KEY_PAUSE", 1, 1)) == Route(Act.CONSUME, "toggle")
    assert [r.handle(KeyEvent(k, 1, 1)).command for k in ("KEY_RIGHT", "KEY_UP", "KEY_DOWN")] == ["right", "up", "down"]


def test_keys_held_across_mode_switch():
    r = KeyRouter(T)
    r.handle(KeyEvent("KEY_RIGHT", 1, 0))                        # 모드 전에 누름
    r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_RIGHT", 0, 0.1)) == Route(Act.FORWARD)    # 뗌은 앱에 보내야 함
    r.handle(KeyEvent("KEY_LEFTSHIFT", 1, 0.2))                  # 모드 중 FORWARD로 누름
    assert r.set_mode(False, 0.3) == ["KEY_LEFTSHIFT"]           # 끌 때 가상 키보드에서 뗌


def test_toggle_key_release_after_entering_is_forwarded():
    r = KeyRouter(T)
    assert r.handle(KeyEvent("KEY_SCROLLLOCK", 1, 0)).command == "toggle"
    r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_SCROLLLOCK", 0, 0.05)) == Route(Act.FORWARD)
    r.handle(KeyEvent("KEY_A", 1, 0.1))
    r.handle(KeyEvent("KEY_A", 0, 0.2))
    assert r.set_mode(False, 0.3) == []


def test_timeout_exit():
    r = KeyRouter(T, timeout_s=60)
    r.set_mode(True, 0)
    r.handle(KeyEvent("KEY_LEFT", 1, 30))
    assert r.tick(89) is None and r.tick(90.1) == "exit"
    r.set_mode(False, 91)
    assert r.tick(500) is None


def test_number_keys_jump_to_pages_in_lcd_mode():
    r = KeyRouter(T)
    assert r.handle(KeyEvent("KEY_3", 1, 0)) == Route(Act.PASS)               # 평소엔 그대로 입력
    r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_1", 1, 1)) == Route(Act.CONSUME, "page0")
    assert r.handle(KeyEvent("KEY_KP5", 1, 1)) == Route(Act.CONSUME, "page4")
    assert r.handle(KeyEvent("KEY_1", 0, 1)) == Route(Act.CONSUME)
    assert r.handle(KeyEvent("KEY_9", 1, 1)) == Route(Act.CONSUME, "page8")   # 2차: 1~9
    assert r.handle(KeyEvent("KEY_0", 1, 1)) == Route(Act.CONSUME, "zero")
    assert r.handle(KeyEvent("KEY_KP0", 1, 1)) == Route(Act.CONSUME, "zero")
    assert r.handle(KeyEvent("KEY_MINUS", 1, 1)) == Route(Act.FORWARD)
