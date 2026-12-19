"""화면 이동 규칙 (순수 로직). 즐겨찾기 줄(맨 아래) 위에 메뉴·앱이 쌓인다.

지금 즐겨찾기 칸은 state.page (1차 상태 파일의 page 0~4가 그대로 기본 즐겨찾기 1~5번).

키 규칙 (설계 §6.1):
- 즐겨찾기(맨 아래): ←→ 넘기기, ↑↓ 테마(화면이 쓰면 화면), Enter 메뉴(화면이 쓰면 화면),
  뒤로는 홈이 아니면 홈으로, 홈이면 조작 모드 끝.
- 메뉴·앱: 화면이 쓰는 키는 화면으로. 안 쓰면 ←·뒤로는 한 칸 뒤로, ↑↓는 테마.
- 1~9: 화면이 숫자를 쓰면 화면, 아니면 그 즐겨찾기로 바로 (스택을 비움). 0은 화면만.
- "<키>:rep"(누르고 있기)는 화면이 반복을 받고 그 키를 쓸 때만.
"""
from __future__ import annotations

from dataclasses import dataclass

KEYS = ("left", "right", "up", "down", "enter")


@dataclass(frozen=True)
class Move:
    from_entry: object
    to_entry: object
    direction: int          # +1 들어감(오른쪽에서), -1 나옴(왼쪽에서)


@dataclass
class NavResult:
    move: Move | None = None
    to_screen: str | None = None      # 화면에 넘길 키 (반복이면 ":rep" 붙은 그대로)
    theme_delta: int = 0
    exit_mode: bool = False
    handled: bool = True


def entry_id(entry) -> str:
    return entry if isinstance(entry, str) else entry.app_id


class Nav:
    def __init__(self, favorites, state):
        self.favorites = tuple(favorites)
        self.state = state
        self.stack: list = []
        if not 0 <= state.page < len(self.favorites):
            state.page = 0

    @property
    def fav_entry(self) -> str:
        return self.favorites[self.state.page % len(self.favorites)]

    @property
    def top(self):
        return self.stack[-1] if self.stack else self.fav_entry

    @property
    def top_id(self) -> str:
        return entry_id(self.top)

    @property
    def at_root(self) -> bool:
        return not self.stack

    # ── 이동 ──
    def push(self, entry) -> Move:
        old = self.top
        self.stack.append(entry)
        return Move(old, entry, +1)

    def pop(self) -> Move | None:
        if not self.stack:
            return None
        old = self.stack.pop()
        return Move(old, self.top, -1)

    def goto_fav(self, index: int, direction: int | None = None) -> Move | None:
        index %= len(self.favorites)
        old = self.top
        old_index = self.state.page
        if index == old_index and not self.stack:
            return None
        self.stack.clear()
        self.state.page = index
        if direction is None:
            direction = 1 if index > old_index else -1
        return Move(old, self.top, direction)

    def home(self) -> Move | None:
        return self.goto_fav(0, -1)

    def replace_favorites(self, favorites) -> None:
        cur = self.fav_entry
        self.favorites = tuple(favorites)
        self.state.page = self.favorites.index(cur) if cur in self.favorites else 0

    # ── 키 ──
    def command(self, cmd: str, uses=frozenset(), repeat: bool = False) -> NavResult:
        base, _, rep = cmd.partition(":")
        is_rep = rep == "rep"
        if is_rep:
            if repeat and base in uses:
                return NavResult(to_screen=cmd)
            return NavResult(handled=False)
        if base.startswith("page") and base[4:].isdigit():
            if "digits" in uses:
                return NavResult(to_screen=base)
            n = int(base[4:])
            if n >= len(self.favorites):
                return NavResult(handled=False)
            return NavResult(move=self.goto_fav(n))
        if base in ("zero", "del"):
            return NavResult(to_screen=base) if base in uses else NavResult(handled=False)
        if base in ("char", "bksp"):                 # 글자 입력 칸만 받는다
            return NavResult(to_screen=cmd) if "text" in uses else NavResult(handled=False)
        if base == "home":
            return NavResult(move=self.home())
        if base == "menu":
            if self.top_id == "menu":
                return NavResult(handled=False)
            return NavResult(move=self.push("menu"))
        if base == "back":
            if self.stack:
                return NavResult(move=self.pop())
            if self.state.page == 0:
                return NavResult(exit_mode=True)
            return NavResult(move=self.home())
        if base in ("left", "right"):
            if self.at_root:
                return NavResult(move=self.goto_fav(self.state.page + (1 if base == "right" else -1),
                                                    1 if base == "right" else -1))
            if base in uses:
                return NavResult(to_screen=base)
            if base == "left":
                return NavResult(move=self.pop())
            return NavResult(handled=False)
        if base in ("up", "down"):
            if base in uses:
                return NavResult(to_screen=base)
            return NavResult(theme_delta=-1 if base == "up" else 1)
        if base == "enter":
            if "enter" in uses:
                return NavResult(to_screen=base)
            if self.at_root:
                return NavResult(move=self.push("menu"))
            return NavResult(handled=False)
        return NavResult(handled=False)
