import json
import logging
import re
import time

import httpx

from config import (
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GEMINI_MODEL_LADDER,
    LANG_CONFIG,
    LLM_TIMEOUT,
    LOCAL_DISABLE_THINKING,
    LOCAL_FALLBACK_ONLY_WHEN_GEMINI_DOWN,
    LOCAL_LLM_API_KEY,
    LOCAL_LLM_URL,
    LOCAL_MODEL_FALLBACK,
    LOCAL_MODEL_LONG,
)

logger = logging.getLogger(__name__)

DEEP_TRIGGER_KEYWORDS = ("詳細", "解釋", "為什麼", "文法", "展開", "比較", "細節")

# 這些狀態代表「這一層暫時不能用」，換下一層；其他錯誤（如 400 參數錯）也換層但不重試同層。
_LADDERABLE_STATUS = {429, 500, 503, 504}
# 每層最多嘗試幾次（含第一次）
_ATTEMPTS_PER_MODEL = 2
# 每層最多等幾秒（Gemini 免費層偶爾卡住，避免整個 bot 卡死）
_GEMINI_TIMEOUT = min(LLM_TIMEOUT, 30.0)
# 同一層連續失敗（503/429）後暫時跳過，不要在每一則訊息都重試壞掉的層
_MODEL_COOLDOWN_SEC = 600
_model_cooldown: dict[str, float] = {}


def _in_cooldown(model: str) -> float:
    """回傳剩餘冷卻秒數（0 = 可用）。"""
    until = _model_cooldown.get(model, 0)
    return max(0.0, until - time.time())


def _start_cooldown(model: str, reason: str) -> None:
    _model_cooldown[model] = time.time() + _MODEL_COOLDOWN_SEC
    logger.info("Gemini %s 冷卻 %ds（%s）", model, _MODEL_COOLDOWN_SEC, reason[:60])


def _extract_json_block(text: str) -> dict:
    """從 LLM 文字輸出安全解析 JSON（容忍 markdown 圍欄與前後雜訊）。"""
    text = (text or "").strip()
    text = re.sub(r"```(?:json)?", "", text).replace("```", "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _gemini_unavailable() -> bool:
    """整條 Gemini 梯次都在冷卻 → 才真的算『Gemini 不可用』。"""
    ladder = GEMINI_MODEL_LADDER or [GEMINI_MODEL]
    return bool(ladder) and all(_in_cooldown(m) > 0 for m in ladder)


async def _call_gemini_json(prompt: str, max_output_tokens: int = 600) -> tuple[str, str]:
    """依 GEMINI_MODEL_LADDER 逐層嘗試，回傳 (raw_text, model_used)。

    429/500/503/504 或空回覆 → 換下一層；全部失敗才丟最後一個例外，
    讓呼叫端 fallback 到本機模型。
    """
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not configured")

    ladder = GEMINI_MODEL_LADDER or [GEMINI_MODEL]
    last_exc: Exception | None = None
    skipped = [m for m in ladder if _in_cooldown(m)]
    if skipped:
        logger.info("Gemini ladder: 跳過冷卻中的 %s", ", ".join(skipped))
    for model in ladder:
        if _in_cooldown(model):
            continue  # 最近失敗過，冷卻中
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={GEMINI_API_KEY}"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.6,
                "maxOutputTokens": max_output_tokens,
                "responseMimeType": "application/json",
            },
        }
        for attempt in range(1, _ATTEMPTS_PER_MODEL + 1):
            try:
                async with httpx.AsyncClient(timeout=_GEMINI_TIMEOUT) as client:
                    resp = await client.post(url, json=payload)
                if resp.status_code != 200:
                    err = _err_summary(resp)
                    if resp.status_code in _LADDERABLE_STATUS:
                        logger.warning("Gemini %s → HTTP %s（%s），降一層", model, resp.status_code, err)
                        last_exc = RuntimeError(f"{model}: HTTP {resp.status_code} {err}")
                        _start_cooldown(model, err)
                        break  # 換下一層
                    # 非容量類錯誤：同層重試一次，仍失敗再換層
                    last_exc = RuntimeError(f"{model}: HTTP {resp.status_code} {err}")
                    logger.warning("Gemini %s → HTTP %s（%s），attempt %d", model, resp.status_code, err, attempt)
                    continue
                data = resp.json()
                cands = data.get("candidates") or []
                if cands and cands[0].get("finishReason") == "MAX_TOKENS":
                    # 輸出被 maxOutputTokens 截斷 → JSON 一定不完整，直接換下一層
                    last_exc = RuntimeError(f"{model}: truncated (MAX_TOKENS)")
                    logger.warning("Gemini %s 輸出被截斷（MAX_TOKENS），降一層", model)
                    break
                parts = (cands[0].get("content", {}).get("parts") if cands else None) or []
                text = "".join(p.get("text", "") for p in parts)
                if not text.strip():
                    # thinking 模型可能把 token 全花在推理上，回空字串 → 當作失敗換層
                    last_exc = RuntimeError(f"{model}: empty text (thinking budget consumed output)")
                    logger.warning("Gemini %s 回空文字（thinking？），降一層", model)
                    break
                if model != ladder[0]:
                    logger.info("Gemini ladder: 使用第 %d 層 %s", ladder.index(model) + 1, model)
                return text, model
            except Exception as exc:  # 網路錯誤等
                last_exc = exc
                logger.warning("Gemini %s 例外（attempt %d）：%s", model, attempt, exc)
                continue
    raise last_exc or RuntimeError("Gemini ladder exhausted")


def _err_summary(resp: httpx.Response) -> str:
    try:
        e = resp.json().get("error", {})
        return f"{e.get('status', '')}: {e.get('message', '')[:80]}"
    except Exception:
        return resp.text[:80]


async def _call_local_openai(
    system_prompt: str,
    user_prompt: str,
    model: str,
    max_tokens: int = 800,
    json_mode: bool = False,
) -> str:
    headers = {"Authorization": f"Bearer {LOCAL_LLM_API_KEY}"}
    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.5,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if LOCAL_DISABLE_THINKING:
        # thinking 模型會把 max_tokens 全花在 reasoning，content 常為空或被截斷
        payload["chat_template_kwargs"] = {"enable_thinking": False}

    async with httpx.AsyncClient(timeout=LLM_TIMEOUT) as client:
        resp = await client.post(
            f"{LOCAL_LLM_URL}/chat/completions", headers=headers, json=payload
        )
        resp.raise_for_status()
        data = resp.json()
        msg = data["choices"][0]["message"]
        content = (msg.get("content") or "").strip()
        if not content and not json_mode:
            # 有些 thinking 模型即使關了 thinking 仍只回 reasoning_content；
            # JSON 模式不能拿 reasoning 充數（它不是 JSON）
            content = (msg.get("reasoning_content") or "").strip()
        return content


async def generate_daily_bundle(
    news_by_lang: dict[str, list[str]],
    target_langs: list[str] | None = None,
    recent_topics: dict[str, list[str]] | None = None,
) -> tuple[dict[str, dict], str]:
    """一次打包多語種出題以節省 Gemini 免費額度，失敗則 fallback 本機模型。

    ``recent_topics`` 是各語種最近出過的主題，用來避免每天重複同類話題。
    """
    langs = target_langs or list(LANG_CONFIG.keys())
    context_lines = []
    for code in langs:
        cfg = LANG_CONFIG[code]
        news = " / ".join(news_by_lang.get(code, [])) or "無（請自行出生活實用話題）"
        past = "、".join((recent_topics or {}).get(code, [])[:6])
        avoid = f"（最近已出過，請換新角度：{past}）" if past else ""
        context_lines.append(
            f"- {code}（{cfg.name}，重點：{cfg.focus}）參考關鍵字：{news}{avoid}"
        )

    prompt = (
        "你是多語學習社群助教，請用繁體中文解說，一次產生以下語種的今日早安學習題。\n"
        "每個語種包含：topic（一句吸引人的聊天話題，目標語＋簡短繁中提示）、"
        "questions（2題短問答/造句題陣列）、tts_text（一句適合朗讀的目標語例句）、"
        "tts_kana（僅 ja 需要純假名讀音，其他語種留空字串）。\n"
        "只回傳合法 JSON，鍵名為語種代碼。\n"
        "語種清單：\n" + "\n".join(context_lines)
        + "\n只輸出 JSON 物件本身，不要任何說明文字。"
    )

    try:
        raw, used = await _call_gemini_json(prompt, max_output_tokens=1100)
        return _extract_json_block(raw), used
    except Exception as exc:
        logger.warning("Gemini daily bundle failed, falling back to local LLM: %s", exc)
        sys_p = "你只輸出合法 JSON，所有中文解說必須使用台灣繁體中文。"
        raw = await _call_local_openai(
            sys_p, prompt, model=LOCAL_MODEL_LONG, max_tokens=1200, json_mode=True
        )
        return _extract_json_block(raw), LOCAL_MODEL_LONG


async def generate_news_bundle(
    news_by_lang: dict[str, list[str]],
    target_langs: list[str] | None = None,
    recent_topics: dict[str, list[str]] | None = None,
) -> tuple[dict[str, dict], str]:
    """把搜到的當地新聞關鍵字整理成各語種的「時事學習」小卡（JSON）。

    每語種回傳：headline（目標語標題）、summary（2-3 句目標語摘要）、
    vocab（3 個單字：word/reading/meaning）、question（一句討論題）。
    """
    langs = target_langs or list(LANG_CONFIG.keys())
    lines = []
    for code in langs:
        cfg = LANG_CONFIG[code]
        news = " / ".join(news_by_lang.get(code, [])) or "無（請出一般生活時事話題）"
        past = "、".join((recent_topics or {}).get(code, [])[:5])
        avoid = f"（避免重複：{past}）" if past else ""
        lines.append(f"- {code}（{cfg.name}）：新聞關鍵字：{news}{avoid}")

    prompt = (
        "你是多語學習社群助教。以下是各語種當地的新聞關鍵字，請為每個語種挑 1-2 則，"
        "寫成給學習者看的時事小卡。\n"
        "每個語種輸出一個 JSON 物件，鍵為語種代碼，值含：\n"
        "  headline：用該語言寫的一句話標題（不要翻譯成中文）\n"
        "  summary：用該語言寫 2-3 句摘要（簡短、適合中級學習者）\n"
        "  vocab：3 個單字的陣列，每個含 word（該語言）、reading（讀音，中文或羅馬字皆可）、"
        "meaning（繁體中文解釋）\n"
        "  question：用該語言寫一句討論題，鼓勵學員分享看法\n"
        "只回傳合法 JSON，不要 markdown。中文說明一律台灣繁體中文。\n"
        "語種清單：\n" + "\n".join(lines)
    )

    try:
        raw, used = await _call_gemini_json(prompt, max_output_tokens=1400)
        return _extract_json_block(raw), used
    except Exception as exc:
        logger.warning("Gemini news bundle failed, falling back to local LLM: %s", exc)
        sys_p = "你只輸出合法 JSON，所有中文解說必須使用台灣繁體中文。"
        raw = await _call_local_openai(
            sys_p, prompt, model=LOCAL_MODEL_LONG, max_tokens=1600, json_mode=True
        )
        return _extract_json_block(raw), LOCAL_MODEL_LONG


async def grade_reply(
    lang: str,
    topic: str,
    questions: list[str],
    history: list[dict],
    user_msg: str,
) -> tuple[dict, str]:
    """評估學員回覆、給分並產生『延伸話題』，避免對話中斷。"""
    cfg = LANG_CONFIG[lang]
    hist_text = ""
    if history:
        hist_text = "\n".join(
            f"學員：{h['user_msg'][:120]}\n助教：{h['bot_reply'][:120]}" for h in history
        )

    prompt = (
        f"你是{cfg.name}學習群組助教（重點：{cfg.focus}）。全部中文請用台灣繁體中文。\n"
        f"今日主題：{topic}\n題目：{' | '.join(questions)}\n"
        f"{('最近對話：' + chr(10) + hist_text + chr(10)) if hist_text else ''}"
        f"學員最新回覆：{user_msg}\n\n"
        "請回傳精簡 JSON：\n"
        "{\n"
        '  "score": 5到30的整數（參與5、部分正確10-15、自然又正確20-30）,\n'
        '  "verdict": "great" | "partial" | "encourage",\n'
        '  "feedback": "1-2句具體肯定或溫柔修正（若錯要給提示，絕對不要句點對話）",\n'
        '  "follow_up": "1句自然延伸話題的提問，鼓勵學員繼續說",\n'
        '  "tts_text": "一句最適合示範朗讀的目標語修正例句（短句）",\n'
        '  "tts_kana": "若為 ja 請填純假名讀音，否則留空",\n'
        '  "needs_deep_explain": true或false\n'
        "}"
    )

    try:
        raw, used = await _call_gemini_json(prompt, max_output_tokens=480)
        return _extract_json_block(raw), used
    except Exception as exc:
        # quota 還很多時不要碰本機：Gemini 只是這一則失敗（例如 JSON 截斷）就往上丟，
        # 由呼叫端回一則友善訊息；只有整條梯次都不可用才用本機。
        if LOCAL_FALLBACK_ONLY_WHEN_GEMINI_DOWN and not _gemini_unavailable():
            raise
        logger.warning("Gemini grade failed, falling back to local model: %s", exc)
        sys_p = "你是溫柔鼓勵型的語言助教，只回傳合法 JSON，中文一律使用台灣繁體中文。"
        raw = await _call_local_openai(
            sys_p, prompt, model=LOCAL_MODEL_FALLBACK, max_tokens=600, json_mode=True
        )
        try:
            return _extract_json_block(raw), LOCAL_MODEL_FALLBACK
        except Exception as exc2:
            # 本機模型回了不是 JSON 的文字：降級成「只給回饋」，不要讓整個 on_message 掛掉
            logger.warning("Local grade reply was not JSON (%s) — degrading to plain feedback", exc2)
            fallback = {
                "score": 5, "verdict": "encourage",
                "feedback": (raw or "很棒的嘗試！")[:300],
                "follow_up": "你要不要再多補充一句你的想法？",
                "tts_text": "", "tts_kana": "", "needs_deep_explain": False,
            }
            return fallback, LOCAL_MODEL_FALLBACK


def should_use_deep_explain(user_msg: str, result: dict) -> bool:
    if result.get("needs_deep_explain"):
        return True
    if len(user_msg) >= 80:
        return True
    return any(kw in user_msg for kw in DEEP_TRIGGER_KEYWORDS)


async def generate_deep_explanation(lang: str, user_msg: str, brief_feedback: str) -> tuple[str, str]:
    """需要長解析時固定導流到本機模型，零 Gemini token 消耗。"""
    cfg = LANG_CONFIG[lang]
    sys_p = (
        f"你是{cfg.name}家教，請全程使用台灣繁體中文（嚴禁簡體字）。"
        "語氣親切鼓勵，最後用 1 句輕鬆問題邀請學員繼續練習。"
    )
    user_p = (
        f"學員句子：{user_msg}\n初步回饋：{brief_feedback}\n"
        "請用條列方式補充：1) 關鍵文法/語感解析 2) 2個更道地的說法對照 3) 延伸練習提問。"
    )
    text = await _call_local_openai(
        sys_p, user_p, model=LOCAL_MODEL_LONG, max_tokens=1400, json_mode=False
    )
    if not text:
        # 空回覆時換備援模型再試一次（實測 thinking 模型容易把額度燒在 reasoning）
        text = await _call_local_openai(
            sys_p, user_p, model=LOCAL_MODEL_FALLBACK, max_tokens=1400, json_mode=False
        )
        if text:
            return text.strip(), LOCAL_MODEL_FALLBACK
        raise RuntimeError("本機模型回覆為空（thinking 額度用盡？）")
    return text.strip(), LOCAL_MODEL_LONG
