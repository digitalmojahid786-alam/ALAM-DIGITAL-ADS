import os, secrets, sqlite3, time, hmac, hashlib
from urllib.parse import urlencode
import httpx
from fastapi import FastAPI, HTTPException, Request, Header
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, HttpUrl

DB = os.getenv("DATABASE_PATH", "alam_tracker.db")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ADMIN_KEY = os.getenv("ADMIN_API_KEY", "change-this-long-random-key")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://your-domain.example")
WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")

app = FastAPI(title="ALAM DIGITAL ADS — Telegram Join Request Tracker")
# Development default; restrict origins to registered landing pages before production.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET","POST","OPTIONS"], allow_headers=["Content-Type","X-Alam-Site-Key","X-Admin-Key"])

def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS channels(
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          chat_id TEXT NOT NULL UNIQUE, enabled INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS pages(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
          domain TEXT NOT NULL, slug TEXT NOT NULL UNIQUE, channel_id INTEGER NOT NULL,
          pixel_id TEXT, site_key TEXT NOT NULL UNIQUE,
          FOREIGN KEY(channel_id) REFERENCES channels(id)
        );
        CREATE TABLE IF NOT EXISTS clicks(
          id INTEGER PRIMARY KEY AUTOINCREMENT, click_id TEXT NOT NULL UNIQUE,
          page_id INTEGER NOT NULL, created_at INTEGER NOT NULL,
          ip_hash TEXT, user_agent TEXT, referrer TEXT, utm_json TEXT,
          FOREIGN KEY(page_id) REFERENCES pages(id)
        );
        CREATE TABLE IF NOT EXISTS invite_links(
          id INTEGER PRIMARY KEY AUTOINCREMENT, click_id TEXT NOT NULL UNIQUE,
          channel_id INTEGER NOT NULL, invite_link TEXT NOT NULL UNIQUE,
          created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS join_requests(
          id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER NOT NULL,
          telegram_user_id TEXT NOT NULL, click_id TEXT, invite_link TEXT,
          status TEXT NOT NULL DEFAULT 'pending', requested_at INTEGER NOT NULL,
          decided_at INTEGER, UNIQUE(channel_id, telegram_user_id)
        );
        CREATE TABLE IF NOT EXISTS events(
          id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL,
          channel_id INTEGER, telegram_user_id TEXT, click_id TEXT,
          created_at INTEGER NOT NULL, payload TEXT
        );
        """)
init_db()

def require_admin(key):
    if not key or not hmac.compare_digest(key, ADMIN_KEY):
        raise HTTPException(401, "Invalid admin API key")

async def tg(method, payload):
    if not BOT_TOKEN:
        raise HTTPException(503, "TELEGRAM_BOT_TOKEN is not configured")
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", json=payload)
    data = r.json()
    if not data.get("ok"):
        raise HTTPException(502, f"Telegram API error: {data.get('description','unknown')}")
    return data["result"]

class ChannelIn(BaseModel):
    title: str
    chat_id: str

class PageIn(BaseModel):
    name: str
    domain: str
    slug: str
    channel_id: int
    pixel_id: str | None = None

class ClickIn(BaseModel):
    slug: str
    referrer: str | None = None
    user_agent: str | None = None
    utm_source: str | None = None
    utm_medium: str | None = None
    utm_campaign: str | None = None
    utm_content: str | None = None
    fbclid: str | None = None

@app.get("/", response_class=HTMLResponse)
def home():
    return open("static/index.html", encoding="utf-8").read()

@app.get("/health")
def health():
    return {"ok": True, "brand": "ALAM DIGITAL ADS"}

@app.post("/admin/channels")
def add_channel(body: ChannelIn, x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        try:
            cur = c.execute("INSERT INTO channels(title,chat_id) VALUES(?,?)",
                            (body.title, body.chat_id))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Channel already exists")
        return {"id": cur.lastrowid, "title": body.title, "chat_id": body.chat_id}

@app.get("/admin/channels")
def channels(x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        return [dict(x) for x in c.execute("SELECT * FROM channels ORDER BY id DESC")]

@app.post("/admin/pages")
def add_page(body: PageIn, x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    slug = body.slug.strip().lower()
    if not slug.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(400, "Slug may contain letters, numbers, hyphens and underscores")
    with db() as c:
        if not c.execute("SELECT id FROM channels WHERE id=? AND enabled=1", (body.channel_id,)).fetchone():
            raise HTTPException(404, "Enabled channel not found")
        site_key = secrets.token_urlsafe(24)
        try:
            cur = c.execute("""INSERT INTO pages(name,domain,slug,channel_id,pixel_id,site_key)
                VALUES(?,?,?,?,?,?)""",
                (body.name, body.domain, slug, body.channel_id, body.pixel_id, site_key))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Slug already exists")
        return {"id": cur.lastrowid, "slug": slug, "site_key": site_key,
                "tracking_script": f'<script async src="{PUBLIC_BASE_URL}/tracker.js" data-alam-key="{site_key}" data-alam-slug="{slug}"></script>'}

@app.get("/admin/pages")
def pages(x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        return [dict(x) for x in c.execute("""SELECT p.id,p.name,p.domain,p.slug,p.pixel_id,p.site_key,
            ch.title AS channel_title FROM pages p JOIN channels ch ON ch.id=p.channel_id ORDER BY p.id DESC""")]

@app.post("/track/click")
def track_click(body: ClickIn, request: Request, x_alam_site_key: str = Header(default="")):
    with db() as c:
        page = c.execute("SELECT * FROM pages WHERE slug=? AND site_key=?", (body.slug, x_alam_site_key)).fetchone()
        if not page:
            raise HTTPException(403, "Invalid landing page key")
        click_id = secrets.token_urlsafe(18)
        ip = request.client.host if request.client else ""
        ip_hash = hashlib.sha256(ip.encode()).hexdigest() if ip else None
        utms = {k:v for k,v in body.model_dump().items() if k.startswith("utm_") or k=="fbclid" if v}
        import json
        c.execute("""INSERT INTO clicks(click_id,page_id,created_at,ip_hash,user_agent,referrer,utm_json)
            VALUES(?,?,?,?,?,?,?)""",
            (click_id,page["id"],int(time.time()),ip_hash,body.user_agent,body.referrer,json.dumps(utms)))
        return {"click_id": click_id, "channel_id": page["channel_id"]}

@app.post("/track/invite")
async def create_invite(request: Request):
    data = await request.json()
    click_id = data.get("click_id")
    with db() as c:
        row = c.execute("""SELECT cl.click_id,p.channel_id,ch.chat_id FROM clicks cl
            JOIN pages p ON p.id=cl.page_id JOIN channels ch ON ch.id=p.channel_id
            WHERE cl.click_id=? AND ch.enabled=1""", (click_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown click")
        existing = c.execute("SELECT invite_link FROM invite_links WHERE click_id=?", (click_id,)).fetchone()
        if existing:
            return {"invite_url": existing["invite_link"]}
    result = await tg("createChatInviteLink", {
        "chat_id": row["chat_id"], "creates_join_request": True,
        "name": ("alam-" + click_id[:20])[:32]
    })
    with db() as c:
        c.execute("INSERT OR IGNORE INTO invite_links(click_id,channel_id,invite_link,created_at) VALUES(?,?,?,?)",
                  (click_id,row["channel_id"],result["invite_link"],int(time.time())))
    return {"invite_url": result["invite_link"]}

@app.post("/telegram/webhook")
async def telegram_webhook(request: Request, x_telegram_bot_api_secret_token: str = Header(default="")):
    if WEBHOOK_SECRET and not hmac.compare_digest(x_telegram_bot_api_secret_token, WEBHOOK_SECRET):
        raise HTTPException(403, "Invalid webhook secret")
    update = await request.json()
    jr = update.get("chat_join_request")
    if jr:
        chat_id = str(jr["chat"]["id"])
        user_id = str(jr["from"]["id"])
        invite = (jr.get("invite_link") or {}).get("invite_link")
        with db() as c:
            channel = c.execute("SELECT id FROM channels WHERE chat_id=?", (chat_id,)).fetchone()
            if channel:
                mapped = c.execute("SELECT click_id FROM invite_links WHERE invite_link=?", (invite,)).fetchone() if invite else None
                click_id = mapped["click_id"] if mapped else None
                c.execute("""INSERT INTO join_requests(channel_id,telegram_user_id,click_id,invite_link,status,requested_at)
                    VALUES(?,?,?,?, 'pending', ?) ON CONFLICT(channel_id,telegram_user_id)
                    DO UPDATE SET click_id=excluded.click_id, invite_link=excluded.invite_link,
                    status='pending', requested_at=excluded.requested_at, decided_at=NULL""",
                    (channel["id"],user_id,click_id,invite,int(time.time())))
                c.execute("INSERT INTO events(event_type,channel_id,telegram_user_id,click_id,created_at,payload) VALUES(?,?,?,?,?,?)",
                          ("join_request",channel["id"],user_id,click_id,int(time.time()),"{}"))
    # A chat_member update confirms the actual membership state, including admin approvals.
    cm = update.get("chat_member")
    if cm:
        chat_id = str(cm["chat"]["id"])
        user_id = str(cm["new_chat_member"]["user"]["id"])
        new_status = cm["new_chat_member"]["status"]
        old_status = cm["old_chat_member"]["status"]
        with db() as c:
            channel = c.execute("SELECT id FROM channels WHERE chat_id=?", (chat_id,)).fetchone()
            if channel:
                row = c.execute("SELECT click_id FROM join_requests WHERE channel_id=? AND telegram_user_id=?",
                                (channel["id"],user_id)).fetchone()
                click_id = row["click_id"] if row else None
                if new_status in ("member","administrator","creator") and old_status in ("left","kicked","restricted"):
                    c.execute("""UPDATE join_requests SET status='approved',decided_at=?
                        WHERE channel_id=? AND telegram_user_id=?""", (int(time.time()),channel["id"],user_id))
                    c.execute("INSERT INTO events(event_type,channel_id,telegram_user_id,click_id,created_at,payload) VALUES(?,?,?,?,?,?)",
                              ("subscriber_joined",channel["id"],user_id,click_id,int(time.time()),"{}"))
                elif new_status in ("left","kicked"):
                    c.execute("""UPDATE join_requests SET status='left',decided_at=?
                        WHERE channel_id=? AND telegram_user_id=?""", (int(time.time()),channel["id"],user_id))
                    c.execute("INSERT INTO events(event_type,channel_id,telegram_user_id,click_id,created_at,payload) VALUES(?,?,?,?,?,?)",
                              ("subscriber_left",channel["id"],user_id,click_id,int(time.time()),"{}"))
    return {"ok": True}

@app.post("/admin/requests/{request_id}/approve")
async def approve(request_id: int, x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        row = c.execute("""SELECT r.*,ch.chat_id FROM join_requests r JOIN channels ch ON ch.id=r.channel_id
            WHERE r.id=?""", (request_id,)).fetchone()
        if not row: raise HTTPException(404, "Request not found")
        if row["status"] != "pending": raise HTTPException(409, "Request is not pending")
    await tg("approveChatJoinRequest", {"chat_id": row["chat_id"], "user_id": int(row["telegram_user_id"])})
    return {"ok": True, "message": "Approval sent; subscriber count is confirmed by chat_member webhook."}

@app.post("/admin/requests/{request_id}/decline")
async def decline(request_id: int, x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        row = c.execute("""SELECT r.*,ch.chat_id FROM join_requests r JOIN channels ch ON ch.id=r.channel_id
            WHERE r.id=?""", (request_id,)).fetchone()
        if not row: raise HTTPException(404, "Request not found")
        if row["status"] != "pending": raise HTTPException(409, "Request is not pending")
    await tg("declineChatJoinRequest", {"chat_id": row["chat_id"], "user_id": int(row["telegram_user_id"])})
    with db() as c:
        c.execute("UPDATE join_requests SET status='declined',decided_at=? WHERE id=?", (int(time.time()),request_id))
    return {"ok": True}

@app.get("/admin/summary")
def summary(x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        clicks = c.execute("SELECT COUNT(*) n FROM clicks").fetchone()["n"]
        pending = c.execute("SELECT COUNT(*) n FROM join_requests WHERE status='pending'").fetchone()["n"]
        approved = c.execute("SELECT COUNT(*) n FROM join_requests WHERE status='approved'").fetchone()["n"]
        declined = c.execute("SELECT COUNT(*) n FROM join_requests WHERE status='declined'").fetchone()["n"]
        left = c.execute("SELECT COUNT(*) n FROM join_requests WHERE status='left'").fetchone()["n"]
        pages = c.execute("SELECT COUNT(*) n FROM pages").fetchone()["n"]
        channels = c.execute("SELECT COUNT(*) n FROM channels WHERE enabled=1").fetchone()["n"]
        return {"clicks":clicks,"pending_requests":pending,"approved_subscribers":approved,
                "declined_requests":declined,"left_members":left,"landing_pages":pages,"active_channels":channels}

@app.get("/admin/requests")
def requests(x_admin_key: str = Header(default="")):
    require_admin(x_admin_key)
    with db() as c:
        return [dict(x) for x in c.execute("""SELECT r.id,r.telegram_user_id,r.status,r.requested_at,
            r.decided_at,r.click_id,ch.title channel_title,p.name landing_page
            FROM join_requests r JOIN channels ch ON ch.id=r.channel_id
            LEFT JOIN clicks cl ON cl.click_id=r.click_id LEFT JOIN pages p ON p.id=cl.page_id
            ORDER BY r.requested_at DESC LIMIT 500""")]

app.mount("/", StaticFiles(directory="static", html=True), name="static")
