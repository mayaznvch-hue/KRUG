import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
PILOT_CLUB = "Кочевники"
ADMIN_ACCOUNTS = {
    "ADMIN_USELESSCOLOUR_ID": "@uselesscolour",
    "ADMIN_FINES_STUDIO_ID": "@fines_studio",
    "ADMIN_YURIDIS_QUO_ID": "@yuridis_quo",
}
TICKET_PATTERN = re.compile(r"KRUG1-[A-Za-z0-9_-]{32}")
CONSENT_DRAFT = (
    "Тестовый режим КРУГА. Для проверки бота хранятся Telegram ID, выбранные имя и ник, "
    "согласие, билеты и отметки посещений. Сотрудник клуба видит имя и число визитов "
    "при сканировании. Удалить профиль и историю можно через /delete_me."
)


@dataclass(frozen=True)
class Config:
    token: str
    database: str
    scanner_url: str
    timezone: ZoneInfo
    admin_ids: frozenset[int]
    privacy_text: str
    privacy_version: str
    demo: bool

    @classmethod
    def load(cls):
        token = os.environ.get("BOT_TOKEN", "").strip()
        database = os.environ.get("DATABASE_URL", "")
        scanner = os.environ.get("SCANNER_BASE_URL", "").rstrip("/")
        privacy_text = os.environ.get("PRIVACY_TEXT", "").replace(r"\n", "\n").strip()
        privacy_version = os.environ.get("PRIVACY_VERSION", "").strip()
        demo = os.environ.get("DEMO_MODE", "0") == "1"
        url = urlsplit(scanner)
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token) or not database:
            raise ValueError("Укажите BOT_TOKEN и DATABASE_URL.")
        if (scanner or not demo) and (
                url.scheme != "https" or not url.netloc or url.path or url.query or url.fragment):
            raise ValueError("SCANNER_BASE_URL должен быть HTTPS-адресом домена без пути.")
        if not demo and (not privacy_text or not privacy_version):
            raise ValueError("Для пилота нужны PRIVACY_TEXT и PRIVACY_VERSION.")
        if len(privacy_text) > 3700 or len(privacy_version) > 100:
            raise ValueError("Превышена длина текста или номера версии согласия.")
        ids = set()
        for key in ADMIN_ACCOUNTS:
            value = os.environ.get(key, "").strip()
            if value:
                if not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**63:
                    raise ValueError(f"{key} должен быть положительным числовым Telegram ID.")
                ids.add(int(value))
        if not demo and len(ids) != len(ADMIN_ACCOUNTS):
            raise ValueError("Для пилота задайте три разных Telegram ID администраторов.")
        return cls(
            token, database, scanner, ZoneInfo(os.environ.get("BOT_TIMEZONE", "Europe/Moscow")),
            frozenset(ids), privacy_text or CONSENT_DRAFT,
            privacy_version or "demo-1", demo,
        )
