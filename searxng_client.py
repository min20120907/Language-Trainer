import logging

import httpx

from config import LANG_CONFIG, SEARXNG_URL

logger = logging.getLogger(__name__)


async def fetch_topics(lang: str, max_results: int = 3) -> list[str]:
    """從本機 SearXNG 抓取精簡標題，失敗或未設定時靜默回傳空清單。"""
    if not SEARXNG_URL:
        return []

    cfg = LANG_CONFIG[lang]
    params = {
        "q": cfg.searxng_query,
        "format": "json",
        "language": cfg.searxng_lang,
        "categories": "news,general",
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"{SEARXNG_URL}/search", params=params)
            resp.raise_for_status()
            data = resp.json()
            results = data.get("results", [])[:max_results]
            snippets = []
            for item in results:
                title = (item.get("title") or "").strip()
                if title:
                    snippets.append(title[:80])
            return snippets
    except Exception as exc:
        logger.warning("SearXNG fetch failed (%s): %s", lang, exc)
        return []
