"""Run KRUG and a private PostgreSQL instance on a Windows computer."""
import argparse
import asyncio
import base64
import getpass
import hashlib
import json
import logging
import os
import re
import secrets
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from krug.__main__ import SafeFormatter, main
from krug.config import ADMIN_ACCOUNTS, Config

PG_VERSION = "17.12.0-beta.19"
PG_ARCHIVE = f"https://registry.npmjs.org/@embedded-postgres/windows-x64/-/windows-x64-{PG_VERSION}.tgz"
PG_SHA512 = base64.b64decode(
    "BAbR0nRsyJZs/4wO7b5fyF3HsrhTevEo74zUr5nmFS+zX1s7MbrIOVSos0fGQoLNmpP1Ljj+Jik0B3JDz6xx9w=="
)
PG_PORT = 55432
LOG = logging.getLogger("krug.windows")


def prepare_postgres(directory):
    package = directory / f"postgres-{PG_VERSION}"
    executables = package / "native" / "bin"
    if (executables / "postgres.exe").is_file():
        return executables
    print("Скачиваю PostgreSQL для Windows, около 38 МБ.", flush=True)
    with tempfile.TemporaryDirectory(dir=directory, prefix="pg-download-") as temp:
        temp = Path(temp)
        archive = temp / "postgres.tgz"
        checksum = hashlib.sha512()
        with urllib.request.urlopen(PG_ARCHIVE, timeout=60) as response, archive.open("wb") as file:
            while chunk := response.read(1024 * 1024):
                checksum.update(chunk)
                file.write(chunk)
        if checksum.digest() != PG_SHA512:
            raise RuntimeError("Архив PostgreSQL не прошёл проверку целостности.")
        with tarfile.open(archive, "r:gz") as source:
            source.extractall(temp, filter="data")
        extracted = temp / "package"
        for program in ("postgres.exe", "initdb.exe", "pg_ctl.exe"):
            if not (extracted / "native" / "bin" / program).is_file():
                raise RuntimeError(f"В архиве PostgreSQL отсутствует {program}.")
        extracted.replace(package)
    return executables


def read_settings(directory, options):
    path = directory / "settings.json"
    values = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not values.get("BOT_TOKEN") or options.new_token:
        token = getpass.getpass("Вставь новый токен BotFather и нажми Enter: ").strip()
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
            raise ValueError("Токен должен быть в формате, который выдал BotFather.")
        values["BOT_TOKEN"] = token
    if options.admins:
        for key, name in ADMIN_ACCOUNTS.items():
            value = input(f"Telegram ID {name} (Enter — оставить как есть): ").strip()
            if value:
                if not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**63:
                    raise ValueError("Нужен числовой ID из команды /id.")
                values[key] = value
    values.setdefault("POSTGRES_PASSWORD", secrets.token_hex(24))
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)
    return values


def initialize_database(directory, binaries, password):
    data = directory / "data"
    if data.is_dir():
        if not (data / "PG_VERSION").is_file():
            raise RuntimeError(f"Не удалось распознать каталог базы: {data}")
        return data
    with tempfile.TemporaryDirectory(dir=directory, prefix="pg-init-") as temp:
        staging = Path(temp) / "data"
        password_file = Path(temp) / "password.txt"
        password_file.write_text(password + "\n", encoding="ascii")
        subprocess.run(
            [binaries / "initdb.exe", "-D", staging, "-U", "krug", "--auth=scram-sha-256",
             "--encoding=UTF8", "--no-locale", f"--pwfile={password_file}"],
            check=True,
        )
        staging.replace(data)
    return data


def run_windows(directory, options):
    settings = read_settings(directory, options)
    binaries = prepare_postgres(directory)
    password = settings["POSTGRES_PASSWORD"]
    data = initialize_database(directory, binaries, password)
    control = [binaries / "pg_ctl.exe", "-D", data]
    os.environ.update({
        "BOT_TOKEN": settings["BOT_TOKEN"],
        "DATABASE_URL": f"postgresql://krug:{password}@127.0.0.1:{PG_PORT}/postgres",
        "BIND_HOST": "127.0.0.1",
        "PORT": "18083",
        "SCANNER_BASE_URL": "",
        "DEMO_MODE": "1",
        **{key: settings.get(key, "") for key in ADMIN_ACCOUNTS},
    })
    config = Config.load()
    # Recover a PostgreSQL process left by an interrupted local run.
    existing = subprocess.run(control + ["status"], stdout=subprocess.DEVNULL, check=False)
    if existing.returncode != 0:
        subprocess.run(
            control + ["-l", directory / "postgres.log", "-o",
                       f"-h 127.0.0.1 -p {PG_PORT}", "-w", "start"],
            check=True,
        )
    try:
        print("КРУГ запускается. Оставь это окно открытым. Для остановки нажми Ctrl+C.", flush=True)
        asyncio.run(main(config))
    finally:
        subprocess.run(control + ["-m", "fast", "-w", "stop"], check=False)


def launch():
    import msvcrt

    parser = argparse.ArgumentParser()
    parser.add_argument("--new-token", action="store_true")
    parser.add_argument("--admins", action="store_true")
    options = parser.parse_args()
    directory = Path(os.environ["LOCALAPPDATA"]) / "KRUG"
    directory.mkdir(exist_ok=True)
    with (directory / "run.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            LOG.error("КРУГ уже запущен. Для изменения настроек сначала останови его.")
            return 1
        try:
            run_windows(directory, options)
        except KeyboardInterrupt:
            return 0
        except Exception as error:
            LOG.error("%s", error)
            return 1
    return 0


if __name__ == "__main__":
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    raise SystemExit(launch())
