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

## Speech (optional, runs on your machine)
The `speech` service adds free Uzbek speech recognition and synthesis; no audio or text leaves the server.
It needs about 2.2 GB of RAM and a first build that downloads the models. Remove it and set `SPEECH_URL=` to switch it off.

- Audio saved without text (up to 10 minutes) gets its text written down; text you typed is never overwritten.
- `/say` (reply to your audio, or send it text) makes an AI voice beside the original, matched to the speaker's
  pitch. The original is used until you pick the AI voice, and you can switch back at any time.
- Owners can report a wrong text or voice. Reports go to the Telegram ids in `ADMINS`, who mark them resolved or
  declined, or reply to answer.
- Tests with the real models: `docker compose run --rm --no-deps speech python -m unittest -v`

Models: speech to text [rubaistt_v2_medium](https://huggingface.co/islomov/rubaistt_v2_medium) (Apache-2.0);
text to speech [Gapiring](https://pypi.org/project/gapiring/) by [Gapi](https://gapi.uz), an adaptation of Kyutai
Pocket TTS, CC BY 4.0.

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
- Redis caches inline results; Aiogram's MemoryStorage holds the simple FSM states.