# Find That Voice Bot

A minimal but production-usable Telegram inline voice search bot.

## Features
- Save voice messages with a custom text description.
- Instantly search and send saved voice messages in any chat using inline mode (`@botname query`).
- Simple Django admin panel to view users and voices.
- Built with Python, Aiogram 3, Django ORM, and PostgreSQL.

## How to Run Locally

### 1. Configure Environment
Copy the example environment file and edit it:
```bash
cp .env.example .env
```
Make sure to add your Telegram `BOT_TOKEN` in the `.env` file. (You can get one from [@BotFather](https://t.me/BotFather)).

### 2. Run with Docker Compose
```bash
docker-compose up -d --build
```

This starts these containers:
- `db`: PostgreSQL database
- `bot`: The Aiogram bot process
- `redis`: Cache for inline search results

The admin panel is optional: `docker compose --profile admin up -d admin` (port `8003`, localhost only).
After changing models, run `python manage.py makemigrations` and commit the new files.

### 3. Access Admin Panel
First, create a superuser for the Django admin:
```bash
docker-compose exec admin python manage.py createsuperuser
```

Then navigate to `http://localhost:8003/admin` in your browser.

## Mini App
The bot also serves a voice library (play, add text, sender profiles) on port 8080.
Telegram only opens it over HTTPS: set `WEBAPP_URL` to a public address. With a Cloudflare Tunnel, also set
`COMPOSE_PROFILES=tunnel`, `CLOUDFLARE_TUNNEL_ID` and `CLOUDFLARE_CREDENTIALS_FILE` in `.env`.

## Inline Mode Setup
To enable inline mode, you must talk to [@BotFather](https://t.me/BotFather):
1. Send `/mybots`
2. Select your bot
3. Go to **Bot Settings** -> **Inline Mode**
4. Click **Turn on**

## Architecture Notes
- We use Django purely for its excellent ORM and out-of-the-box Admin panel.
- The bot logic runs asynchronously using Aiogram 3.
- Database access from Aiogram handlers is wrapped in `sync_to_async` because Django's ORM is primarily synchronous.
- There is no Redis; Aiogram's MemoryStorage is used for simple FSM states.