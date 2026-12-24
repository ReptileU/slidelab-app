# SlideLab — карта проекта

Telegram-бот + мини-приложение (React) для заказа презентаций. Этот файл — чтобы не перечитывать весь проект ради одной правки:
найди раздел ниже, открой только нужный файл и только нужный кусок (grep → Read с offset/limit).

## Где что лежит

### Бэкенд (Python, `src/slidelab/`)
| Что меняем | Файл |
|---|---|
| Настройки, переменные окружения | `config.py` |
| Таблицы БД | `core/models/` (user, order, billing…) + миграция в `alembic/versions/` |
| Цены, срочность, скидка первого заказа | `core/services/pricing.py` |
| Заказ: создание, отмена, статусы, быстрая обложка | `core/services/orders.py` |
| Оплата, чеки, Stars | `core/services/payments.py` |
| Страница оплаты переводом `/pay/<токен>` (открывается в браузере; `PAY_SITE=0` — выключить) | `api/paypage_html.py` — вёрстка и тексты, `api/routes/paypage.py`, `core/services/paylink.py` — подписанная ссылка |
| Пакеты презентаций | `core/services/packages.py` |
| Баллы, кейсы, призы и шансы | `core/services/points.py` |
| Пригласить друга, приветственный кейс | `core/services/referrals.py` |
| Подарки | `core/services/gifts.py` |
| Конвейер заказа (папка orders/<id>: brief, review) | `core/services/pipeline.py` |
| Дизайнер на Claude API (сам делает обложку/презентацию/правки сразу после заказа) | `designer/`: `rules.md` — правила дизайна (промпт), `agent.py` — цикл с моделью, `render.py` — HTML → PNG/PDF/PPTX, `photos.py` — фото Wikimedia, `worker.py` — берёт заказы |
| Движок презентаций для задачи-дизайнера | `render/`: `DECK.md` — правила и макеты, `styles.json` — паспорта 12 стилей, `looks.py` — облик и проверка на похожесть, `engine.py` — макеты и статистика, `build.py` — сборка |
| Тексты бота (ru/uz/en) | `core/i18n/` |
| API для мини-приложения | `api/routes/` (orders, me, packages, catalog, gifts, support) |
| Команды и кнопки клиента в боте | `bot/routers/` (start, order, orders, payments, support) |
| Рабочее место команды | `bot/routers/staff/`: `cards.py` — кнопки на карточке заказа; `reports.py` — /stats, /users, /subs, /grant; `chat.py` — ответы клиентам; `tools.py` — /emoji, /demo, /logo |
| Сообщения клиенту и команде, клавиатуры | `telegram/flows.py`, `telegram/keyboards.py`, `telegram/views.py`, `telegram/notifier.py` |

### Мини-приложение (`webapp/src/`)
| Что меняем | Файл |
|---|---|
| Экраны | `screens/` (Home, NewOrder — анкета «один вопрос — один экран», QuickCover — бесплатная обложка, OrderDetail, Orders, Packages, Profile, Invite, Styles, Done, Demo) |
| Общие кусочки интерфейса | `ui/index.tsx` (кнопки, поля, группы) |
| Анкета: блоки и выбор дизайна; живая обложка сверху | `ui/FormKit.tsx`; `ui/SlidePreview.tsx` |
| Кейсы и рулетка | `ui/PointsCase.tsx`, выпадение — `ui/LuckyPack.tsx` |
| Карты: пакет / скидка / купон | `ui/PackCard.tsx`, `ui/Discount.tsx`, `ui/Coupon.tsx` |
| Запросы к API, типы | `lib/api.ts`, `lib/types.ts` |
| Переходы из бота (`?go=…`) | `main.tsx` |
| **Тексты** | `lib/i18n/`: `form.ts` (анкета), `order.ts` (экран заказа), `rewards.ts` (баллы, кейсы, рефералка), `wallet.ts` (пакеты, оплата), `common.ts` (остальное). В каждом файле ru, uz и en; ключ добавляется во все три |
| **Стили** | `styles/NN-раздел.css` (список — в `styles.css`): анкета → `15-form.css`, кейсы и баллы → `12-points-cases.css`, приглашение → `13-invite.css`, пакеты → `07-packages.css`, ПК-раскладка → `09-desktop.css`. Порядок файлов важен: чем позже, тем сильнее правило |

### Тесты (`tests/`)
По файлу на тему: test_orders, test_payments, test_points, test_referrals, test_quick_cover, test_api, test_bot_flow, test_staff_users, test_render_engine…

> Конструктор презентаций («Собрать самому») убран из мини-приложения 22.12.2026; на сервере остались `/decks`, `/research`
> и таблицы `decks`, `deck_assets`, `credits_ledger`. Экраны — в истории git.

## Команды
```bash
uv run ruff check --fix src tests && uv run ruff format src tests && uv run mypy src
uv run pytest -q                       # нужен TEST_DATABASE_URL для Postgres-тестов, иначе SQLite
cd webapp && npm run build             # tsc + vite; сборка лежит в webapp/dist
uv run alembic revision -m "..."       # новая миграция (render_as_batch для SQLite)
```

## Ветки и выкладка
- `main` — основная ветка, все правки сначала идут сюда.
- Основной бот @slidelab_order_bot с 24.12.2026 работает на Render (https://slidelab.onrender.com), бот на компьютере владельца остановлен
  (`stop_bot.bat`). `update_bot.bat` и `restart_bot.bat` запускать не нужно: они снимут webhook и заберут бота у сервера.
- Движок презентаций и задача-дизайнер берут код из `main`, а не из `cloud`.
- `cloud` — ветка, из которой Render сам выкладывает основного бота (`render.yaml`): push сюда = выкладка клиентам. После коммита в main обновлять так: `git checkout cloud && git merge --no-edit main` → если `alembic heads` показывает две головы, сделать merge-ревизию → тесты → `git push origin cloud` → вернуться в main.

## Инструменты для интерфейса (навыки в `.claude/skills/`, подхватываются сами)
- `DESIGN.md` в корне — дизайн-система мини-приложения: цвета, шрифт, радиусы, раскладка. Читать перед правкой интерфейса.
- `web-design-guidelines` (Vercel) — аудит экрана по правилам доступности и UX; правила лежат в навыке, сеть не нужна.
- `design-taste-frontend` (Taste Skill) — «анти-шаблонный» дизайн; рассчитан на сайты и лендинги, для мини-приложения
  брать только принципы, монохромный стиль из `DESIGN.md` важнее. Нужны Node 22+ и Chrome.
- `image-to-code` — сверстать экран по скриншоту-референсу (клиент или конкурент прислал картинку).
- `playwright-cli` (Microsoft) — открыть страницу в браузере, кликнуть, сделать скриншот и проверить, что получилось.
  Нужен `npm install -g @playwright/cli@latest`. Скриншоты — по правилу экономии ниже.
- Готовые DESIGN.md чужих сайтов (github.com/VoltAgent/awesome-design-md) — только как образец структуры:
  чужой фирменный стиль в наш продукт не копируем.

## Как экономить лимит
- Не читать большие файлы целиком: сначала `grep -n`, потом `Read` с offset/limit.
- Скриншоты мини-приложения (Playwright) — только когда просят или когда меняется вёрстка, а не на каждую правку текста.
- Мелкие правки — пачкой, в новом чате; эта карта даёт нужный контекст.

## Нельзя
- Коммитить токены, `.env`, `settings.txt`, ключи (PIPELINE_KEY) и данные клиентов — репозиторий публичный.
- Выводить в чат токен бота и строки подключения к БД.
