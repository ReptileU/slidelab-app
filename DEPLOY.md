# SlideLab на сервере — один бот, без компьютера, с переездом в любой момент

Бот, API и Mini App — один Docker-образ (`Dockerfile`, запуск `src/slidelab/cloud.py`). Всё состояние — в одной базе
PostgreSQL: пользователи, заказы, оплаты и файлы заказов (таблица `stored_files`, на диск сервера — при запуске).
Поэтому переезд на другой сервер, другую базу или другой домен — это три вещи: образ, копия базы и переменные окружения.

## Что настраивается переменными (ничего не зашито в код)

| Переменная | Что это |
|---|---|
| `DATABASE_URL` | любая PostgreSQL: своя на сервере, Railway, Neon, Supabase… (`postgres://…` подходит как есть) |
| `PUBLIC_URL` | адрес бота, например `https://bot.slidelab.uz`. Из него webhook Telegram и кнопка Mini App. Без него берётся адрес хостинга (Render, Railway) |
| `BOT_TOKEN`, `ADMIN_ID`, `PIPELINE_KEY`, `PAY_*` и остальные | как в `.env.example` / `deploy/.env.example` |

Бот при каждом запуске сам ставит webhook на `PUBLIC_URL` — после смены домена или сервера в BotFather ничего менять не нужно,
кроме ссылки Main App, если она там вписана вручную.

## Вариант А: хостинг с Docker (Railway и подобные)
1. Новый проект из репозитория `ReptileU/slidelab-app`, ветка `main` — хостинг соберёт `Dockerfile` сам.
2. Добавить PostgreSQL в тот же проект и передать её адрес в `DATABASE_URL`.
3. Вписать переменные бота. Свой домен — в настройках хостинга, затем `PUBLIC_URL=https://<домен>`.

## Вариант Б: свой сервер (VPS в Ташкенте или где угодно)
Нужны Docker и домен, A-запись которого указывает на IP сервера.
```bash
git clone https://github.com/ReptileU/slidelab-app && cd slidelab-app/deploy
cp .env.example .env    # DOMAIN, POSTGRES_PASSWORD и переменные бота
docker compose up -d --build
```
HTTPS-сертификат Caddy получает и продлевает сам. Копия базы — `deploy/backup.sh` (удобно раз в сутки по cron).
Обновить бота: `git pull && docker compose up -d --build`.

## Перенос данных
- **С компьютера в новую базу** (один раз): остановить бота на компьютере, в его `.env` вписать
  `CLOUD_DATABASE_URL=<адрес новой базы>`, запустить `cloud_push.bat`. Внимание: push очищает целевую базу.
- **С сервера на сервер**: остановить старый бот, затем
  `pg_dump -Fc "<старая база>" > slidelab.dump` и `pg_restore --clean --no-owner -d "<новая база>" slidelab.dump`
  (на своём сервере — `docker compose exec -T db pg_restore -U slidelab -d slidelab --clean < slidelab.dump`),
  запустить бот на новом месте. Старый не запускать: два бота с одним токеном мешают друг другу.
- **Обратно на компьютер**: `cloud_pull.bat` (см. `CLOUD.md`, раздел «Откат»).

## Домен
`.uz` регистрируется у аккредитованного регистратора на владельца. В DNS: A-запись на IP своего сервера
или CNAME на адрес хостинга (его покажет хостинг при подключении домена). Сменить домен = новая DNS-запись + `PUBLIC_URL`.
