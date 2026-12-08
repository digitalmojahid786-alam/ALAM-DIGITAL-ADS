# ALAM DIGITAL ADS — Telegram Join Request Tracker (MVP)

This is a development starter, not a production-hardened SaaS deployment.

## What it does
- Multiple Telegram channels in one database.
- Multiple external landing pages, each assigned to a Telegram channel.
- Per-click Telegram invite links configured with `creates_join_request=true`.
- Captures Telegram `chat_join_request` events and maps the invite link back to a click.
- Tracks pending, approved, declined and left states.
- Counts a subscriber only after a Telegram `chat_member` update confirms membership.

## Telegram setup
1. Create a bot with BotFather.
2. Add the bot as an administrator to each target channel.
3. Grant `can_invite_users` and permission to receive member updates.
4. Configure webhook with `allowed_updates` containing `chat_join_request` and `chat_member`.
5. Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` in environment variables.

Example webhook registration (run securely on your server):
```bash
curl -X POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook" \
  -d "url=$PUBLIC_BASE_URL/telegram/webhook" \
  -d "secret_token=$TELEGRAM_WEBHOOK_SECRET" \
  -d 'allowed_updates=["chat_join_request","chat_member"]'
```

## Run locally
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# export the values from .env in your shell
uvicorn app:app --reload
```
Open `/` for dashboard and `/docs` for API documentation.

## Configure
Send admin API requests with header `X-Admin-Key: <ADMIN_API_KEY>`.

Add channel:
```bash
curl -X POST http://localhost:8000/admin/channels \
 -H "X-Admin-Key: $ADMIN_API_KEY" -H "Content-Type: application/json" \
 -d '{"title":"Main Channel","chat_id":"@yourchannel"}'
```

Add external landing page:
```bash
curl -X POST http://localhost:8000/admin/pages \
 -H "X-Admin-Key: $ADMIN_API_KEY" -H "Content-Type: application/json" \
 -d '{"name":"Offer A","domain":"https://offer.example","slug":"offer-a","channel_id":1,"pixel_id":"123456789"}'
```
The response contains a page-specific `site_key` and tracking script. Paste the script into that page's HTML. Add `data-alam-telegram` to its Telegram CTA element.

**Important:** use the generated script snippet as-is; it contains the page-specific key and configured slug. The development build enables permissive CORS for quick integration. Before production, restrict CORS to registered landing-page domains and enforce Origin/Referer checks. For a robust production integration, use a signed page token, CORS allowlist per page, rate limiting, bot webhook replay protection, Postgres, encrypted secrets, backups, user roles and audit logs.

## Important attribution limitations
- Attribution works when the visitor follows the per-click invite link created by this system and Telegram includes that invite link in its join-request update.
- Requests made through unrelated/direct links, forwarded links, public-channel join flows, or manual admin adds may be unattributed.
- The bot must be an admin in every channel and have invite-user permission. Telegram documents join-request updates and approval methods in its Bot API.
- Telegram user IDs are stored to deduplicate requests per channel. Treat them as personal data; restrict access and define a retention policy.
- A page view/click is not a Telegram subscriber. Only confirmed membership is counted as an approved subscriber.
