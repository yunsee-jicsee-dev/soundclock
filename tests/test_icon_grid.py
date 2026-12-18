"""아이콘 메뉴: 4칸 격자, 네 방향 이동, 스프링 커서·스크롤, 이름 줄, 화면 모양 고르기, 예전 상태 옮기기."""
import json

import numpy as np

from soundclock.config import Config, State, load_state, save_state
from soundclock.render.themes import THEMES
from soundclock.ui import gfx
from soundclock.ui.base import MenuScreen
from soundclock.ui.grid import COLS, grid_step, layout, tile_rect

from test_ui_apps import Env


# ── 칸 옮기기 (순수 규칙) ─────────────────────────────────────────────

def test_grid_step_moves_four_ways_and_wraps_rows():
    n = 12                                                   # 4 × 3 꽉 참 (첫 메뉴: 묶음 12개)
    assert COLS == 4
    assert grid_step(0, n, "right") == 1
    assert grid_step(3, n, "right") == 4                     # 줄 끝에서 → 다음 줄 첫 칸
    assert grid_step(11, n, "right") == 11                   # 마지막 칸에서는 그대로
    assert grid_step(5, n, "left") == 4
    assert grid_step(4, n, "left") is None                   # 맨 왼쪽 칸에서 ← = 뒤로
    assert grid_step(1, n, "down") == 5
    assert grid_step(9, n, "down") == 1                      # 맨 아래 줄에서 ↓ = 맨 위 같은 칸
    assert grid_step(1, n, "up") == 9                        # 맨 위 줄에서 ↑ = 맨 아래 같은 칸


def test_grid_step_handles_a_short_last_row_and_empty_menus():
    n = 14                                                   # 4 · 4 · 4 · 2
    assert grid_step(10, n, "down") == 13                    # 아래 줄에 그 칸이 없으면 마지막 칸
    assert grid_step(2, n, "up") == 13
    assert grid_step(13, n, "down") == 1
    assert grid_step(12, n, "up") == 8
    assert grid_step(0, 3, "down") == 0                      # 한 줄뿐이면 ↑↓는 제자리
    assert grid_step(0, 0, "left") is None and grid_step(0, 0, "down") == 0


# ── 메뉴 화면 ────────────────────────────────────────────────────────

def test_icons_are_the_default_and_arrows_walk_the_grid(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = State().menu_style
    assert e.state.menu_style == "icons"
    e.cmd("enter")
    menu = e.s.registry.get("menu")
    assert e.s.top_id == "menu" and isinstance(menu, MenuScreen)
    e.cmd("right", "down")                                   # 시계 → 소리 → (아래) 제로
    assert menu.list.sel == 5
    e.cmd("enter")
    assert e.s.top_id == "cat:zero"
    e.cmd("back")
    assert e.s.top_id == "menu" and menu.list.sel == 5
    e.cmd("left")                                            # 5 → 4 (맨 왼쪽 칸)
    assert e.s.top_id == "menu" and menu.list.sel == 4
    e.cmd("left:rep")                                        # 꾹 누르고 있어도 메뉴를 나가지 않는다
    assert e.s.top_id == "menu"
    e.cmd("left")                                            # 맨 왼쪽 칸에서 ← = 뒤로
    assert e.s.navigator.at_root


def test_list_and_card_menus_still_go_back_with_left(tmp_path):
    for style in ("list", "card"):
        e = Env(tmp_path)
        e.state.menu_style = style
        e.cmd("enter", "down", "down")
        assert e.s.top_id == "menu" and e.s.registry.get("menu").list.sel == 2
        e.cmd("left:rep")
        assert e.s.top_id == "menu"
        e.cmd("left")
        assert e.s.navigator.at_root


def _fg_share(fb, rect, color) -> float:
    x, y, w, h = rect
    return float((fb[y:y + h, x:x + w] == color).mean())


def test_highlight_glides_between_tiles_and_lands_exactly(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "icons"
    e.state.status_bar = False
    e.cmd("enter")
    menu = e.s.registry.get("menu")
    fg = THEMES[e.state.theme].fg
    fb = e.frame(1.0)
    y0, rh, th, _, _ = layout(False)
    r0, r1 = tile_rect(0, y0, rh, th), tile_rect(1, y0, rh, th)
    assert _fg_share(fb, r0, fg) > 0.5 > _fg_share(fb, r1, fg)   # 고른 칸만 꽉 찬 막대
    e.s.command("right", e.t[0])
    e.frame(0.05)
    x = menu.grid.cx.value
    assert 0.0 < x < 1.0                                     # 미끄러지는 중 (칸 사이)
    fb = e.frame(1.0)
    assert menu.grid.cx.value == 1.0 and menu.grid.cx.settled
    assert _fg_share(fb, r1, fg) > 0.5 > _fg_share(fb, r0, fg)


def test_long_category_scrolls_smoothly_and_shows_the_last_row(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "icons"
    e.state.status_bar = True
    e.s.navigator.push("cat:zero")                           # 앱 21개 (개수 + 19 + 성능) = 6줄
    e.frame()
    zero = e.s.registry.get("cat:zero")
    assert len(zero.items) == 21
    e.s.command("down", e.t[0])
    e.s.command("down", e.t[0])
    e.frame(1.0)                                             # 3번째 줄 (화면 맨 아래 줄)
    e.s.command("down", e.t[0])                              # 4번째 줄 → 한 줄 굴러간다
    e.frame(0.05)
    g = zero.grid
    assert 0.0 < g.scroll.value < 1.0
    assert abs((g.cy.value - g.scroll.value) - 2.0) < 1e-6   # 굴러가는 동안 막대는 화면 맨 아래 줄에 그대로
    e.frame(1.0)
    assert zero.list.sel == 12 and zero.grid.scroll.value == 1.0
    e.s.command("up", e.t[0])
    e.s.command("up", e.t[0])
    e.s.command("up", e.t[0])
    e.s.command("up", e.t[0])                                # 맨 위에서 ↑ = 맨 아래 줄 (같은 칸)
    e.frame(1.0)
    assert zero.list.sel == 20 and zero.grid.scroll.value == 3.0
    assert e.s.registry.get(e.s.navigator.top).corner(None) == "21/21"


def test_every_menu_renders_in_icons_with_and_without_status_bar(tmp_path):
    from soundclock import appids
    e = Env(tmp_path)
    e.state.menu_style = "icons"
    for bar in (True, False):
        e.state.status_bar = bar
        for sid in ["menu"] + [f"cat:{c}" for c in appids.CATEGORIES]:
            e.s.navigator.stack[:] = [sid]
            fb = e.frame(0.3)
            assert len(np.unique(fb)) > 4, sid


def test_caption_rolls_to_the_new_name(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "icons"
    e.state.status_bar = False
    e.cmd("enter")
    menu = e.s.registry.get("menu")
    e.s.command("right", e.t[0])
    e.frame(0.05)
    assert menu.grid.cap_old is not None and 0.0 < menu.grid.cap_p < 1.0
    e.frame(0.5)
    assert menu.grid.cap_old is None


# ── 화면 모양 앱 ─────────────────────────────────────────────────────

def test_lookset_cycles_icons_card_list_both_ways(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "icons"
    e.s.navigator.push("lookset")
    e.frame()
    seen = []
    for _ in range(3):
        r = e.s.command("enter", e.t[0])
        assert r.setting.key == "menu_style"
        seen.append(r.setting.value)
        e.frame(0.1)
    assert seen == ["card", "list", "icons"]
    r = e.s.command("left", e.t[0])
    assert r.setting.value == "list"
    e.frame(0.1)
    r = e.s.command("right", e.t[0])
    assert r.setting.value == "icons"


# ── 예전 상태 파일 ───────────────────────────────────────────────────

def test_old_saved_menu_style_moves_to_icons_once(tmp_path):
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"menu_style": "card", "theme": 2}), encoding="utf-8")
    s = load_state(p, Config())
    assert s.menu_style == "icons" and s.theme == 2           # 업그레이드 뒤 처음 한 번은 아이콘으로
    s.menu_style = "list"                                     # 그다음 고른 것은 지킨다
    save_state(s, p)
    assert load_state(p, Config()).menu_style == "list"
    p.write_text(json.dumps({"menu_style": "square"}), encoding="utf-8")
    assert load_state(p, Config()).menu_style == "icons"


# ── 부드러운 그리기 ──────────────────────────────────────────────────

def test_round_rect_blends_half_pixel_edges():
    from soundclock.render.core import load_core
    core = load_core("numpy")
    fb = np.zeros((20, 40), np.uint16)
    gfx.round_rect(core, fb, 10.0, 4.0, 12, 8, 0, 0xFFFF)
    assert fb[6, 10] == 0xFFFF and fb[6, 9] == 0 and fb[6, 22] == 0      # 칸에 맞으면 또렷하게
    fb[:] = 0
    gfx.round_rect(core, fb, 10.5, 4.0, 12, 8, 0, 0xFFFF)
    assert 0 < fb[6, 10] < 0xFFFF and fb[6, 11] == 0xFFFF and 0 < fb[6, 22] < 0xFFFF   # 반 칸은 반만
    fb[:] = 0
    gfx.round_rect(core, fb, 10.0, 4.0, 12, 8, 3, 0xFFFF)
    assert fb[4, 10] != 0xFFFF and fb[7, 15] == 0xFFFF                   # 둥근 모서리
