import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import aiosqlite

from config import DB_PATH, TIMEZONE

TZ = ZoneInfo(TIMEZONE)

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    total_points INTEGER NOT NULL DEFAULT 0,
    streak_days INTEGER NOT NULL DEFAULT 0,
    last_active_date TEXT
);

CREATE TABLE IF NOT EXISTS user_lang_stats (
    user_id TEXT NOT NULL,
    lang TEXT NOT NULL,
    points INTEGER NOT NULL DEFAULT 0,
    streak_days INTEGER NOT NULL DEFAULT 0,
    last_active_date TEXT,
    PRIMARY KEY (user_id, lang),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS daily_prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_date TEXT NOT NULL,
    lang TEXT NOT NULL,
    topic TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    message_id TEXT,
    thread_id TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_daily_prompts_date_lang
    ON daily_prompts (prompt_date, lang);
CREATE INDEX IF NOT EXISTS idx_daily_prompts_thread
    ON daily_prompts (thread_id);

CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    lang TEXT NOT NULL,
    prompt_id INTEGER,
    thread_id TEXT,
    user_msg TEXT NOT NULL,
    bot_reply TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    verdict TEXT NOT NULL DEFAULT 'chat',
    model_used TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_interactions_thread
    ON interactions (thread_id, id DESC);

CREATE TABLE IF NOT EXISTS news_digests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest_date TEXT NOT NULL,
    lang TEXT NOT NULL,
    headline TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_news_digests_lang
    ON news_digests (lang, id DESC);
"""


def _today_str() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def _yesterday_str() -> str:
    return (datetime.now(TZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def _now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


async def init_db() -> None:
    parent = os.path.dirname(DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA_SQL)
        await db.commit()


async def save_daily_prompt(
    lang: str,
    topic: str,
    questions: list[str],
    message_id: str | None = None,
    thread_id: str | None = None,
) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            """
            INSERT INTO daily_prompts (prompt_date, lang, topic, questions_json, message_id, thread_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _today_str(),
                lang,
                topic,
                json.dumps(questions, ensure_ascii=False),
                message_id,
                thread_id,
                _now_iso(),
            ),
        )
        await db.commit()
        return cur.lastrowid


async def update_prompt_ids(prompt_id: int, message_id: str, thread_id: str | None) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE daily_prompts SET message_id = ?, thread_id = ? WHERE id = ?",
            (message_id, thread_id, prompt_id),
        )
        await db.commit()


async def get_prompt_by_thread(thread_id: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM daily_prompts WHERE thread_id = ? ORDER BY id DESC LIMIT 1",
            (thread_id,),
        )
        row = await cur.fetchone()
        if not row:
            return None
        data = dict(row)
        data["questions"] = json.loads(data["questions_json"])
        return data


async def get_latest_prompt_for_lang(lang: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM daily_prompts WHERE lang = ? ORDER BY id DESC LIMIT 1",
            (lang,),
        )
        row = await cur.fetchone()
        if not row:
            return None
        data = dict(row)
        data["questions"] = json.loads(data["questions_json"])
        return data


async def get_recent_thread_history(thread_id: str, limit: int = 2) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT user_msg, bot_reply
            FROM interactions
            WHERE thread_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (thread_id, limit),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in reversed(rows)]


async def get_recent_lang_history(lang: str, limit: int = 6) -> list[dict]:
    """該語種最近的互動（不分討論串），讓頻道內的對話也有上下文。"""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT user_msg, bot_reply, created_at
            FROM interactions
            WHERE lang = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (lang, limit),
        )
        rows = list(await cur.fetchall())
        return [dict(r) for r in reversed(rows)]


async def get_recent_topics(lang: str, limit: int = 6) -> list[str]:
    """該語種最近出過的主題，用來避免每日題目重複。"""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT topic FROM daily_prompts WHERE lang = ? ORDER BY id DESC LIMIT ?",
            (lang, limit),
        )
        rows = await cur.fetchall()
        return [r[0] for r in rows if r and r[0]]


async def save_news_digest(lang: str, headline: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO news_digests (digest_date, lang, headline, created_at) VALUES (?, ?, ?, ?)",
            (_today_str(), lang, headline[:300], _now_iso()),
        )
        await db.commit()


async def get_recent_news_topics(lang: str, limit: int = 5) -> list[str]:
    """該語種最近發過的時事標題，避免新聞摘要每天重複。"""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT headline FROM news_digests WHERE lang = ? ORDER BY id DESC LIMIT ?",
            (lang, limit),
        )
        rows = await cur.fetchall()
        return [r[0] for r in rows if r and r[0]]


async def award_points_and_log(
    user_id: str,
    display_name: str,
    lang: str,
    prompt_id: int | None,
    thread_id: str | None,
    user_msg: str,
    bot_reply: str,
    score: int,
    verdict: str,
    model_used: str,
) -> tuple[int, int]:
    """回傳 (使用者總積分, 連續天數)。"""
    today = _today_str()
    yesterday = _yesterday_str()
    score = max(0, int(score))

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        # 更新全域 users
        cur = await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        u = await cur.fetchone()
        if u is None:
            total_points = score
            streak = 1
            await db.execute(
                """
                INSERT INTO users (user_id, display_name, total_points, streak_days, last_active_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, display_name, total_points, streak, today),
            )
        else:
            last_date = u["last_active_date"]
            if last_date == today:
                streak = u["streak_days"]
            elif last_date == yesterday:
                streak = u["streak_days"] + 1
            else:
                streak = 1
            total_points = u["total_points"] + score
            await db.execute(
                """
                UPDATE users
                SET display_name = ?, total_points = ?, streak_days = ?, last_active_date = ?
                WHERE user_id = ?
                """,
                (display_name, total_points, streak, today, user_id),
            )

        # 更新分語種 user_lang_stats
        cur = await db.execute(
            "SELECT * FROM user_lang_stats WHERE user_id = ? AND lang = ?",
            (user_id, lang),
        )
        ls = await cur.fetchone()
        if ls is None:
            await db.execute(
                """
                INSERT INTO user_lang_stats (user_id, lang, points, streak_days, last_active_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, lang, score, 1, today),
            )
        else:
            l_last = ls["last_active_date"]
            if l_last == today:
                l_streak = ls["streak_days"]
            elif l_last == yesterday:
                l_streak = ls["streak_days"] + 1
            else:
                l_streak = 1
            await db.execute(
                """
                UPDATE user_lang_stats
                SET points = ?, streak_days = ?, last_active_date = ?
                WHERE user_id = ? AND lang = ?
                """,
                (ls["points"] + score, l_streak, today, user_id, lang),
            )

        # 寫入互動紀錄
        await db.execute(
            """
            INSERT INTO interactions
                (user_id, lang, prompt_id, thread_id, user_msg, bot_reply, score, verdict, model_used, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                lang,
                prompt_id,
                thread_id,
                user_msg,
                bot_reply,
                score,
                verdict,
                model_used,
                _now_iso(),
            ),
        )
        await db.commit()
        return total_points, streak


async def get_leaderboard(lang: str | None = None, limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if lang:
            cur = await db.execute(
                """
                SELECT u.user_id, u.display_name, s.points AS points, s.streak_days AS streak_days
                FROM user_lang_stats s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.lang = ?
                ORDER BY s.points DESC, s.streak_days DESC
                LIMIT ?
                """,
                (lang, limit),
            )
        else:
            cur = await db.execute(
                """
                SELECT user_id, display_name, total_points AS points, streak_days
                FROM users
                ORDER BY total_points DESC, streak_days DESC
                LIMIT ?
                """,
                (limit,),
            )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def get_last_interaction(user_id: str, lang: str | None = None) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if lang:
            cur = await db.execute(
                """
                SELECT * FROM interactions
                WHERE user_id = ? AND lang = ?
                ORDER BY id DESC LIMIT 1
                """,
                (user_id, lang),
            )
        else:
            cur = await db.execute(
                "SELECT * FROM interactions WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
        row = await cur.fetchone()
        return dict(row) if row else None
