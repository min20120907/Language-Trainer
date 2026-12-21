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

EMOJI_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/emoji/NotoColorEmoji.ttf",
    "/System/Library/Fonts/Apple Color Emoji.ttc",
    "C:/Windows/Fonts/seguiemj.ttf",
]

# Noto Color Emoji 是 CBDT 點陣字型，只接受單一固定點陣尺寸（本機實測 109）。
EMOJI_BITMAP_SIZE = 109


_font_cache: dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    # 同一 size 共用同一個物件：_has_glyph 的快取以 id(font) 為鍵，重複建立會讓 id 被回收誤用
    if size not in _font_cache:
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None
        for path in FONT_CANDIDATES:
            if os.path.exists(path):
                try:
                    font = ImageFont.truetype(path, size=size)
                    break
                except OSError:
                    continue
        _font_cache[size] = font or ImageFont.load_default()
    return _font_cache[size]


_emoji_font: ImageFont.FreeTypeFont | None = None
_emoji_font_loaded = False


def _load_emoji_font() -> ImageFont.FreeTypeFont | None:
    """載入彩色 emoji 字型（點陣尺寸固定），沒有可用字型時回 None。"""
    global _emoji_font, _emoji_font_loaded
    if not _emoji_font_loaded:
        _emoji_font_loaded = True
        for path in EMOJI_FONT_CANDIDATES:
            if not os.path.exists(path):
                continue
            try:
                _emoji_font = ImageFont.truetype(path, EMOJI_BITMAP_SIZE)
                break
            except OSError:
                continue
    return _emoji_font


_notdef_cache: dict[tuple, bytes] = {}


def _has_glyph(font: ImageFont.FreeTypeFont, ch: str) -> bool:
    """用 mask 與 U+FFFF（notdef）比對，判斷字型是否真的有這個字的字形。"""
    key = (id(font), ch)
    if key in _notdef_cache:
        return _notdef_cache[key]
    try:
        notdef_key = (id(font), "\uFFFF")
        if notdef_key not in _notdef_cache:
            m = font.getmask("\uFFFF")
            _notdef_cache[notdef_key] = (m.size, bytes(m))
        m = font.getmask(ch)
        result = (m.size, bytes(m)) != _notdef_cache[notdef_key]
    except Exception:
        result = True
    _notdef_cache[key] = result
    return result


def _is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2B00 <= cp <= 0x2BFF
        or cp in (0x2728, 0x2764, 0x2049, 0x203C)
    )


_emoji_glyph_cache: dict[tuple[str, int], Image.Image] = {}


def _draw_emoji(img: Image.Image, xy: tuple[int, int], ch: str, size: int) -> int:
    """把彩色 emoji 貼到 img，回傳實際佔用的寬度（找不到字型時回 0）。"""
    key = (ch, size)
    glyph = _emoji_glyph_cache.get(key)
    if glyph is None:
        ef = _load_emoji_font()
        if ef is None:
            return 0
        pad = 8
        tmp = Image.new("RGBA", (EMOJI_BITMAP_SIZE + pad * 2, EMOJI_BITMAP_SIZE + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((pad, pad), ch, font=ef, embedded_color=True)
        bbox = tmp.getbbox()
        if not bbox:
            return 0
        raw = tmp.crop(bbox)
        # 縮放到與目標字級相符
        ratio = size / EMOJI_BITMAP_SIZE
        target_w = max(1, int(raw.width * ratio))
        target_h = max(1, int(raw.height * ratio))
        glyph = raw.resize((target_w, target_h), Image.LANCZOS)
        _emoji_glyph_cache[key] = glyph
    x, y = xy
    img.paste(glyph, (x, y + size - glyph.height), glyph)
    return glyph.width + 4


def _draw_text(
    img: Image.Image,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill,
    size: int,
) -> None:
    """逐字繪製：emoji 用彩色字型，其餘用主字型，避免 tofu（▯）。"""
    draw = ImageDraw.Draw(img)
    x, y = xy
    buf = ""
    for ch in text:
        needs_emoji = isinstance(font, ImageFont.FreeTypeFont) and _is_emoji(ch) and not _has_glyph(font, ch)
        if needs_emoji:
            if buf:
                draw.text((x, y), buf, font=font, fill=fill)
                x += int(draw.textlength(buf, font=font))
                buf = ""
            adv = _draw_emoji(img, (x, y), ch, size)
            x += adv if adv else int(draw.textlength(ch, font=font))
        else:
            buf += ch
    if buf:
        draw.text((x, y), buf, font=font, fill=fill)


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

    _draw_text(img, (70, 56), f"今日{cfg.name}話題 · Daily Prompt", f_title, accent, 34)

    y = 122
    for line in textwrap.wrap(topic, width=32)[:3]:
        _draw_text(img, (70, y), line, f_sub, (240, 242, 248), 24)
        y += 36

    y += 18
    draw.line([(70, y), (w - 64, y)], fill=(65, 72, 88), width=2)
    y += 24

    for idx, q in enumerate(questions[:2], start=1):
        prefix = f"Q{idx}. "
        wrapped = textwrap.wrap(prefix + q, width=38)[:2]
        for line in wrapped:
            _draw_text(img, (70, y), line, f_body, (205, 212, 226), 21)
            y += 32
        y += 12

    _draw_text(img, (70, h - 72), "直接回覆或進討論串作答即可賺積分 ✨", f_body, (140, 150, 170), 21)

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

    _draw_text(img, (54, 48), title, f_title, (250, 204, 21), 32)
    draw.line([(54, 102), (w - 54, 102)], fill=(70, 76, 92), width=2)

    medals = ["🥇", "🥈", "🥉"]
    y = 122
    if not rows:
        _draw_text(img, (54, y), "目前還沒有紀錄，快來回覆今日題目搶頭香！", f_row, (190, 198, 214), 22)
    else:
        for i, r in enumerate(rows, start=1):
            badge = f"#{i}" if i > 3 else medals[i - 1]
            name = (r["display_name"] or "Learner")[:18]
            pts = r["points"]
            streak = r["streak_days"]
            _draw_text(img, (54, y), f"{badge}  {name}", f_row, (240, 242, 248), 22)
            _draw_text(img, (w - 280, y), f"{pts} pts  ·  {streak}d", f_row, (147, 197, 253), 22)
            y += 52

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf
