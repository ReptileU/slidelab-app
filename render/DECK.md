# deck.json — как описать презентацию для движка SlideLab

Собирается командой `python3 render/build.py <папка> --name "<Тема>"` (обложка: `--cover`).
В папке — `deck.json` и `assets/` с фото. Слайд 16:9, координаты в дюймах (ширина 13,333, высота 7,5).
Примеры: `decks/gta_order4/deck.json` (тёмная неоновая тема), `decks/aral/deck.json` (светлая тема).

## Верх файла

```json
{"title": "Тема", "theme": {...}, "slides": [ ... ]}
```

`theme` — палитра под тему заказа (каждый раз своя, не копировать чужую):
`bg` фон, `ink` текст, `muted` второстепенный текст, `accent` главный акцент, `accent2` второй акцент,
`paper` плашки, `dark` тёмный фон, `on_dark` текст на тёмном. Необязательно: `title_font`
(`Unbounded` / `Montserrat` / `PT Serif`), `title_weight` (700/800), `num_font`.

## Фото

`"image": {"file": "имя.jpg", "credit": "Фото: Автор, лицензия / Источник", "focus": [0.5, 0.5]}`
— файл в `assets/`; `focus` — какая точка кадра важна при обрезке (0..1). Без файла движок ставит заглушку
и пишет предупреждение «Нет фото». `credit` печатается на слайде — у каждого чужого фото он обязателен.

## Макеты (`layout`)

| layout | для чего | поля |
|---|---|---|
| `cover` | титул: фото на весь слайд, крупный заголовок | `title`, `subtitle`, `kicker`, `image`, `plate` |
| `photo` | фото на весь слайд + текст сбоку/сверху, метки на фото | `image`, `title`, `kicker`, `text`, `overlay` (`left`/`top`/`none`), `overlay_strength`, `title_box` [x,y,w], `title_h`, `title_size`, `text_box` [x,y,w,h], `text_size`, `pins`, `plate`, `plate_xy`, `page`, `source` |
| `hook` | короткий цепляющий факт на фото | `title`, `text`, `kicker`, `image` |
| `bignum` | одна большая цифра | `number`, `unit`, `title`, `text`, `kicker`, `source`, `compare` {`a_label`,`a_value`,`b_label`,`b_value`,`note`} |
| `chart` | график из данных | `kind` (`bar`/`hbar`/`line`/`pie`), `categories`, `series` [["Название", [числа]]], `fmt` ("0", "0.0"), `highlight` [индексы], `callout`, `text`, `title`, `kicker`, `source` |
| `flow` | шаги процесса | `steps` [{`value`,`label`,`text`}], `title`, `kicker`, `source` |
| `story` | фото + рассказ + 2 факта | `image`, `title`, `text`, `facts` [{`value`,`label`}], `kicker`, `source` |
| `split` | текст слева, фото справа, 2 факта | то же, что `story` |
| `three` | три карточки с цифрами | `items` [{`value`,`label`,`text`}] ×3, `image` (фон), `title`, `kicker`, `source` |
| `timeline` | хронология | `events` [{`year`,`label`,`text`,`hot`}], `title`, `kicker`, `source` |
| `end` | финал: вывод + вопрос | `title`, `question`, `image`, `kicker` |
| `sources` | последний слайд | `texts` [источники], `images` [авторы фото и лицензии] |

У любого слайда: `notes` — текст для выступающего, `icons` — мелкие значки из `assets/`.

## Плашка на титульном

Если в brief есть `title_plate` (Выполнил(а) / Группа / Принял(а)) — `"plate": {"Выполнил": "…", "Группа": "…"}`
на `cover` или `photo`; на `photo` место задаёт `plate_xy` [x, y].

## Правила, которые проверяет движок

- Текст должен влезать: при ошибке «Текст не помещается» сократите текст или увеличьте блок и соберите заново.
- Лимит слов на слайд: `cover` 40, `hook` 45, `bignum` 70, `chart` 80, `end` 50, `photo` 90, остальные 110–120.
- Не ставьте три одинаковых макета подряд (кроме `photo`).
- После сборки посмотрите `out/preview.png` целиком: наложения, пустые места, нечитаемый текст на фото.
