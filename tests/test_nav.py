from soundclock.config import State
from soundclock.ui.nav import Nav

FAVS = ("home", "freq", "spectrum", "eye", "settings")


def nav(page=0):
    return Nav(FAVS, State(page=page))


def test_root_left_right_wrap_and_theme_keys():
    n = nav()
    r = n.command("left")
    assert n.state.page == 4 and r.move.direction == -1 and r.move.to_entry == "settings"
    r = n.command("right")
    assert n.state.page == 0 and r.move.direction == 1
    assert n.command("up").theme_delta == -1 and n.command("down").theme_delta == 1
    assert n.command("up", uses={"up"}).to_screen == "up"


def test_enter_opens_menu_and_back_pops_then_goes_home_then_exits():
    n = nav(page=2)
    r = n.command("enter")
    assert n.top_id == "menu" and r.move.direction == 1
    n.push("cat:gpio")
    assert n.command("left").move.to_entry == "menu"          # 안 쓰는 ←는 뒤로
    assert n.command("back").move.to_entry == "spectrum"
    r = n.command("back")
    assert n.state.page == 0 and r.move.direction == -1       # 즐겨찾기 → 홈
    assert n.command("back").exit_mode                         # 홈에서 뒤로 = 조작 모드 끝


def test_digits_clear_stack_unless_screen_uses_them_and_zero_only_to_screen():
    n = nav()
    n.command("enter")
    n.push("pins")
    r = n.command("page3")
    assert n.at_root and n.state.page == 3 and r.move is not None
    assert not n.command("page7").handled                     # 즐겨찾기가 5개뿐
    n.push("timer")
    assert n.command("page3", uses={"digits"}).to_screen == "page3"
    assert n.command("zero", uses={"zero"}).to_screen == "zero"
    assert not n.command("zero").handled
    assert n.command("page0").move.to_entry == "home"


def test_repeat_only_when_screen_takes_it():
    n = nav()
    assert not n.command("up:rep").handled
    assert not n.command("up:rep", uses={"up"}).handled
    assert n.command("up:rep", uses={"up"}, repeat=True).to_screen == "up:rep"
    assert n.command("right:rep").handled is False


def test_right_in_app_goes_to_screen_or_nowhere_and_home_menu_commands():
    n = nav(page=1)
    n.command("enter")
    assert n.command("right", uses={"right"}).to_screen == "right"
    assert not n.command("right").handled
    assert not n.command("menu").handled                      # 이미 메뉴
    n.push("pins")
    assert n.command("menu").move.to_entry == "menu" and len(n.stack) == 3
    assert n.command("home").move.to_entry == "home" and n.at_root
    assert n.command("home").move is None


def test_bad_saved_page_and_replace_favorites():
    n = Nav(("home", "pins"), State(page=4))
    assert n.state.page == 0
    n.command("right")
    n.replace_favorites(("home", "freq", "pins"))
    assert n.fav_entry == "pins" and n.state.page == 2
