import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class LangConfig:
    code: str
    name: str
    emoji: str
    channel_id: int
    searxng_lang: str
    searxng_query: str
    edge_voice: str
    use_irodori: bool
    focus: str
    accent_hex: str


def _env_int(key: str, default: int = 0) -> int:
    val = os.getenv(key, "").strip()
    try:
        return int(val)
    except ValueError:
        return default


DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

# Google 模型梯次：穩定優先（實測 gemma-4-26b/31b 幾乎每次 503，排最後），quota/503/429 就往下丟一層。
# 逗號分隔；設 GEMINI_MODEL_LADDER 可完整覆寫，否則用此預設順序。
_DEFAULT_LADDER = (
    "gemini-3.1-flash-lite,gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-3.6-flash,"
    "gemini-3.8-flash,gemini-helium,gemini-4-hydrogen,gemma-4-26b-a4b-it,gemma-4-31b-it"
)
GEMINI_MODEL_LADDER: list[str] = [
    m.strip() for m in os.getenv("GEMINI_MODEL_LADDER", _DEFAULT_LADDER).split(",") if m.strip()
]
# quota 還很多時不要碰本機模型：只有整條 Gemini 梯次都失敗（全部冷卻/逾時）才 fallback。
# 設 LOCAL_FALLBACK_ONLY_WHEN_GEMINI_DOWN=false 可回到「單次 Gemini 失敗就用本機」。
LOCAL_FALLBACK_ONLY_WHEN_GEMINI_DOWN = (
    os.getenv("LOCAL_FALLBACK_ONLY_WHEN_GEMINI_DOWN", "true").lower() == "true"
)

# 本機 llama-swap / LiteLLM OpenAI 相容端點
LOCAL_LLM_URL = os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:8090/v1").rstrip("/")
LOCAL_LLM_API_KEY = os.getenv("LOCAL_LLM_API_KEY", "local").strip()
LOCAL_MODEL_LONG = os.getenv("LOCAL_MODEL_LONG", "qwen3.8-27b").strip()
LOCAL_MODEL_FALLBACK = os.getenv("LOCAL_MODEL_FALLBACK", "inkling-2-mini").strip()
# 本機模型是 thinking 模型時，長解析會把 token 全花在 reasoning（實測 max_tokens=900 → content 常被截斷或空）。
# 用 chat_template_kwargs 關掉 thinking（llama.cpp --jinja 支援 enable_thinking），可設 LOCAL_DISABLE_THINKING=false 取消。
LOCAL_DISABLE_THINKING = os.getenv("LOCAL_DISABLE_THINKING", "true").lower() == "true"
# 一次 LLM 呼叫最多等多久（秒）
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "60"))
# 同一個討論串送給模型的最近對話筆數
HISTORY_LIMIT = _env_int("HISTORY_LIMIT", 6)
# 每日新題時，送給模型參考的最近主題（避免話題重複）
RECENT_TOPICS_LIMIT = _env_int("RECENT_TOPICS_LIMIT", 6)

# 本機 SearXNG（留空則略過連網抓題）
SEARXNG_URL = os.getenv("SEARXNG_URL", "").rstrip("/")

# 本機 Irodori-TTS（日文專用；留空或連線失敗時自動 fallback 到 edge-tts）
IRODORI_TTS_URL = os.getenv("IRODORI_TTS_URL", "").rstrip("/")
IRODORI_VOICE = os.getenv("IRODORI_VOICE", "default").strip()
# irodori-cpu serve 的 model id（如 irodori-tts-v5-mf）；舊式 server 用 irodori-tts
IRODORI_MODEL = os.getenv("IRODORI_MODEL", "irodori-tts").strip()

# 常駐 Webhook 服務（FastAPI）
WEBHOOK_HOST = os.getenv("WEBHOOK_HOST", "0.0.0.0").strip()
WEBHOOK_PORT = _env_int("WEBHOOK_PORT", 8765)
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

# SQLite 與排程設定
DB_PATH = os.getenv("DB_PATH", "data/polyglot_bot.db").strip()
TIMEZONE = os.getenv("TIMEZONE", "Asia/Taipei").strip()
DAILY_HOUR = _env_int("DAILY_HOUR", 8)
DAILY_MINUTE = _env_int("DAILY_MINUTE", 0)
# 當地新聞摘要（每日一次）
NEWS_HOUR = _env_int("NEWS_HOUR", 18)
NEWS_MINUTE = _env_int("NEWS_MINUTE", 30)
ENABLE_TTS_DAILY = os.getenv("ENABLE_TTS_DAILY", "true").lower() == "true"
ENABLE_IMAGE_CARDS = os.getenv("ENABLE_IMAGE_CARDS", "true").lower() == "true"

LANG_CONFIG: dict[str, LangConfig] = {
    "en": LangConfig(
        code="en",
        name="英語",
        emoji="🇺🇸",
        channel_id=_env_int("CHANNEL_EN"),
        searxng_lang="en",
        searxng_query="interesting culture technology news",
        edge_voice=os.getenv("TTS_VOICE_EN", "en-US-AvaMultilingualNeural").strip(),
        use_irodori=False,
        focus="自然口語、片語動詞與道地搭配，避免中式英文",
        accent_hex="#3B82F6",
    ),
    "ja": LangConfig(
        code="ja",
        name="日語",
        emoji="🇯🇵",
        channel_id=_env_int("CHANNEL_JA"),
        searxng_lang="ja",
        searxng_query="日本 暮らし トレンド 話題",
        edge_voice=os.getenv("TTS_VOICE_JA", "ja-JP-NanamiNeural").strip(),
        use_irodori=True,
        focus="敬語層級、助詞與語感辨析，並留意漢字讀音",
        accent_hex="#EC4899",
    ),
    "de": LangConfig(
        code="de",
        name="德語",
        emoji="🇩🇪",
        channel_id=_env_int("CHANNEL_DE"),
        searxng_lang="de",
        searxng_query="Deutschland Alltag Kultur Thema",
        edge_voice=os.getenv("TTS_VOICE_DE", "de-DE-SeraphinaMultilingualNeural").strip(),
        use_irodori=False,
        focus="格變化（Nominativ/Akkusativ/Dativ）與動詞語序",
        accent_hex="#F59E0B",
    ),
    "ko": LangConfig(
        code="ko",
        name="韓語",
        emoji="🇰🇷",
        channel_id=_env_int("CHANNEL_KO"),
        searxng_lang="ko",
        searxng_query="한국 일상 문화 화제",
        edge_voice=os.getenv("TTS_VOICE_KO", "ko-KR-SunHiNeural").strip(),
        use_irodori=False,
        focus="敬語／半語一致性、助詞用法與日常自然表達",
        accent_hex="#10B981",
    ),
}

CHANNEL_TO_LANG: dict[int, str] = {
    cfg.channel_id: code for code, cfg in LANG_CONFIG.items() if cfg.channel_id > 0
}
