"""데일리 브리핑 카드 — 이슈 1개 = 1장. 장식 최소화, 가독성 우선 (밝은 바탕 + 검은 글씨 + 포인트 색 1개)."""
from __future__ import annotations

from PIL import Image, ImageDraw

from .compose import font, hex2rgb, wrap

BG = (250, 250, 247)
INK = (24, 26, 32)
SUB = (80, 84, 94)
MUTE = (146, 150, 158)
LINE = (224, 224, 218)
M = 80                                   # 좌우 여백


def _theme(cfg):
    return hex2rgb(cfg["briefing"].get("accent", "#1F6F4A"))


def _blocks(issue: dict, width: int, s: float):
    """그릴 요소 목록 [(종류, 텍스트, 폰트, 들여쓰기, y, 첫줄여부)]과 전체 높이."""
    F = lambda kind, size: font(kind, max(18, int(size * s)))
    lab, body, small = F("bold", 27), F("regular", 33), F("regular", 23)
    items, h = [], 0

    def add(kind, text, f, indent, lh, gap_before=0):
        nonlocal h
        h += gap_before
        for j, line in enumerate(wrap(text, f, width - indent)):
            items.append((kind, line, f, indent, h, j == 0))
            h += int(f.size * lh)

    if issue.get("background"):
        add("label", "배경", lab, 0, 1.5)
        add("body", issue["background"], body, 0, 1.55)
    if issue.get("points"):
        add("label", "핵심 내용", lab, 0, 1.5, int(26 * s))
        for p in issue["points"]:
            add("point", p, body, 34, 1.5, int(6 * s))
    if issue.get("positions"):
        add("label", "쟁점·입장", lab, 0, 1.5, int(26 * s))
        add("body", issue["positions"], body, 0, 1.55)
    if issue.get("outlook"):
        add("label", "향후 일정·전망", lab, 0, 1.5, int(26 * s))
        add("body", issue["outlook"], body, 0, 1.55)
    if issue.get("why"):
        add("why", "→ " + issue["why"], F("bold", 32), 0, 1.5, int(30 * s))
    return items, h


def render_issue(issue: dict, sec_name: str, idx_in_sec: int, cfg: dict, brief: dict, page: int, total: int,
                 first: bool = False) -> Image.Image:
    W, H = cfg["comic"]["width"], cfg["comic"]["height"]
    theme = _theme(cfg)
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    width = W - 2 * M

    # 상단: 브리핑 날짜 + 쪽수
    f = font("regular", 25)
    d.text((M, 54), f"{cfg['account']['name']} 데일리 브리핑 · {brief['date']}", font=f, fill=MUTE)
    pg = f"{page} / {total}"
    d.text((W - M - f.getlength(pg), 54), pg, font=f, fill=MUTE)
    y = 104
    if first and brief.get("one_line"):          # 첫 장에만 오늘의 한 줄
        of = font("regular", 30)
        for line in wrap("오늘의 한 줄 · " + brief["one_line"], of, width):
            d.text((M, y), line, font=of, fill=SUB); y += 44
        y += 14
        d.line([M, y, W - M, y], fill=LINE, width=2)
        y += 30

    # 분야 표시 + 제목
    sf = font("bold", 30)
    tag = f"{sec_name} {idx_in_sec}"
    d.rounded_rectangle([M, y, M + sf.getlength(tag) + 34, y + 50], radius=10, fill=theme)
    d.text((M + 17, y + 7), tag, font=sf, fill="white")
    y += 72
    hf = font("bold", 54)
    for line in wrap(issue.get("headline", ""), hf, width):
        d.text((M, y), line, font=hf, fill=INK); y += int(hf.size * 1.3)
    y += 10
    d.rectangle([M, y, M + 90, y + 6], fill=theme)
    y += 40

    # 본문: 남은 공간에 맞게 글자 크기 조절
    src = issue.get("sources") or []
    bottom = H - (110 if src else 70)
    s = 1.25
    while s > 0.6:
        items, need = _blocks(issue, width, s)
        if y + need <= bottom:
            break
        s -= 0.03
    for kind, text, fnt, indent, dy, firstline in items:
        yy = y + dy
        if kind == "label":
            d.text((M, yy), text, font=fnt, fill=theme)
        elif kind == "point":
            if firstline:
                d.ellipse([M + 6, yy + fnt.size * 0.5, M + 16, yy + fnt.size * 0.5 + 10], fill=SUB)
            d.text((M + indent, yy), text, font=fnt, fill=INK)
        elif kind == "why":
            d.text((M, yy), text, font=fnt, fill=theme)
        else:
            d.text((M, yy), text, font=fnt, fill=INK)

    # 하단: 출처
    if src:
        d.line([M, H - 96, W - M, H - 96], fill=LINE, width=2)
        more = issue.get("n_sources", len(src)) - len(src)
        st = "출처: " + ", ".join(src) + (f" 외 {more}곳" if more > 0 else "")
        cf = font("regular", 24)
        while cf.getlength(st) > width and len(st) > 10:
            st = st[:-2] + "…"
        d.text((M, H - 74), st, font=cf, fill=MUTE)
    return img
