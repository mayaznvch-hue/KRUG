import hmac
import json
import re
import time
from urllib.parse import parse_qsl

from aiohttp import web

from .config import ROOT

STATIC = ROOT / "static"
AUTH_MAX_AGE = 8 * 60 * 60
CSP = (
    "default-src 'none'; script-src 'self' https://telegram.org; "
    "style-src 'self'; img-src 'self'; connect-src 'self'; "
    "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org; "
    "base-uri 'none'; form-action 'self'"
)


def telegram_identity(init_data, token, *, now=None):
    if not init_data or len(init_data) > 8192:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=20)
        received = dict(pairs)
        if len(received) != len(pairs):
            return None
        signature = received.pop("hash")
        if not re.fullmatch(r"[a-f0-9]{64}", signature):
            return None
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(received.items()))
        secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
        calculated = hmac.new(secret, check_string.encode(), "sha256").hexdigest()
        if not hmac.compare_digest(calculated, signature):
            return None
        age = (time.time() if now is None else now) - int(received["auth_date"])
        if not -60 <= age <= AUTH_MAX_AGE:
            return None
        user = json.loads(received["user"])
        user_id = user.get("id") if isinstance(user, dict) else None
        if type(user_id) is int and 0 < user_id < 2**63:
            return user_id
    except (ValueError, KeyError):
        return None
    return None


def build_web(repo, config):
    app = web.Application(client_max_size=16 * 1024)

    async def health(_request):
        await repo.pool.fetchval("SELECT 1")
        return web.json_response({"status": "ok"})

    async def scanner(_request):
        return web.FileResponse(STATIC / "scan.html", headers={
            "Content-Security-Policy": CSP,
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        })

    async def entry_api(request):
        uid = telegram_identity(request.headers.get("X-Telegram-Init-Data", ""), config.token)
        if uid is None:
            return web.json_response({"status": "unauthorized"}, status=401)
        event_id = int(request.match_info["event"])
        if not 0 < event_id < 2**63:
            raise web.HTTPNotFound
        if request.method == "GET":
            event = await repo.event(event_id)
            if not event or not await repo.can_access(repo.pool, uid, event["club_id"]):
                return web.json_response({"status": "forbidden"}, status=403)
            return web.json_response({"status": "ok", "name": event["name"], "club": event["club"]},
                                     headers={"Cache-Control": "no-store"})
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            return web.json_response({"status": "invalid"}, status=400)
        if not isinstance(data, dict):
            return web.json_response({"status": "invalid"}, status=400)
        code = data.get("code")
        if not isinstance(code, str) or len(code) > 96:
            return web.json_response({"status": "invalid"}, status=400)
        result = await repo.scan(uid, event_id, code.strip())
        return web.json_response(result, status=403 if result["status"] == "forbidden" else 200,
                                 headers={"Cache-Control": "no-store"})

    app.router.add_get("/healthz", health)
    app.router.add_get(r"/scan/{event:[0-9]{1,19}}", scanner)
    app.router.add_route("POST", r"/api/scan/{event:[0-9]{1,19}}", entry_api)

    app.router.add_route("GET", r"/api/scan/{event:[0-9]{1,19}}", entry_api)
    app.router.add_static("/assets/", STATIC)
    return app
