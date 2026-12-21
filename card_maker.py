import os
import textwrap
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from config import LANG_CONFIG

FONT_CANDIDATES = [
    # Linux / Ubuntu / Debian 常見 CJK 字型
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    # Windows
    "C:/Windows/Fonts/msjh.ttc",
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def make_daily_card(lang: str, topic: str, questions: list[str]) -> BytesIO:
    cfg = LANG_CONFIG[lang]
    accent = _hex_to_rgb(cfg.accent_hex)
    w, h = 1000, 520
    img = Image.new("RGB", (w, h), (22, 24, 30))
    draw = ImageDraw.Draw(img)

    # 左側語種色條與卡片底板
    draw.rounded_rectangle([24, 24, w - 24, h - 24], radius=24, fill=(32, 36, 46))
    draw.rounded_rectangle([24, 24, 42, h - 24], radius=12, fill=accent)

    f_title = _load_font(34)
    f_sub = _load_font(24)
    f_body = _load_font(21)

    draw.text((70, 56), f"今日{cfg.name}話題 · Daily Prompt", fill=accent, font=f_title)

    y = 122
    for line in textwrap.wrap(topic, width=32)[:3]:
        draw.text((70, y), line, fill=(240, 242, 248), font=f_sub)
        y += 36

    y += 18
    draw.line([(70, y), (w - 64, y)], fill=(65, 72, 88), width=2)
    y += 24

    for idx, q in enumerate(questions[:2], start=1):
        prefix = f"Q{idx}. "
        wrapped = textwrap.wrap(prefix + q, width=38)[:2]
        for line in wrapped:
            draw.text((70, y), line, fill=(205, 212, 226), font=f_body)
            y += 32
        y += 12

    draw.text((70, h - 72), "直接回覆或進討論串作答即可賺積分 ✨", fill=(140, 150, 170), font=f_body)

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def make_leaderboard_card(title: str, rows: list[dict]) -> BytesIO:
    w, h = 900, 160 + max(1, len(rows)) * 54
    img = Image.new("RGB", (w, h), (22, 24, 30))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([20, 20, w - 20, h - 20], radius=22, fill=(32, 36, 46))

    f_title = _load_font(32)
    f_row = _load_font(22)

    draw.text((54, 48), title, fill=(250, 204, 21), font=f_title)
    draw.line([(54, 102), (w - 54, 102)], fill=(70, 76, 92), width=2)

    medals = ["🥇", "🥈", "🥉"]
    y = 122
    if not rows:
        draw.text((54, y), "目前還沒有紀錄，快來回覆今日題目搶頭香！", fill=(190, 198, 214), font=f_row)
    else:
        for i, r in enumerate(rows, start=1):
            badge = f"#{i}" if i > 3 else medals[i - 1]
            name = (r["display_name"] or "Learner")[:18]
            pts = r["points"]
            streak = r["streak_days"]
            draw.text((54, y), f"{badge}  {name}", fill=(240, 242, 248), font=f_row)
            draw.text((w - 280, y), f"{pts} pts  ·  {streak}d", fill=(147, 197, 253), font=f_row)
            y += 52

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf
