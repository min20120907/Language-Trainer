import asyncio
import logging
import os

import discord
import uvicorn
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from discord import app_commands
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

import card_maker
import db
import llm_router
import searxng_client
import tts_router
from config import (
    CHANNEL_TO_LANG,
    DAILY_HOUR,
    DAILY_MINUTE,
    DISCORD_BOT_TOKEN,
    ENABLE_IMAGE_CARDS,
    ENABLE_TTS_DAILY,
    LANG_CONFIG,
    TIMEZONE,
    WEBHOOK_HOST,
    WEBHOOK_PORT,
    WEBHOOK_SECRET,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("polyglot-bot")

intents = discord.Intents.default()
intents.message_content = True


class PolyglotBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.scheduler = AsyncIOScheduler(timezone=TIMEZONE)

    async def setup_hook(self) -> None:
        await db.init_db()
        await self.tree.sync()
        self.scheduler.add_job(
            post_daily_prompts,
            CronTrigger(hour=DAILY_HOUR, minute=DAILY_MINUTE, timezone=TIMEZONE),
            id="daily_prompts",
            replace_existing=True,
        )
        self.scheduler.start()
        logger.info("DB initialized & daily cron scheduled at %02d:%02d %s", DAILY_HOUR, DAILY_MINUTE, TIMEZONE)

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (id=%s)", self.user, self.user.id)


bot = PolyglotBot()
app = FastAPI(title="Polyglot Discord Bot Webhook")


async def _cleanup_file(path: str | None) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


async def post_daily_prompts(target_langs: list[str] | None = None) -> dict[str, str]:
    langs = [
        code
        for code in (target_langs or list(LANG_CONFIG.keys()))
        if code in LANG_CONFIG and LANG_CONFIG[code].channel_id > 0
    ]
    if not langs:
        logger.warning("No valid language channels configured.")
        return {}

    news_by_lang = {}
    for code in langs:
        news_by_lang[code] = await searxng_client.fetch_topics(code, max_results=3)

    bundle, model_used = await llm_router.generate_daily_bundle(news_by_lang, langs)
    posted: dict[str, str] = {}

    for code in langs:
        cfg = LANG_CONFIG[code]
        channel = bot.get_channel(cfg.channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(cfg.channel_id)
            except Exception as exc:
                logger.error("Cannot fetch channel for %s: %s", code, exc)
                continue

        item = bundle.get(code)
        if not isinstance(item, dict):
            continue

        topic = item.get("topic", "今天來聊聊你的日常吧！")
        questions = item.get("questions", [])[:2]
        tts_text = item.get("tts_text", "")
        tts_kana = item.get("tts_kana", "")

        embed = discord.Embed(
            title=f"{cfg.emoji} 今日{cfg.name}話題與練習",
            description=f"**話題：** {topic}",
            color=int(cfg.accent_hex.lstrip("#"), 16),
        )
        for i, q in enumerate(questions, start=1):
            embed.add_field(name=f"Q{i}", value=q, inline=False)
        embed.set_footer(text=f"直接進討論串回覆賺積分 · model: {model_used}")

        files: list[discord.File] = []
        audio_path = None
        if ENABLE_IMAGE_CARDS:
            card_buf = card_maker.make_daily_card(code, topic, questions)
            files.append(discord.File(card_buf, filename=f"daily_{code}.png"))
            embed.set_image(url=f"attachment://daily_{code}.png")

        if ENABLE_TTS_DAILY and tts_text:
            audio_path = await tts_router.synthesize_speech(code, tts_text, tts_kana)
            if audio_path:
                ext = os.path.splitext(audio_path)[1]
                files.append(discord.File(audio_path, filename=f"sample_{code}{ext}"))

        try:
            prompt_id = await db.save_daily_prompt(code, topic, questions)
            msg = await channel.send(embed=embed, files=files)
            thread = await msg.create_thread(
                name=f"{cfg.emoji} {cfg.name}練習討論串", auto_archive_duration=1440
            )
            await db.update_prompt_ids(prompt_id, str(msg.id), str(thread.id))
            posted[code] = str(msg.id)
        finally:
            await _cleanup_file(audio_path)

    return posted


async def _resolve_context(message: discord.Message) -> tuple[str | None, dict | None]:
    """判斷這則訊息是否屬於 Bot 應該回應的語種與每日主題。"""
    # 1) 在 Bot 開設的 Thread 內
    if isinstance(message.channel, discord.Thread):
        prompt = await db.get_prompt_by_thread(str(message.channel.id))
        if prompt:
            return prompt["lang"], prompt

    # 2) 在指定語種頻道內，且 @mention 或 Reply Bot
    lang = CHANNEL_TO_LANG.get(message.channel.id)
    if not lang:
        return None, None

    mentioned = bot.user in message.mentions
    replied_to_bot = (
        message.reference is not None
        and isinstance(message.reference.resolved, discord.Message)
        and message.reference.resolved.author.id == bot.user.id
    )
    if mentioned or replied_to_bot:
        prompt = await db.get_latest_prompt_for_lang(lang)
        return lang, prompt

    return None, None


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author.bot or not message.content.strip():
        return

    lang, prompt = await _resolve_context(message)
    if not lang:
        return

    thread_id = str(message.channel.id) if isinstance(message.channel, discord.Thread) else None
    history = await db.get_recent_thread_history(thread_id, limit=2) if thread_id else []
    topic = prompt["topic"] if prompt else "自由對話練習"
    questions = prompt["questions"] if prompt else []
    prompt_id = prompt["id"] if prompt else None

    async with message.channel.typing():
        result, model_used = await llm_router.grade_reply(
            lang, topic, questions, history, message.content.strip()
        )
        score = int(result.get("score", 5))
        verdict = result.get("verdict", "encourage")
        feedback = result.get("feedback", "很棒的嘗試！")
        follow_up = result.get("follow_up", "你要不要再多補充一句你的想法？")
        tts_text = result.get("tts_text", "")
        tts_kana = result.get("tts_kana", "")

        deep_note = ""
        if llm_router.should_use_deep_explain(message.content, result):
            try:
                deep_text, deep_model = await llm_router.generate_deep_explanation(
                    lang, message.content.strip(), feedback
                )
                deep_note = f"\n\n**進階解析（{deep_model}）：**\n{deep_text[:1200]}"
                model_used = f"{model_used}+{deep_model}"
            except Exception as exc:
                logger.warning("Local deep explanation failed: %s", exc)

        total_pts, streak = await db.award_points_and_log(
            user_id=str(message.author.id),
            display_name=message.author.display_name,
            lang=lang,
            prompt_id=prompt_id,
            thread_id=thread_id,
            user_msg=message.content.strip(),
            bot_reply=f"{feedback} {follow_up}",
            score=score,
            verdict=verdict,
            model_used=model_used,
        )

        badge = {"great": "🌟 超棒", "partial": "👍 差一點", "encourage": "💡 繼續加油"}.get(
            verdict, "💬 回饋"
        )
        reply_text = (
            f"{badge}｜**+{score} 分**（總分 {total_pts} · 連續 {streak} 天）\n"
            f"{feedback}\n"
            f"👉 {follow_up}{deep_note}"
        )

        audio_path = await tts_router.synthesize_speech(lang, tts_text, tts_kana) if tts_text else None
        try:
            if audio_path:
                ext = os.path.splitext(audio_path)[1]
                await message.reply(
                    reply_text[:1950],
                    file=discord.File(audio_path, filename=f"pronunciation_{lang}{ext}"),
                    mention_author=False,
                )
            else:
                await message.reply(reply_text[:1950], mention_author=False)
        finally:
            await _cleanup_file(audio_path)


# ---------------- Slash Commands ---------------- #

@bot.tree.command(name="rank", description="查看榮譽榜（不填語種顯示總榜）")
@app_commands.choices(
    lang=[
        app_commands.Choice(name="總榜", value="all"),
        app_commands.Choice(name="🇺🇸 英語", value="en"),
        app_commands.Choice(name="🇯🇵 日語", value="ja"),
        app_commands.Choice(name="🇩🇪 德語", value="de"),
        app_commands.Choice(name="🇰🇷 韓語", value="ko"),
    ]
)
async def rank_cmd(interaction: discord.Interaction, lang: app_commands.Choice[str] | None = None) -> None:
    await interaction.response.defer()
    code = None if (lang is None or lang.value == "all") else lang.value
    rows = await db.get_leaderboard(lang=code, limit=10)
    title = f"🏆 {LANG_CONFIG[code].name}榮譽榜" if code else "🏆 多語總積分榮譽榜"
    if ENABLE_IMAGE_CARDS:
        buf = card_maker.make_leaderboard_card(title, rows)
        await interaction.followup.send(file=discord.File(buf, filename="leaderboard.png"))
    else:
        lines = [f"{i}. **{r['display_name']}** — {r['points']} 分（{r['streak_days']} 天）" for i, r in enumerate(rows, 1)]
        await interaction.followup.send(f"**{title}**\n" + ("\n".join(lines) or "目前還沒有紀錄。"))


@bot.tree.command(name="daily", description="手動觸發今日練習題（測試用）")
@app_commands.choices(
    lang=[
        app_commands.Choice(name="全部四語種", value="all"),
        app_commands.Choice(name="🇺🇸 英語", value="en"),
        app_commands.Choice(name="🇯🇵 日語", value="ja"),
        app_commands.Choice(name="🇩🇪 德語", value="de"),
        app_commands.Choice(name="🇰🇷 韓語", value="ko"),
    ]
)
async def daily_cmd(interaction: discord.Interaction, lang: app_commands.Choice[str] | None = None) -> None:
    await interaction.response.defer(ephemeral=True)
    targets = None if (lang is None or lang.value == "all") else [lang.value]
    posted = await post_daily_prompts(targets)
    await interaction.followup.send(f"已發送語種：{', '.join(posted.keys()) or '無'}", ephemeral=True)


@bot.tree.command(name="explain", description="用本機模型詳細解析你上一則回覆")
async def explain_cmd(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    last = await db.get_last_interaction(str(interaction.user.id))
    if not last:
        await interaction.followup.send("找不到你先前的練習紀錄喔！")
        return
    try:
        text, model_used = await llm_router.generate_deep_explanation(
            last["lang"], last["user_msg"], last["bot_reply"]
        )
        await interaction.followup.send(f"**深度解析（{model_used}）**\n{text[:1900]}")
    except Exception as exc:
        await interaction.followup.send(f"本機模型暫時無法連線：{exc}")


@bot.tree.command(name="speak", description="測試語音朗讀（edge-tts / irodori-tts）")
@app_commands.choices(
    lang=[
        app_commands.Choice(name="🇺🇸 英語", value="en"),
        app_commands.Choice(name="🇯🇵 日語", value="ja"),
        app_commands.Choice(name="🇩🇪 德語", value="de"),
        app_commands.Choice(name="🇰🇷 韓語", value="ko"),
    ]
)
async def speak_cmd(interaction: discord.Interaction, lang: app_commands.Choice[str], text: str) -> None:
    await interaction.response.defer()
    audio_path = await tts_router.synthesize_speech(lang.value, text)
    if not audio_path:
        await interaction.followup.send("語音合成失敗，請檢查設定。")
        return
    try:
        ext = os.path.splitext(audio_path)[1]
        await interaction.followup.send(
            content=f"🔊 **{LANG_CONFIG[lang.value].name}示範：** {text[:120]}",
            file=discord.File(audio_path, filename=f"speak_{lang.value}{ext}"),
        )
    finally:
        await _cleanup_file(audio_path)


# ---------------- 常駐 FastAPI Webhook ---------------- #

class TriggerPayload(BaseModel):
    langs: list[str] | None = None


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "bot_ready": bot.is_ready(), "channels": list(CHANNEL_TO_LANG.values())}


@app.post("/webhook/trigger")
async def webhook_trigger(
    payload: TriggerPayload,
    x_webhook_secret: str | None = Header(default=None),
) -> dict:
    if WEBHOOK_SECRET and x_webhook_secret != WEBHOOK_SECRET:
        raise HTTPException(status_code=401, detail="Invalid webhook secret")
    if not bot.is_ready():
        raise HTTPException(status_code=503, detail="Discord bot not ready yet")
    posted = await post_daily_prompts(payload.langs)
    return {"status": "posted", "messages": posted}


async def main() -> None:
    if not DISCORD_BOT_TOKEN:
        raise RuntimeError("請先在 .env 設定 DISCORD_BOT_TOKEN")

    uv_config = uvicorn.Config(app, host=WEBHOOK_HOST, port=WEBHOOK_PORT, log_level="info")
    server = uvicorn.Server(uv_config)

    await asyncio.gather(
        bot.start(DISCORD_BOT_TOKEN),
        server.serve(),
    )


if __name__ == "__main__":
    asyncio.run(main())
