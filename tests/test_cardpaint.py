from PIL import Image

from soundclock.desktop.cardpaint import render_card_png


def test_card_png(tmp_path):
    p = tmp_path / "c.png"
    render_card_png(p, "도 감지 · F13", "C6 · 1046Hz를 0.5초 유지했어요", 0.5, dark=False)
    im = Image.open(p)
    assert im.size == (320, 76)
    assert im.getpixel((28, 28))[3] == 255 and im.getpixel((0, 0))[3] < 255          # 모서리는 둥글게 투명
    assert any(im.getpixel((x, 73))[2] > 150 for x in range(0, 150))                  # 진행 막대(강조 파랑)
    assert im.getpixel((80, 74))[0] < 0x80 and im.getpixel((250, 74))[0] > 0xF0      # 막대 폭 = 320·progress


def test_dark_card_and_long_body_stay_inside(tmp_path):
    p = tmp_path / "d.png"
    long_body = "아주 긴 본문이 들어와도 두 줄을 넘지 않고 말줄임표로 끝나야 해요 " * 4
    render_card_png(p, "제목", long_body, 1.0, dark=True)
    im = Image.open(p).convert("RGBA")
    assert im.getpixel((200, 20))[:3] == (0x1F, 0x1F, 0x1F)                           # 어두운 배경
    assert all(im.getpixel((x, 72))[0] < 0x40 for x in range(60, 300))                # 본문이 막대 위로 넘치지 않음
    assert im.getpixel((300, 74))[2] > 200                                            # progress 1.0 → 끝까지


def test_korean_words_are_not_split_across_lines():
    from soundclock.desktop.cardpaint import body_lines, keep_all
    assert keep_all("꺼져요 가요") == "꺼⁠져⁠요 가⁠요"
    lines = body_lines("방향키가 LCD로 가요 · 같은 키를 다시 누르면 꺼져요")
    assert len(lines) == 2 and lines[1] == "꺼져요"


def test_card_font_follows_the_text_language(tmp_path):
    from soundclock.desktop.cardpaint import family_for
    assert family_for("도 감지 · F13") == "Noto Sans CJK KR" and family_for("检测到 Do") == "Noto Sans CJK SC"
    render_card_png(tmp_path / "zh.png", "LCD 操作模式", "方向键现在控制 LCD · 再按一次同一个键即可退出", 0.5, dark=False)
