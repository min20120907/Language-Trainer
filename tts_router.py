import logging
import os
import tempfile

import edge_tts
import httpx

from config import IRODORI_MODEL, IRODORI_TTS_URL, IRODORI_VOICE, LANG_CONFIG

logger = logging.getLogger(__name__)


async def _synthesize_edge(text: str, voice: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    communicate = edge_tts.Communicate(text=text, voice=voice)
    await communicate.save(path)
    return path


async def _synthesize_irodori(text: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    payload = {
        "model": IRODORI_MODEL,
        "input": text,
        "voice": IRODORI_VOICE,
        "response_format": "wav",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(f"{IRODORI_TTS_URL}/v1/audio/speech", json=payload)
        resp.raise_for_status()
        with open(path, "wb") as f:
            f.write(resp.content)
    return path


async def synthesize_speech(
    lang: str, text: str, tts_kana: str = ""
) -> str | None:
    """回傳暫存音檔路徑（呼叫端上傳完後應刪除）。
    預設全語種先走 edge-tts；若設定 IRODORI_TTS_URL 且為日文，優先使用 Irodori-TTS。
    """
    content = (tts_kana if lang == "ja" and tts_kana else text).strip()
    if not content:
        return None

    cfg = LANG_CONFIG[lang]
    if cfg.use_irodori and IRODORI_TTS_URL:
        try:
            return await _synthesize_irodori(content)
        except Exception as exc:
            logger.warning("Irodori-TTS unavailable, falling back to edge-tts: %s", exc)

    try:
        return await _synthesize_edge(text.strip(), cfg.edge_voice)
    except Exception as exc:
        logger.warning("edge-tts failed (%s): %s", lang, exc)
        return None
