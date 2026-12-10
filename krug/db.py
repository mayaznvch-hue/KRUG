import secrets

from .config import PILOT_CLUB, ROOT, TICKET_PATTERN

RANKING = """
WITH totals AS (
    SELECT e.club_id, t.user_id, count(*) AS visits, count(*) * 11 AS points
    FROM visits v JOIN tickets t ON t.id = v.ticket_id JOIN events e ON e.id = t.event_id
    GROUP BY e.club_id, t.user_id
), ranks AS (
    SELECT *, rank() OVER (PARTITION BY club_id ORDER BY points DESC) AS place FROM totals
)
"""
EVENT = """
SELECT e.*, c.name AS club, c.address,
       (SELECT count(*) FROM tickets t WHERE t.event_id=e.id) AS issued
FROM events e JOIN clubs c ON c.id=e.club_id
"""


class Repository:
    def __init__(self, pool, admins):
        self.pool = pool
        self.admins = admins

    async def initialize(self):
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(810236)")
            await conn.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
            await conn.execute(
                "INSERT INTO clubs(name,address) VALUES($1,'') ON CONFLICT(name) DO NOTHING",
                PILOT_CLUB,
            )

    async def guest(self, uid):
        return await self.pool.fetchrow("SELECT * FROM guests WHERE id=$1", uid)

    async def register(self, uid, name, nickname, version):
        await self.pool.execute("""
            INSERT INTO guests(id,name,nickname,consent_version) VALUES($1,$2,$3,$4)
            ON CONFLICT(id) DO UPDATE SET name=$2,nickname=$3,consent_version=$4,consent_at=now()
        """, uid, name, nickname, version)

    async def delete_guest(self, uid):
        async with self.pool.acquire() as conn, conn.transaction():
            # Serialize deletion with issuing or scanning tickets for this guest.
            await conn.fetchval("SELECT id FROM guests WHERE id=$1 FOR UPDATE", uid)
            await conn.execute("DELETE FROM guests WHERE id=$1", uid)

    async def clubs(self, uid=None, manager=False):
        if uid is None or uid in self.admins:
            return await self.pool.fetch("SELECT * FROM clubs ORDER BY name,id")
        return await self.pool.fetch("""
            SELECT c.* FROM clubs c JOIN staff s ON s.club_id=c.id
            WHERE s.user_id=$1 AND (NOT $2 OR s.role='manager') ORDER BY c.name,c.id
        """, uid, manager)

    async def can_access(self, conn, uid, club, manager=False):
        if uid in self.admins:
            return await conn.fetchval("SELECT EXISTS(SELECT 1 FROM clubs WHERE id=$1)", club)
        return bool(await conn.fetchval("""
            SELECT role FROM staff WHERE user_id=$1 AND club_id=$2
            AND (NOT $3 OR role='manager')
        """, uid, club, manager))

    async def add_club(self, name, address):
        return await self.pool.fetchval("""
            INSERT INTO clubs(name,address) VALUES($1,$2) ON CONFLICT(name) DO NOTHING RETURNING id
        """, name, address)

    async def update_address(self, actor, club, address):
        if await self.can_access(self.pool, actor, club, manager=True):
            await self.pool.execute("UPDATE clubs SET address=$2 WHERE id=$1", club, address)
            return True
        return False

    async def set_staff(self, actor, club, uid, role):
        if actor in self.admins:
            allowed = await self.can_access(self.pool, actor, club)
            if not allowed:
                return False
            if role == "remove":
                await self.pool.execute("DELETE FROM staff WHERE club_id=$1 AND user_id=$2", club, uid)
            else:
                await self.pool.execute("""
                    INSERT INTO staff(club_id,user_id,role) VALUES($1,$2,$3)
                    ON CONFLICT(club_id,user_id) DO UPDATE SET role=$3
                """, club, uid, role)
            return True

        # Club admins manage door staff only. The SQL guard also protects against a race
        # with a project admin promoting the target to club admin.
        if role == "manager" or not await self.can_access(self.pool, actor, club, manager=True):
            return False
        if role == "remove":
            result = await self.pool.execute(
                "DELETE FROM staff WHERE club_id=$1 AND user_id=$2 AND role='door'", club, uid,
            )
            return result == "DELETE 1"
        result = await self.pool.execute("""
            INSERT INTO staff(club_id,user_id,role) VALUES($1,$2,'door')
            ON CONFLICT(club_id,user_id) DO UPDATE SET role='door' WHERE staff.role='door'
        """, club, uid)
        return result == "INSERT 0 1"

    async def staff_for(self, club):
        return await self.pool.fetch("""
            SELECT s.user_id,s.role,g.name FROM staff s LEFT JOIN guests g ON g.id=s.user_id
            WHERE s.club_id=$1 ORDER BY s.role,s.user_id
        """, club)

    async def add_event(self, uid, club, fields):
        if not await self.can_access(self.pool, uid, club, manager=True):
            return None
        return await self.pool.fetchval("""
            INSERT INTO events(club_id,name,starts_at,description,lineup,photo,price,capacity,created_by)
            VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id
        """, club, fields["name"], fields["starts_at"], fields["description"], fields["lineup"],
            fields["photo"], fields["price"], fields["capacity"], uid)

    async def cancel_event(self, uid, event_id):
        async with self.pool.acquire() as conn, conn.transaction():
            event = await conn.fetchrow("SELECT club_id, canceled, starts_at <= clock_timestamp() AS started FROM events WHERE id=$1 FOR UPDATE", event_id)
            if (not event or event["canceled"] or event["started"]
                    or not await self.can_access(conn, uid, event["club_id"], True)):
                return False
            await conn.execute("UPDATE events SET canceled=true WHERE id=$1", event_id)
            return True

    async def agenda(self, club, offset, limit):
        return await self.pool.fetch(EVENT + """
            WHERE NOT e.canceled AND e.starts_at + interval '12 hours' > now()
            AND ($1::bigint IS NULL OR e.club_id=$1)
            ORDER BY e.starts_at,e.id LIMIT $2 OFFSET $3
        """, club, limit, offset)

    async def event(self, event_id):
        return await self.pool.fetchrow(EVENT + " WHERE e.id=$1", event_id)

    async def issue(self, uid, event_id, version):
        async with self.pool.acquire() as conn, conn.transaction():
            event = await conn.fetchrow("""
                SELECT *, starts_at + interval '12 hours' > clock_timestamp() AS open
                FROM events WHERE id=$1 FOR UPDATE
            """, event_id)
            if not event or event["canceled"] or not event["open"]:
                return "closed", None
            if not await conn.fetchval(
                "SELECT id FROM guests WHERE id=$1 AND consent_version=$2 FOR KEY SHARE", uid, version,
            ):
                return "guest", None
            code = await conn.fetchval(
                "SELECT code FROM tickets WHERE event_id=$1 AND user_id=$2", event_id, uid,
            )
            if code:
                return "ok", code
            if await conn.fetchval("SELECT count(*) FROM tickets WHERE event_id=$1", event_id) >= event["capacity"]:
                return "full", None
            code = "KRUG1-" + secrets.token_urlsafe(24)
            await conn.execute(
                "INSERT INTO tickets(event_id,user_id,code) VALUES($1,$2,$3)", event_id, uid, code,
            )
            return "ok", code

    async def tickets(self, uid, offset, limit):
        return await self.pool.fetch("""
            SELECT e.id,e.name,e.starts_at,e.canceled,c.name AS club,
              (v.ticket_id IS NOT NULL) AS used, t.code
            FROM tickets t JOIN events e ON e.id=t.event_id JOIN clubs c ON c.id=e.club_id
            LEFT JOIN visits v ON v.ticket_id=t.id WHERE t.user_id=$1
            ORDER BY e.starts_at DESC,e.id DESC LIMIT $2 OFFSET $3
        """, uid, limit, offset)

    async def ticket(self, uid, event_id):
        return await self.pool.fetchrow("""
            SELECT t.code,e.name,e.starts_at,e.canceled,c.name AS club,(v.ticket_id IS NOT NULL) AS used,
                   e.starts_at + interval '12 hours' < now() AS expired
            FROM tickets t JOIN events e ON e.id=t.event_id JOIN clubs c ON c.id=e.club_id
            LEFT JOIN visits v ON v.ticket_id=t.id WHERE t.user_id=$1 AND e.id=$2
        """, uid, event_id)

    async def scan_events(self, uid):
        return await self.pool.fetch("""
            SELECT e.id,e.name,e.starts_at,c.name AS club,
                e.starts_at - interval '2 hours' <= now() AS ready
            FROM events e JOIN clubs c ON c.id=e.club_id
            WHERE NOT e.canceled AND e.starts_at + interval '12 hours' >= now()
              AND ($2 OR EXISTS(SELECT 1 FROM staff s WHERE s.club_id=e.club_id AND s.user_id=$1))
            ORDER BY e.starts_at,e.id LIMIT 50
        """, uid, uid in self.admins)

    async def scan(self, uid, event_id, code):
        async with self.pool.acquire() as conn, conn.transaction():
            event = await conn.fetchrow("""
                SELECT club_id,canceled, clock_timestamp() BETWEEN starts_at - interval '2 hours'
                    AND starts_at + interval '12 hours' AS open
                FROM events WHERE id=$1 FOR SHARE
            """, event_id)
            if not event or not await self.can_access(conn, uid, event["club_id"]):
                return {"status": "forbidden"}
            if event["canceled"] or not event["open"]:
                return {"status": "closed"}
            if not TICKET_PATTERN.fullmatch(code):
                return {"status": "invalid"}
            ticket = await conn.fetchrow("SELECT * FROM tickets WHERE code=$1", code)
            if not ticket:
                return {"status": "invalid"}
            if ticket["event_id"] != event_id:
                return {"status": "wrong_event"}
            guest = await conn.fetchrow("SELECT name,nickname FROM guests WHERE id=$1 FOR KEY SHARE", ticket["user_id"])
            if not guest:
                return {"status": "invalid"}
            checked = await conn.fetchval("""
                INSERT INTO visits(ticket_id,scanned_by) VALUES($1,$2)
                ON CONFLICT(ticket_id) DO NOTHING RETURNING ticket_id
            """, ticket["id"], uid)
            count = await conn.fetchval("""
                SELECT count(*) FROM visits v JOIN tickets t ON t.id=v.ticket_id
                  JOIN events e ON e.id=t.event_id WHERE t.user_id=$1 AND e.club_id=$2
            """, ticket["user_id"], event["club_id"])
            return {"status": "ok" if checked else "used", "name": guest["name"],
                    "nickname": guest["nickname"], "visits": count}

    async def guest_ranks(self, uid):
        return await self.pool.fetch(RANKING + """
            SELECT c.name,r.visits,r.place,r.points FROM ranks r JOIN clubs c ON c.id=r.club_id
            WHERE r.user_id=$1 ORDER BY r.visits DESC,c.name
        """, uid)

    async def top_guests(self, club):
        return await self.pool.fetch(RANKING + """
            SELECT g.name,g.nickname,r.visits,r.place,r.points FROM ranks r JOIN guests g ON g.id=r.user_id
            WHERE r.club_id=$1 ORDER BY r.place,g.name,g.id LIMIT 10
        """, club)

    async def club_events(self, club, offset, limit):
        return await self.pool.fetch("""
            SELECT e.id,e.name,e.starts_at,e.canceled,e.capacity,count(t.id) AS tickets,count(v.ticket_id) AS visits
            FROM events e LEFT JOIN tickets t ON t.event_id=e.id LEFT JOIN visits v ON v.ticket_id=t.id
            WHERE e.club_id=$1 GROUP BY e.id ORDER BY e.starts_at DESC,e.id DESC LIMIT $2 OFFSET $3
        """, club, limit, offset)

    async def club_ranks(self):
        return await self.pool.fetch(RANKING + """
            SELECT c.id,c.name,count(r.user_id) AS guests,count(r.user_id) FILTER (WHERE r.visits>=2) AS returned
            FROM clubs c LEFT JOIN ranks r ON r.club_id=c.id GROUP BY c.id
            ORDER BY (count(r.user_id) FILTER (WHERE r.visits>=2))::numeric
                   / NULLIF(count(r.user_id),0) DESC NULLS LAST, count(r.user_id) DESC, c.name
        """)

    async def overview(self):
        return await self.pool.fetchrow("""
            SELECT (SELECT count(*) FROM guests) AS guests,(SELECT count(*) FROM clubs) AS clubs,
                   (SELECT count(*) FROM events WHERE NOT canceled) AS events,
                   (SELECT count(*) FROM tickets) AS tickets,(SELECT count(*) FROM visits) AS visits
        """)
