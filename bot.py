import io
import logging
import os
import sqlite3
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont
from telegram import Update
from telegram.error import Forbidden
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes


def load_dotenv_file(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#python") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if (value.startswith('"') and value.endswith('"')) or (
                value.startswith("'") and value.endswith("'")
            ):
                value = value[1:-1]
            # Respect existing shell env vars; only fill missing ones from .env.
            os.environ.setdefault(key, value)


load_dotenv_file()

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
LOCAL_SF_BOLD_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "San Francisco Pro Display",
    "SF-Pro-Display-Bold.otf",
)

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


# PALETTE[n-1] corresponds to the background color from image n.
PALETTE = [
    (106, 184, 188),
    (187, 106, 139),
    (196, 60, 60),
    (139, 183, 70),
    (91, 92, 148),
    (118, 187, 130),
    (231, 216, 113),
    (118, 126, 188),
    (253, 163, 101),
    (212, 137, 230),
    (156, 125, 123),
    (227, 226, 50),
    (69, 127, 77),
    (221, 230, 122),
    (181, 90, 107),
    (31, 121, 147),
    (141, 135, 147),
    (136, 22, 77),
    (178, 198, 145),
    (143, 143, 150),
    (253, 235, 161),
    (231, 142, 102),
    (148, 159, 238),
    (158, 180, 203),
    (170, 89, 168),
    (48, 59, 131),
    (186, 69, 52),
    (247, 176, 42),
    (171, 57, 43),
    (164, 126, 186),
    (93, 203, 202),
    (241, 208, 51),
    (196, 131, 163),
    (195, 160, 130),
    (94, 150, 57),
    (98, 98, 124),
    (192, 80, 69),
    (189, 194, 98),
    (215, 103, 102),
    (102, 215, 153),
    (136, 75, 144),
    (141, 142, 126),
    (61, 183, 213),
    (164, 40, 64),
    (114, 89, 121),
    (26, 126, 158),
    (204, 102, 152),
    (184, 177, 12),
    (119, 195, 192),
    (219, 143, 55),
    (135, 32, 33),
    (154, 185, 128),
    (121, 136, 144),
    (142, 223, 105),
    (178, 126, 104),
    (91, 90, 155),
    (217, 58, 9),
    (122, 20, 57),
    (206, 78, 126),
    (169, 216, 88),
    (76, 179, 133),
    (78, 100, 112),
    (255, 246, 0),
    (144, 121, 94),
    (121, 150, 169),
    (167, 43, 106),
    (72, 86, 157),
    (224, 85, 66),
    (255, 129, 27),
    (158, 227, 224),
    (69, 159, 171),
    (200, 172, 138),
    (124, 190, 186),
    (226, 220, 137),
    (91, 197, 89),
    (178, 137, 93),
    (101, 98, 211),
    (72, 109, 153),
    (139, 45, 50),
    (221, 196, 155),
    (90, 142, 70),
    (169, 180, 176),
    (236, 182, 64),
    (140, 93, 73),
    (223, 210, 126),
    (147, 53, 99),
    (191, 148, 191),
    (213, 183, 145),
    (178, 176, 216),
    (215, 223, 138),
    (68, 122, 98),
    (240, 239, 97),
    (203, 166, 157),
    (157, 202, 161),
    (197, 95, 72),
    (156, 178, 129),
    (231, 228, 161),
    (119, 112, 147),
    (150, 73, 62),
    (68, 109, 71),
    (202, 248, 246),
    (227, 146, 93),
    (247, 233, 136),
    (80, 85, 166),
    (133, 83, 128),
    (207, 222, 121),
    (108, 199, 101),
    (160, 131, 101),
    (158, 79, 79),
    (238, 148, 51),
    (203, 172, 47),
    (221, 86, 85),
    (134, 230, 193),
    (148, 47, 63),
    (125, 148, 198),
    (201, 180, 219),
    (55, 80, 147),
    (243, 247, 127),
    (192, 154, 177),
    (208, 58, 59),
    (173, 239, 168),
    (231, 229, 46),
    (251, 247, 186),
    (81, 182, 139),
    (196, 142, 145),
    (254, 192, 69),
    (233, 233, 166),
    (181, 211, 219),
    (109, 182, 165),
    (131, 128, 154),
    (197, 76, 145),
    (161, 213, 161),
    (218, 159, 103),
    (222, 183, 227),
    (63, 182, 172),
    (201, 79, 78),
    (70, 150, 77),
    (207, 167, 181),
    (196, 223, 66),
    (173, 169, 184),
    (170, 104, 126),
    (179, 179, 179),
    (221, 221, 221),
    (128, 138, 130),
    (119, 172, 56),
    (184, 74, 49),
    (93, 155, 180),
    (187, 199, 205),
    (179, 130, 55),
    (162, 80, 92),
    (164, 152, 151),
    (217, 209, 104),
    (186, 122, 111),
    (72, 174, 137),
    (174, 72, 111),
    (196, 186, 226),
    (192, 198, 108),
    (220, 151, 30),
    (192, 141, 84),
    (216, 66, 104),
    (156, 163, 204),
    (95, 103, 152),
    (154, 216, 211),
    (219, 221, 184),
    (152, 174, 185),
    (168, 51, 51),
    (168, 125, 142),
    (217, 136, 106),
    (126, 203, 211),
    (221, 212, 112),
    (1, 178, 97),
    (212, 180, 169),
    (232, 227, 198),
    (139, 96, 61),
    (139, 51, 99),
    (87, 159, 76),
    (176, 133, 140),
    (36, 80, 141),
    (157, 83, 83),
    (232, 218, 143),
    (71, 75, 148),
    (212, 205, 89),
    (217, 96, 65),
    (63, 217, 147),
    (177, 101, 61),
    (161, 219, 205),
    (236, 233, 216),
    (220, 114, 100),
    (254, 205, 112),
    (158, 155, 185),
    (93, 107, 144),
    (218, 189, 181),
    (137, 192, 164),
    (147, 155, 204),
    (195, 95, 83),
    (131, 131, 131),
    (168, 66, 105),
    (78, 124, 102),
    (210, 182, 210),
    (184, 226, 242),
    (245, 237, 200),
    (165, 67, 105),
    (194, 152, 55),
    (251, 248, 195),
    (184, 120, 181),
    (99, 170, 176),
    (164, 225, 210),
    (244, 238, 121),
    (177, 176, 218),
    (193, 143, 90),
    (207, 191, 176),
    (184, 81, 82),
    (136, 123, 115),
    (205, 95, 60),
    (196, 154, 176),
    (242, 169, 116),
    (150, 176, 103),
    (226, 195, 151),
    (160, 156, 189),
    (188, 84, 71),
    (215, 66, 86),
    (135, 115, 140),
    (152, 214, 149),
    (209, 140, 207),
    (193, 169, 82),
    (97, 176, 130),
    (107, 91, 130),
    (67, 89, 179),
    (213, 138, 71),
    (168, 168, 168),
    (107, 86, 73),
    (176, 224, 122),
    (237, 174, 81),
    (120, 89, 148),
    (243, 109, 98),
    (237, 223, 196),
    (126, 198, 178),
    (196, 84, 142),
    (198, 163, 129),
    (98, 164, 127),
    (206, 186, 124),
    (169, 49, 48),
    (212, 223, 223),
    (145, 145, 153),
    (128, 139, 201),
    (204, 223, 129),
    (165, 85, 86),
    (206, 95, 76),
    (237, 194, 100),
    (100, 147, 61),
    (225, 204, 87),
    (138, 70, 61),
    (125, 129, 165),
    (226, 176, 113),
    (106, 172, 198),
    (151, 179, 95),
    (204, 87, 69),
    (43, 118, 145),
    (126, 129, 144),
    (249, 243, 195),
    (128, 211, 195),
    (220, 84, 96),
    (232, 160, 110),
    (101, 94, 130),
    (233, 141, 74),
    (127, 225, 90),
    (107, 126, 158),
    (113, 166, 110),
    (153, 153, 153),
    (93, 65, 102),
    (179, 164, 152),
    (79, 120, 159),
    (181, 191, 218),
    (169, 78, 77),
    (230, 188, 148),
    (187, 220, 169),
    (81, 150, 147),
    (215, 204, 112),
    (203, 69, 68),
    (117, 104, 137),
    (189, 169, 142),
    (147, 116, 114),
    (110, 165, 102),
    (150, 194, 188),
    (220, 170, 85),
    (187, 180, 224),
    (135, 186, 94),
    (144, 180, 196),
    (177, 139, 140),
    (154, 49, 49),
    (223, 223, 131),
    (115, 70, 39),
    (105, 110, 133),
    (44, 141, 124),
    (202, 107, 75),
    (147, 94, 102),
    (153, 130, 167),
    (190, 186, 183),
    (204, 194, 81),
    (122, 195, 138),
    (61, 71, 140),
    (147, 200, 108),
    (124, 120, 139),
    (149, 68, 86),
    (199, 158, 92),
    (227, 209, 145),
    (165, 152, 173),
    (108, 168, 213),
    (156, 55, 54),
    (226, 175, 115),
    (237, 232, 157),
    (137, 128, 185),
    (128, 128, 128),
    (129, 99, 122),
    (210, 125, 68),
    (101, 186, 145),
    (158, 61, 79),
    (118, 183, 201),
    (240, 230, 85),
    (138, 187, 125),
    (91, 91, 91),
    (161, 167, 181),
    (145, 135, 208),
    (161, 81, 154),
    (213, 127, 102),
    (169, 199, 95),
    (159, 112, 111),
    (207, 112, 40),
    (136, 70, 46),
    (107, 173, 169),
    (137, 126, 149),
    (166, 170, 212),
    (201, 166, 134),
    (107, 174, 107),
    (179, 66, 70),
    (206, 138, 139),
    (221, 216, 86),
    (104, 198, 110),
    (57, 138, 105),
    (155, 149, 133),
    (206, 167, 44),
    (218, 130, 110),
    (125, 114, 114),
    (118, 162, 194),
    (157, 46, 85),
    (129, 174, 129),
    (183, 200, 218),
    (89, 156, 81),
    (231, 120, 65),
    (177, 216, 71),
    (187, 187, 187),
    (164, 90, 90),
    (58, 69, 125),
    (220, 129, 50),
    (113, 185, 146),
    (129, 107, 192),
    (188, 188, 188),
    (159, 215, 211),
    (172, 59, 60),
    (234, 173, 43),
    (165, 79, 56),
    (110, 162, 54),
    (130, 130, 168),
    (112, 105, 103),
    (177, 156, 155),
    (217, 138, 95),
    (75, 155, 123),
    (172, 120, 123),
    (221, 201, 97),
    (211, 66, 83),
    (186, 185, 181),
    (137, 135, 198),
    (234, 230, 112),
    (146, 210, 90),
    (61, 81, 168),
    (191, 188, 125),
    (181, 109, 73),
    (123, 173, 146),
    (228, 216, 190),
    (168, 153, 122),
    (91, 85, 119),
    (121, 190, 187),
    (186, 86, 122),
    (237, 236, 156),
    (51, 149, 158),
    (203, 177, 116),
    (132, 184, 145),
    (187, 183, 154),
    (154, 137, 181),
    (251, 230, 163),
    (119, 142, 188),
    (70, 165, 187),
    (223, 157, 117),
    (165, 78, 79),
    (181, 172, 156),
    (242, 129, 111),
    (167, 193, 230),
    (103, 174, 97),
    (46, 213, 168),
    (226, 90, 50),
    (226, 211, 48),
    (119, 149, 194),
    (187, 149, 126),
    (158, 44, 44),
    (187, 145, 120),
    (125, 125, 185),
    (225, 196, 94),
    (126, 208, 185),
    (174, 96, 137),
    (157, 64, 94),
    (172, 173, 178),
    (129, 119, 134),
    (107, 182, 182),
    (166, 208, 132),
    (98, 110, 184),
    (202, 163, 121),
    (225, 189, 85),
    (193, 154, 203),
    (144, 51, 51),
    (93, 191, 120),
    (190, 149, 207),
    (221, 221, 186),
    (189, 226, 232),
    (134, 191, 218),
    (157, 214, 163),
    (210, 193, 93),
    (102, 71, 132),
    (191, 230, 139),
    (204, 123, 142),
    (165, 185, 223),
    (183, 155, 125),
    (76, 161, 202),
    (214, 207, 138),
    (223, 198, 111),
    (171, 187, 216),
    (218, 136, 87),
    (136, 98, 106),
    (132, 182, 96),
    (163, 82, 81),
    (137, 132, 193),
    (213, 193, 150),
    (130, 127, 117),
    (104, 56, 27),
    (120, 158, 62),
    (95, 95, 95),
    (107, 152, 185),
    (197, 90, 144),
    (238, 234, 134),
    (134, 189, 190),
    (141, 215, 180),
    (207, 97, 62),
    (212, 130, 129),
    (216, 185, 130),
    (88, 156, 131),
    (113, 99, 153),
    (153, 56, 56),
    (222, 202, 92),
    (98, 127, 205),
    (156, 196, 114),
    (200, 146, 182),
    (238, 131, 95),
    (154, 188, 195),
    (132, 206, 81),
    (194, 144, 120),
    (170, 153, 184),
    (133, 133, 133),
    (232, 232, 122),
    (150, 155, 128),
    (103, 182, 81),
    (75, 114, 154),
    (133, 204, 184),
    (214, 102, 101),
    (239, 236, 184),
    (93, 84, 151),
    (123, 129, 175),
    (239, 132, 96),
    (184, 210, 121),
    (198, 132, 120),
    (97, 157, 127),
    (130, 79, 50),
    (208, 205, 83),
    (170, 57, 111),
    (96, 206, 179),
    (161, 225, 213),
    (118, 190, 127),
    (241, 191, 113),
    (201, 106, 106),
    (162, 202, 214),
    (247, 239, 132),
    (183, 105, 87),
    (119, 125, 145),
    (174, 139, 183),
    (184, 127, 127),
    (107, 101, 146),
    (117, 170, 211),
    (199, 53, 53),
    (204, 180, 131),
    (149, 199, 96),
    (149, 194, 161),
    (117, 125, 224),
    (241, 131, 49),
    (236, 237, 167),
    (227, 227, 120),
    (233, 147, 124),
    (238, 229, 138),
    (86, 169, 125),
    (219, 214, 116),
    (149, 97, 146),
    (134, 138, 166),
    (255, 136, 94),
    (150, 199, 203),
    (176, 166, 237),
    (157, 64, 103),
    (173, 132, 98),
    (131, 177, 74),
    (215, 94, 101),
    (74, 164, 152),
    (207, 92, 73),
    (223, 206, 130),
    (219, 136, 114),
    (123, 134, 172),
    (175, 175, 168),
    (157, 183, 200),
    (113, 199, 153),
    (188, 51, 51),
    (137, 139, 175),
    (229, 213, 148),
    (125, 93, 130),
    (112, 170, 105),
    (216, 201, 76),
    (188, 134, 166),
    (209, 149, 122),
    (78, 100, 135),
    (206, 166, 97),
    (218, 77, 86),
    (123, 115, 152),
    (183, 230, 138),
    (166, 215, 232),
    (103, 162, 151),
    (181, 173, 186),
    (232, 156, 119),
    (96, 169, 176),
    (197, 153, 175),
    (121, 212, 168),
    (192, 81, 99),
    (83, 157, 70),
    (224, 207, 112),
    (221, 158, 140),
    (136, 210, 195),
    (158, 89, 88),
    (178, 214, 111),
    (87, 95, 157),
    (172, 139, 122),
    (144, 213, 185),
    (46, 73, 118),
    (174, 44, 44),
    (243, 226, 134),
    (162, 190, 206),
    (106, 85, 129),
    (214, 172, 148),
    (227, 109, 107),
    (147, 179, 123),
    (197, 181, 207),
    (247, 230, 78),
    (176, 89, 67),
    (89, 181, 152),
    (189, 144, 85),
    (93, 173, 62),
    (219, 169, 168),
    (115, 118, 169),
    (88, 94, 128),
    (172, 143, 128),
    (228, 115, 75),
    (190, 206, 86),
    (156, 124, 103),
    (52, 136, 106),
    (126, 187, 182),
    (241, 174, 106),
    (123, 130, 174),
    (209, 197, 90),
    (196, 84, 98),
    (204, 137, 102),
    (79, 146, 171),
    (186, 150, 136),
    (84, 187, 114),
    (89, 111, 137),
    (198, 190, 169),
    (234, 186, 75),
    (145, 79, 122),
    (117, 174, 155),
    (126, 173, 80),
    (198, 91, 81),
    (212, 196, 123),
    (156, 78, 109),
    (179, 31, 53),
    (108, 174, 125),
    (232, 224, 97),
    (176, 130, 109),
    (139, 122, 112),
    (221, 126, 62),
    (164, 28, 28),
    (234, 228, 154),
    (100, 102, 153),
    (101, 150, 145),
    (175, 86, 106),
    (205, 198, 98),
    (155, 143, 132),
    (108, 116, 165),
    (138, 189, 130),
    (133, 101, 151),
    (229, 175, 115),
    (211, 191, 79),
    (78, 148, 111),
    (177, 133, 156),
    (151, 70, 80),
    (123, 195, 149),
    (163, 163, 197),
    (178, 172, 130),
    (140, 149, 148),
    (222, 195, 56),
    (173, 133, 85),
    (154, 105, 135),
    (228, 206, 159),
    (131, 115, 106),
    (123, 166, 64),
    (167, 128, 115),
    (188, 186, 94),
    (124, 138, 198),
    (203, 99, 74),
    (196, 133, 188),
    (141, 119, 107),
    (145, 95, 73),
    (132, 207, 191),
    (167, 47, 48),
    (109, 172, 93),
    (165, 159, 185),
    (95, 199, 172),
    (241, 218, 104),
    (113, 142, 169),
    (230, 203, 174),
    (188, 88, 54),
    (215, 127, 227),
    (102, 99, 204),
    (99, 191, 164),
    (238, 212, 71),
    (194, 135, 92),
    (115, 195, 127),
    (168, 66, 82),
    (177, 229, 132),
    (109, 199, 207),
    (219, 199, 104),
    (221, 216, 143),
    (135, 126, 183),
    (222, 113, 118),
    (143, 224, 70),
    (163, 213, 238),
    (189, 134, 108),
    (64, 108, 166),
    (218, 148, 96),
    (155, 217, 206),
    (142, 52, 99),
    (102, 155, 89),
    (99, 184, 185),
    (164, 94, 75),
    (249, 207, 45),
    (93, 185, 92),
    (220, 149, 103),
    (129, 211, 202),
    (50, 190, 119),
    (89, 64, 96),
    (232, 144, 59),
    (152, 137, 125),
    (206, 171, 117),
    (76, 125, 106),
    (154, 181, 83),
    (192, 130, 115),
    (203, 96, 75),
    (88, 178, 172),
    (91, 82, 142),
    (153, 151, 139),
    (113, 192, 171),
    (234, 224, 129),
    (119, 194, 74),
    (160, 23, 91),
    (84, 193, 133),
    (203, 139, 107),
    (235, 204, 62),
    (169, 150, 178),
    (183, 65, 65),
    (43, 137, 127),
    (236, 82, 74),
    (184, 119, 79),
    (162, 190, 65),
    (222, 114, 91),
    (149, 191, 206),
    (196, 170, 130),
    (159, 101, 125),
    (143, 200, 97),
    (237, 180, 47),
    (89, 91, 128),
    (188, 191, 114),
    (225, 125, 125),
    (129, 112, 148),
    (129, 194, 190),
    (169, 62, 70),
    (181, 95, 70),
    (216, 177, 69),
    (98, 195, 141),
    (239, 162, 106),
    (165, 122, 77),
    (161, 178, 188),
    (210, 204, 120),
    (142, 68, 100),
    (155, 233, 157),
    (75, 95, 162),
    (216, 113, 82),
    (205, 154, 115),
    (199, 181, 229),
    (221, 197, 169),
    (106, 121, 178),
    (191, 211, 120),
    (165, 97, 77),
    (191, 172, 172),
    (38, 147, 106),
    (172, 89, 90),
    (208, 188, 99),
    (228, 189, 124),
    (144, 135, 178),
    (217, 115, 101),
    (188, 81, 43),
    (156, 126, 156),
    (85, 170, 116),
    (242, 209, 78),
    (176, 194, 218),
    (111, 90, 129),
    (120, 114, 198),
    (194, 123, 123),
    (173, 96, 76),
    (122, 185, 120),
    (194, 91, 144),
    (217, 89, 73),
    (87, 203, 158),
    (181, 43, 43),
    (127, 53, 89),
    (174, 38, 38),
    (131, 188, 205),
    (244, 148, 124),
    (185, 87, 60),
    (130, 112, 189),
    (209, 209, 104),
    (64, 124, 162),
    (138, 70, 114),
    (168, 87, 86),
    (200, 195, 86),
    (98, 194, 182),
    (220, 185, 100),
    (122, 222, 201),
    (169, 200, 114),
    (200, 154, 223),
    (199, 61, 61),
    (79, 165, 159),
    (95, 133, 127),
    (56, 160, 159),
    (220, 94, 95),
    (184, 156, 124),
    (213, 204, 51),
    (219, 165, 79),
    (218, 156, 193),
    (129, 208, 149),
    (232, 208, 131),
    (187, 187, 187),
    (242, 125, 105),
    (104, 81, 136),
    (116, 182, 164),
    (204, 182, 65),
    (210, 164, 134),
    (151, 178, 54),
    (160, 64, 65),
    (166, 132, 167),
    (233, 227, 159),
    (157, 179, 226),
    (109, 109, 147),
    (182, 201, 92),
    (162, 228, 210),
    (190, 83, 67),
    (242, 174, 127),
    (136, 39, 81),
    (221, 226, 118),
    (162, 117, 154),
    (195, 150, 109),
    (55, 190, 160),
    (170, 227, 174),
    (168, 122, 111),
    (227, 116, 103),
    (168, 183, 168),
    (113, 172, 182),
    (190, 70, 71),
    (222, 197, 96),
    (204, 190, 181),
    (138, 169, 198),
    (204, 187, 223),
    (126, 212, 219),
    (193, 80, 98),
    (232, 197, 152),
    (140, 227, 192),
    (202, 243, 121),
    (80, 113, 167),
    (147, 115, 94),
    (192, 177, 137),
    (179, 183, 220),
    (210, 115, 94),
    (153, 63, 113),
    (228, 213, 132),
    (247, 192, 172),
    (101, 164, 154),
    (246, 225, 182),
    (165, 180, 199),
    (93, 97, 160),
    (236, 136, 134),
    (205, 151, 124),
    (235, 184, 225),
    (177, 237, 203),
    (213, 192, 75),
    (93, 156, 163),
    (177, 146, 140),
    (203, 141, 68),
    (120, 141, 195),
    (198, 62, 62),
    (154, 112, 89),
    (146, 172, 129),
    (152, 209, 203),
    (193, 183, 85),
    (226, 170, 153),
    (188, 83, 64),
    (206, 159, 87),
    (126, 115, 156),
    (63, 188, 172),
    (118, 198, 135),
    (148, 182, 197),
    (84, 137, 84),
    (218, 191, 148),
    (192, 110, 109),
    (142, 142, 173),
    (211, 190, 92),
    (159, 116, 101),
    (93, 167, 140),
    (221, 211, 161),
    (149, 49, 49),
    (100, 133, 168),
    (227, 139, 119),
    (135, 136, 157),
    (255, 177, 84),
    (191, 229, 192),
    (72, 146, 139),
    (215, 144, 92),
    (198, 235, 241),
    (229, 112, 103),
    (160, 105, 149),
    (232, 223, 130),
    (165, 135, 125),
    (198, 157, 116),
    (123, 171, 97),
    (141, 111, 157),
    (215, 162, 152),
    (169, 75, 102),
    (126, 206, 204),
    (237, 210, 217),
    (72, 87, 152),
    (225, 159, 82),
    (233, 202, 174),
    (169, 206, 101),
    (156, 69, 85),
    (218, 85, 86),
    (133, 193, 217),
    (155, 127, 160),
    (116, 128, 178),
    (210, 193, 191),
    (207, 93, 31),
    (217, 197, 85),
    (141, 205, 181),
    (230, 173, 172),
    (97, 92, 144),
    (163, 145, 134),
    (166, 57, 57),
    (215, 218, 127),
    (51, 153, 129),
    (230, 140, 116),
    (160, 163, 190),
    (116, 187, 111),
    (204, 182, 195),
    (215, 163, 77),
    (102, 177, 182),
    (229, 220, 164),
    (198, 78, 66),
    (190, 153, 125),
    (135, 76, 124),
    (183, 210, 138),
    (238, 129, 109),
    (60, 99, 178),
    (173, 115, 114),
    (183, 226, 219),
    (250, 227, 123),
    (229, 96, 97),
    (87, 186, 142),
    (203, 248, 243),
    (236, 234, 187),
    (103, 81, 124),
    (204, 127, 81),
    (201, 139, 139),
    (96, 125, 181),
    (151, 165, 84),
    (160, 161, 166),
    (243, 201, 176),
    (163, 181, 231),
    (161, 78, 77),
    (167, 159, 182),
    (193, 169, 75),
    (115, 203, 178),
    (141, 189, 94),
    (166, 90, 102),
    (165, 199, 163),
    (231, 213, 197),
    (177, 215, 214),
    (128, 132, 196),
    (94, 119, 185),
    (216, 208, 144),
    (176, 73, 73),
    (164, 148, 140),
    (221, 235, 78),
    (224, 152, 104),
    (183, 195, 210),
    (166, 135, 173),
    (224, 176, 140),
    (84, 178, 116),
    (222, 105, 100),
    (224, 201, 217),
    (183, 232, 213),
    (166, 105, 139),
    (134, 213, 217),
    (196, 175, 62),
    (92, 106, 151),
    (211, 123, 122),
    (209, 197, 181),
    (167, 202, 190),
    (255, 204, 213),
    (88, 191, 190),
    (234, 174, 90),
    (191, 162, 146),
    (172, 171, 166),
    (136, 144, 207),
    (178, 61, 54),
    (224, 217, 166),
    (178, 60, 82),
    (54, 162, 162),
    (238, 148, 139),
    (167, 191, 181),
    (117, 69, 113),
    (239, 234, 143),
    (136, 193, 227),
    (166, 76, 77),
    (199, 216, 171),
    (220, 202, 202),
    (187, 136, 164),
    (220, 190, 68),
    (94, 162, 142),
    (81, 112, 80),
    (123, 54, 72),
    (191, 194, 207),
    (197, 173, 90),
    (64, 82, 114),
    (191, 150, 124),
    (135, 123, 143),
    (235, 232, 199),
    (166, 238, 235),
    (118, 138, 165),
    (219, 107, 106),
    (146, 169, 89),
    (183, 170, 94),
    (175, 51, 51),
    (204, 182, 209),
    (181, 176, 178),
    (146, 210, 193),
    (162, 88, 79),
    (164, 177, 147),
    (103, 129, 214),
    (208, 145, 114),
    (129, 88, 122),
    (143, 186, 188),
    (216, 212, 172),
    (101, 163, 127),
    (227, 177, 150),
    (92, 98, 148),
    (143, 99, 98),
    (190, 200, 201),
    (158, 111, 132),
    (207, 102, 82),
    (216, 173, 68),
    (171, 170, 188),
    (129, 60, 65),
    (88, 154, 137),
]


def indexed_background_color(index: int) -> tuple[int, int, int]:
    if not PALETTE:
        return (140, 140, 140)
    if 1 <= index <= len(PALETTE):
        return PALETTE[index - 1]
    return PALETTE[(index - 1) % len(PALETTE)]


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


def fit_text_with_hanging_indent(
    prefix: str,
    text: str,
    draw: ImageDraw.ImageDraw,
    max_width: int,
    max_height: int,
) -> tuple[ImageFont.ImageFont, int, list[str]]:
    for size in range(52, 24, -1):
        font = load_font(size)
        prefix_bbox = draw.textbbox((0, 0), prefix, font=font)
        prefix_width = prefix_bbox[2] - prefix_bbox[0]
        text_width = max(max_width - prefix_width, 40)
        lines = wrap_lines(text, font, draw, text_width)
        if not lines:
            lines = [""]
        line_bbox = draw.textbbox((0, 0), "Ay", font=font)
        line_height = line_bbox[3] - line_bbox[1]
        total_height = line_height * len(lines) + (line_height * 0.25) * (len(lines) - 1)
        if total_height <= max_height:
            return font, prefix_width, lines
    font = load_font(24)
    prefix_bbox = draw.textbbox((0, 0), prefix, font=font)
    prefix_width = prefix_bbox[2] - prefix_bbox[0]
    lines = wrap_lines(text, font, draw, max(max_width - prefix_width, 40))
    return font, prefix_width, lines if lines else [""]


def render_phrase_image(index: int, phrase: str) -> Image.Image:
    prefix = f"{index}. "
    bg = indexed_background_color(index)
    fg = (0, 0, 0)
    img = Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    max_width = IMAGE_WIDTH - (IMAGE_PADDING * 2)
    max_height = IMAGE_HEIGHT - IMAGE_TOP_PADDING - IMAGE_PADDING
    font, prefix_width, lines = fit_text_with_hanging_indent(
        prefix, phrase, draw, max_width, max_height
    )

    line_bbox = draw.textbbox((0, 0), "Ay", font=font)
    line_height = line_bbox[3] - line_bbox[1]
    line_spacing = int(line_height * 0.25)
    start_y = IMAGE_TOP_PADDING
    text_x = IMAGE_PADDING + prefix_width

    for i, line in enumerate(lines):
        y = start_y + i * (line_height + line_spacing)
        if i == 0:
            draw.text((IMAGE_PADDING, y), prefix, font=font, fill=fg)
        draw.text((text_x, y), line, font=font, fill=fg)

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
    upsert_user(chat_id)
    user = get_user(chat_id)
    if user is None:
        return

    if user["next_index"] > phrase_count():
        await update.message.reply_text("All 1000 little things have been sent. Thanks for following along!")
        return

    now = datetime.now(ZoneInfo(BOT_TIMEZONE))
    today = now.date().isoformat()
    if user["last_sent_date"] == today:
        await update.message.reply_text(
            "You've already received today's little thing. Next one will arrive at 10:00 AM Moscow time."
        )
        return

    is_existing_user = user["next_index"] > 1
    before_daily_send = (now.hour, now.minute) < (SEND_HOUR, SEND_MINUTE)
    if is_existing_user and before_daily_send and user["last_sent_date"] is not None:
        await update.message.reply_text(
            "Today's little thing will arrive at 10:00 AM Moscow time."
        )
        return

    await update.message.reply_text(
        "You'll receive one little thing every day at 10:00 AM Moscow time."
    )

    sent = await send_phrase(chat_id, user["next_index"], context)
    if sent:
        update_progress(chat_id, user["next_index"] + 1, today)
    else:
        await update.message.reply_text("No more things to send.")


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
