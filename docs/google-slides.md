# Google Slides для клиентов: настройка (один раз, ~10 минут)

Всё делается **в аккаунте студии SlideLab**, а не в личном: клиенты видят владельца файла.

## 1. Проект и Drive API
1. Войдите в аккаунт SlideLab → https://console.cloud.google.com → вверху «Выбрать проект» → **Новый проект** → название `SlideLab` → Создать.
2. Меню ☰ → **APIs & Services → Library** → найдите **Google Drive API** → **Enable**.

## 2. Экран согласия (Google Auth Platform)
1. Меню ☰ → **Google Auth Platform** (или APIs & Services → OAuth consent screen) → **Get started**.
2. App name `SlideLab`, User support email — почта SlideLab → Next.
3. Audience: **External** → Next. Contact email — почта SlideLab → Next → согласиться → **Create**.
4. Раздел **Audience** → **Publish app** → Confirm. Без этого доступ бота отключится через 7 дней.
   Боту нужен только доступ к своим файлам (`drive.file`) — проверка приложения Google для этого не нужна.

## 3. Ключ клиента OAuth
1. Раздел **Clients** → **Create client** → тип **Web application**, имя `SlideLab bot`.
2. **Authorized redirect URIs** → Add URI → `https://developers.google.com/oauthplayground` → **Create**.
3. Скопируйте **Client ID** и **Client secret** (никому не пересылайте).

## 4. Токен доступа (OAuth Playground)
1. Откройте https://developers.google.com/oauthplayground (в браузере, где вошли в SlideLab).
2. Шестерёнка справа вверху → галочка **Use your own OAuth credentials** → вставьте Client ID и Client secret → Close.
3. Слева внизу в поле «Input your own scopes» вставьте `https://www.googleapis.com/auth/drive.file` → **Authorize APIs**.
4. Выберите аккаунт SlideLab → если Google скажет «приложение не проверено» — «Дополнительно» → «Перейти в SlideLab» → **Разрешить**.
5. **Exchange authorization code for tokens** → скопируйте **Refresh token**.

## 5. Render
Сервис тестового бота → **Environment** → Add:
- `GOOGLE_CLIENT_ID` — Client ID
- `GOOGLE_CLIENT_SECRET` — Client secret
- `GOOGLE_REFRESH_TOKEN` — Refresh token

**Save Changes** — бот перезапустится. Проверка: у готового заказа нажмите «Google Slides» — должна прийти ссылка
«…/copy». Файлы клиентов лежат в Диске SlideLab в папке «SlideLab — для клиентов».

Отозвать доступ бота: https://myaccount.google.com/permissions (в аккаунте SlideLab) → SlideLab → Удалить доступ.
