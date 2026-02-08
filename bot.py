import io
import logging
import os
import random
import sqlite3
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont
from telegram import Update
from telegram.error import Forbidden
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

DB_PATH = os.getenv("DB_PATH", "data/bot.db")
PHRASES_PATH = os.getenv("PHRASES_PATH", "phrases.txt")
BOT_TIMEZONE = os.getenv("BOT_TIMEZONE", "Europe/Moscow")
SEND_HOUR = int(os.getenv("SEND_HOUR", "10"))
SEND_MINUTE = int(os.getenv("SEND_MINUTE", "0"))
ASPECT_RATIO_WIDTH = int(os.getenv("ASPECT_RATIO_WIDTH", "4"))
ASPECT_RATIO_HEIGHT = int(os.getenv("ASPECT_RATIO_HEIGHT", "3"))
IMAGE_WIDTH = int(os.getenv("IMAGE_WIDTH", "500"))
IMAGE_HEIGHT = int(round(IMAGE_WIDTH * ASPECT_RATIO_HEIGHT / ASPECT_RATIO_WIDTH))
IMAGE_PADDING = int(os.getenv("IMAGE_PADDING", "10"))
IMAGE_TOP_PADDING = int(os.getenv("IMAGE_TOP_PADDING", "25"))
FONT_PATH = os.getenv("FONT_PATH", "")
LOCAL_SF_BOLD_PATH = "/Users/danuhaha/PycharmProjects/JLTBot/San Francisco Pro Display/SF-Pro-Display-Bold.otf"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
LOGGER = logging.getLogger("phrase-bot")


def load_phrases(path: str) -> list[str]:
    phrases: list[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            # Strip optional numeric prefix like "123. "
            if line[0].isdigit():
                i = 0
                while i < len(line) and line[i].isdigit():
                    i += 1
                if i < len(line) and line[i:i + 1] == ".":
                    # Optional space after the dot
                    i += 1
                    if i < len(line) and line[i:i + 1] == " ":
                        i += 1
                    line = line[i:].strip()
            phrases.append(line)
    return phrases


def db_connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            chat_id INTEGER PRIMARY KEY,
            next_index INTEGER NOT NULL,
            last_sent_date TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def get_user(chat_id: int) -> sqlite3.Row | None:
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,))
    row = cur.fetchone()
    conn.close()
    return row


def upsert_user(chat_id: int) -> bool:
    """Return True if the user was newly created."""
    now = datetime.now(ZoneInfo(BOT_TIMEZONE)).isoformat()
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT chat_id FROM users WHERE chat_id = ?", (chat_id,))
    exists = cur.fetchone() is not None
    if exists:
        cur.execute(
            "UPDATE users SET active = 1 WHERE chat_id = ?",
            (chat_id,),
        )
    else:
        cur.execute(
            "INSERT INTO users (chat_id, next_index, last_sent_date, active, created_at) "
            "VALUES (?, 1, NULL, 1, ?)",
            (chat_id, now),
        )
    conn.commit()
    conn.close()
    return not exists


def update_progress(chat_id: int, next_index: int, last_sent_date: str) -> None:
    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "UPDATE users SET next_index = ?, last_sent_date = ? WHERE chat_id = ?",
        (next_index, last_sent_date, chat_id),
    )
    conn.commit()
    conn.close()


def set_active(chat_id: int, active: bool) -> None:
    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "UPDATE users SET active = ? WHERE chat_id = ?",
        (1 if active else 0, chat_id),
    )
    conn.commit()
    conn.close()


def list_active_users() -> list[sqlite3.Row]:
    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "SELECT chat_id, next_index, last_sent_date FROM users WHERE active = 1"
    )
    rows = cur.fetchall()
    conn.close()
    return rows


PALETTE = [
    (108, 98, 165),   # muted purple
    (146, 111, 166),  # dusty violet
    (206, 85, 85),    # muted red
    (237, 217, 110),  # soft yellow
    (154, 205, 95),   # yellow-green
    (124, 197, 148),  # soft green
    (132, 192, 190),  # teal
    (127, 156, 206),  # blue
    (232, 160, 112),  # orange
    (214, 146, 186),  # pink
    (186, 143, 143),  # mauve
    (199, 191, 108),  # olive
]


def random_background_color() -> tuple[int, int, int]:
    return random.choice(PALETTE)


def candidate_font_paths() -> list[str]:
    paths: list[str] = []
    if FONT_PATH:
        paths.append(FONT_PATH)
    paths.extend(
        [
            LOCAL_SF_BOLD_PATH,
            "/System/Library/Fonts/SFNSDisplay-Semibold.otf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            "/Library/Fonts/Arial Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
    )
    return paths


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidate_font_paths():
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def wrap_lines(text: str, font: ImageFont.ImageFont, draw: ImageDraw.ImageDraw, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        test = " ".join(current + [word])
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] <= max_width:
            current.append(word)
        else:
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def fit_text(text: str, draw: ImageDraw.ImageDraw, max_width: int, max_height: int) -> tuple[ImageFont.ImageFont, list[str]]:
    for size in range(52, 24, -1):
        font = load_font(size)
        lines = wrap_lines(text, font, draw, max_width)
        line_bbox = draw.textbbox((0, 0), "Ay", font=font)
        line_height = line_bbox[3] - line_bbox[1]
        total_height = line_height * len(lines) + (line_height * 0.25) * (len(lines) - 1)
        if total_height <= max_height:
            return font, lines
    font = load_font(24)
    return font, wrap_lines(text, font, draw, max_width)


def render_phrase_image(index: int, phrase: str) -> Image.Image:
    text = f"{index}. {phrase}"
    bg = random_background_color()
    fg = (0, 0, 0)
    img = Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    max_width = IMAGE_WIDTH - (IMAGE_PADDING * 2)
    max_height = IMAGE_HEIGHT - IMAGE_TOP_PADDING - IMAGE_PADDING
    font, lines = fit_text(text, draw, max_width, max_height)

    line_bbox = draw.textbbox((0, 0), "Ay", font=font)
    line_height = line_bbox[3] - line_bbox[1]
    line_spacing = int(line_height * 0.25)
    start_y = IMAGE_TOP_PADDING

    for i, line in enumerate(lines):
        x = IMAGE_PADDING
        y = start_y + i * (line_height + line_spacing)
        draw.text((x, y), line, font=font, fill=fg)

    return img


def today_msk() -> str:
    return datetime.now(ZoneInfo(BOT_TIMEZONE)).date().isoformat()


def phrase_count() -> int:
    return len(PHRASES)


def next_send_time_text() -> str:
    return f"{SEND_HOUR:02d}:{SEND_MINUTE:02d} {BOT_TIMEZONE}"


async def send_phrase(chat_id: int, index: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if index < 1 or index > phrase_count():
        return False
    phrase = PHRASES[index - 1]
    image = render_phrase_image(index, phrase)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    await context.bot.send_photo(chat_id=chat_id, photo=buffer)
    return True


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    chat_id = update.effective_chat.id
    is_new = upsert_user(chat_id)
    user = get_user(chat_id)
    if user is None:
        return

    if user["next_index"] > phrase_count():
        await update.message.reply_text("All 1000 phrases have been sent. Thanks for following along!")
        return

    today = today_msk()
    if user["last_sent_date"] == today:
        await update.message.reply_text(
            f"You've already received today's phrase. Next one will arrive at {next_send_time_text()}."
        )
        return

    sent = await send_phrase(chat_id, user["next_index"], context)
    if sent:
        update_progress(chat_id, user["next_index"] + 1, today)
        if is_new:
            await update.message.reply_text(
                f"You're subscribed. I'll send a new image every day at {next_send_time_text()}."
            )
    else:
        await update.message.reply_text("No more phrases to send.")


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    chat_id = update.effective_chat.id
    set_active(chat_id, False)
    await update.message.reply_text("You're unsubscribed. Send /start to resume.")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None:
        return
    chat_id = update.effective_chat.id
    user = get_user(chat_id)
    if user is None:
        await update.message.reply_text("Send /start to begin receiving phrases.")
        return
    sent_count = max(user["next_index"] - 1, 0)
    remaining = max(phrase_count() - sent_count, 0)
    await update.message.reply_text(
        f"Sent: {sent_count} / {phrase_count()}\n"
        f"Remaining: {remaining}\n"
        f"Next send time: {next_send_time_text()}"
    )


async def daily_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    today = today_msk()
    for row in list_active_users():
        chat_id = row["chat_id"]
        next_index = row["next_index"]
        last_sent_date = row["last_sent_date"]

        if next_index > phrase_count():
            set_active(chat_id, False)
            continue
        if last_sent_date == today:
            continue

        try:
            sent = await send_phrase(chat_id, next_index, context)
            if sent:
                update_progress(chat_id, next_index + 1, today)
        except Forbidden:
            LOGGER.info("Bot blocked by chat_id=%s; deactivating.", chat_id)
            set_active(chat_id, False)
        except Exception:
            LOGGER.exception("Failed to send phrase to chat_id=%s", chat_id)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set")

    init_db()

    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CommandHandler("status", status))

    if app.job_queue is None:
        raise SystemExit(
            "JobQueue is not available. Reinstall dependencies with "
            "`pip install -r requirements.txt` to include the job-queue extra."
        )

    tz = ZoneInfo(BOT_TIMEZONE)
    send_time = dtime(hour=SEND_HOUR, minute=SEND_MINUTE, tzinfo=tz)
    app.job_queue.run_daily(daily_job, time=send_time)

    LOGGER.info("Bot started. Daily send time: %s", next_send_time_text())
    app.run_polling()


PHRASES = load_phrases(PHRASES_PATH)

if __name__ == "__main__":
    main()
