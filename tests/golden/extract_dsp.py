"""원본 TaskbarPlayer.cs에서 `public static class Dsp`를 글자 그대로 잘라낸다.

사용: python3 extract_dsp.py <TaskbarPlayer.cs> <DspExtract.cs>
문자열·문자·주석 안의 중괄호는 세지 않는다 (FormatTime의 "{0:00}" 같은 것).
"""
import sys
from pathlib import Path

HEADER = "using System;\nusing System.Drawing;\nusing System.Globalization;\nusing System.Text;\n\n"


def class_span(src: str, marker: str) -> tuple[int, int]:
    start = src.index(marker)
    i = src.index("{", start)
    depth = 0
    n = len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            i = src.index("\n", i)
            continue
        if src.startswith("/*", i):
            i = src.index("*/", i) + 2
            continue
        if c == '"':
            i += 1
            while src[i] != '"':
                i += 2 if src[i] == "\\" else 1
            i += 1
            continue
        if c == "'":
            i += 1
            while src[i] != "'":
                i += 2 if src[i] == "\\" else 1
            i += 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
        i += 1
    raise ValueError("class end not found")


def main() -> None:
    src = Path(sys.argv[1]).read_text(encoding="utf-8-sig")
    a, b = class_span(src, "public static class Dsp")
    Path(sys.argv[2]).write_text(HEADER + src[a:b] + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
