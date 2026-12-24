"""Ответы API. Тексты каталога отдаются уже на языке клиента."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from slidelab.core.enums import (
    BoxPrize,
    Deadline,
    Design,
    GiftKind,
    Lang,
    OrderStatus,
    PaidFrom,
    PlanCode,
    SlideTier,
)
from slidelab.core.models.order import REVISION_MAX


class PackageOut(BaseModel):
    plan: PlanCode
    left: int
    total: int
    expires_at: datetime


class MeOut(BaseModel):
    id: int
    first_name: str
    username: str | None
    photo_url: str | None
    lang: Lang | None
    first_order_price: int | None  # есть только у нового клиента
    package: PackageOut | None
    active_orders: int
    # Оплаченные презентации от отменённых заказов: объём первой (её возьмут в зачёт) и сколько всего
    voucher: SlideTier | None = None
    vouchers: int = 0
    voucher_list: list[SlideTier] = Field(default_factory=list)  # объём каждого купона — для кошелька
    coupons: list["CouponOut"] = Field(default_factory=list)
    wallet_cover: str | None = None  # версия обложки кошелька (меняется при замене фото)
    points: int = 0  # баллы за покупки
    points_expire_at: datetime | None = None
    discount_pct: int | None = None  # скидка на следующий заказ из пакета за баллы
    is_staff: bool = False  # админ или менеджер: в анкете есть «Тестовый заказ»


class LangIn(BaseModel):
    lang: Lang


class PricesOut(BaseModel):
    s10: int
    s20: int
    s30: int
    urgent_pct: int
    extra_text: int
    extra_notes: int
    first_order_s10: int
    uzs_per_star: int


class PlanOut(BaseModel):
    code: PlanCode
    count: int
    price: int
    days: int
    notes_free: bool
    priority: bool
    max_parallel: int | None


class StyleOut(BaseModel):
    key: str
    name: str
    hint: str
    tags: list[str]
    images: list[str]
    is_real_work: bool


class WorkOut(BaseModel):
    image: str
    title: str
    style: str


class FaqOut(BaseModel):
    q: str
    a: str


class CatalogOut(BaseModel):
    prices: PricesOut
    plans: list[PlanOut]
    styles: list[StyleOut]
    works: list[WorkOut]
    faq: list[FaqOut]
    bot_username: str
    channel_username: str
    stars: bool  # STARS=0 — оплата звёздами выключена
    card: bool = True  # карты PAY_* заданы — можно платить переводом
    pay_site: bool = False  # перевод — на странице сайта, а не в приложении
    click: bool = False  # задан CLICK_PROVIDER_TOKEN — можно платить через Click


class QuoteIn(BaseModel):
    slides: SlideTier
    deadline: Deadline
    extra_text: bool = False
    extra_notes: bool = False


class QuoteOut(BaseModel):
    price: int
    paid_from: PaidFrom
    package_cost: int
    package_left_after: int | None
    first_order_discount: bool
    voucher: bool = False
    discount_pct: int = 0  # скидка из пакета за баллы, уже учтена в price


class EventOut(BaseModel):
    status: OrderStatus
    at: datetime


class OrderOut(BaseModel):
    id: int
    topic: str
    slides: SlideTier
    deadline: Deadline
    due_at: datetime | None = None
    skip_cover: bool = False
    quick: bool = False  # короткая заявка на бесплатную обложку — объём и срок ещё не выбраны
    title_author: str | None = None  # для дооформления: имя на титульном слайде уже есть
    pres_lang: Lang
    design: Design
    style_key: str | None
    status: OrderStatus
    price: int
    is_paid: bool = False
    voucher_open: bool = False  # отменён, оплата ждёт следующего заказа
    cancel_refund: bool = True  # если отменить сейчас — оплата вернётся (после начала работы — не всегда)
    by_voucher: bool = False  # оплачен отменённым заказом
    paid_from: PaidFrom
    package_cost: int
    revisions_left: int
    has_cover: bool
    has_result: bool
    has_deck: bool = False  # готовый PDF — можно листать слайды в приложении
    created_at: datetime
    events: list[EventOut] = Field(default_factory=list)


class InvoiceIn(BaseModel):
    provider: Literal["stars", "click", "card"]
    # Перевод прямо в приложении: реквизиты вернутся в ответе, а не придут в чат
    app: bool = False
    gift: bool = False  # пакет покупают в подарок другу


class PayCardOut(BaseModel):
    label: str
    number: str


class CouponOut(BaseModel):
    id: int
    slides: SlideTier
    gift: bool = False  # подарен кем-то


class GiftIn(BaseModel):
    kind: GiftKind
    coupon_id: int | None = None  # купон; пакет дарится только целиком


class GiftOut(BaseModel):
    id: int
    kind: GiftKind
    count: int
    slides: SlideTier | None = None
    plan: PlanCode | None = None
    link: str
    created_at: datetime


class GiftShareOut(BaseModel):
    prepared_id: str | None = None  # для WebApp.shareMessage; None — открытка только в чате с ботом


class WalletCoverIn(BaseModel):
    """Фото для обложки кошелька — data:image/...;base64,..."""

    image: str = Field(max_length=6_000_000)


class ReceiptIn(BaseModel):
    """Скриншот оплаты из приложения — data:image/...;base64,..."""

    image: str = Field(max_length=4_000_000)
    gift: bool = False  # чек за пакет в подарок


class InvoiceOut(BaseModel):
    provider: Literal["stars", "click", "card"]
    url: str | None = None  # ссылка для Telegram.WebApp.openInvoice; у перевода — страница оплаты
    amount: int
    currency: str
    # Для перевода: реквизиты отправлены в чат, чек клиент пришлёт туда же —
    # или (app=True) реквизиты здесь, а чек приложение пришлёт на /receipt
    cards: list[PayCardOut] = []
    name: str = ""


class SlideMark(BaseModel):
    """Правка на конкретном слайде: где (доли ширины/высоты слайда) и что поменять."""

    slide: Annotated[int, Field(ge=1, le=300)]
    x: Annotated[float, Field(ge=0, le=1)]
    y: Annotated[float, Field(ge=0, le=1)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class RevisionIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=REVISION_MAX)] = ""
    marks: Annotated[list[SlideMark], Field(max_length=30)] = Field(default_factory=list)
    # Снимки слайдов с отметками (JPEG/PNG в base64) — для Claude в папку edits/
    shots: Annotated[list[Annotated[str, StringConstraints(max_length=2_000_000)]], Field(max_length=12)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def not_empty(self) -> "RevisionIn":
        if not self.text and not self.marks:
            raise ValueError("Опишите, что поменять")
        return self

    def full_text(self) -> str:
        """Текст правок для менеджера и Claude: общий комментарий + по слайдам."""
        lines = [self.text] if self.text else []
        for i, m in enumerate(sorted(self.marks, key=lambda m: m.slide), 1):
            where = f"{'слева' if m.x < 0.34 else 'справа' if m.x > 0.66 else 'по центру'}" + (
                f", {'вверху' if m.y < 0.34 else 'внизу' if m.y > 0.66 else 'посередине'}"
            )
            lines.append(f"Слайд {m.slide} (метка {i}, {where}): {m.text}")
        return "\n".join(lines)


class DownloadOut(BaseModel):
    name: str
    url: str


class SupportIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ReviewIn(BaseModel):
    order_id: int | None = None
    stars: int = Field(ge=1, le=5)
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class OkOut(BaseModel):
    ok: bool = True


class LuckyOddsOut(BaseModel):
    prize: BoxPrize
    count: int
    percent: float


class PointsPrizeOut(BaseModel):
    prize: BoxPrize
    value: int
    percent: float


class PointsBoxOut(BaseModel):
    key: str
    price: int
    prizes: list[PointsPrizeOut]


class PointsOut(BaseModel):
    points: int
    expire_at: datetime | None
    per_presentation: int
    expire_days: int
    discount_pct: int | None
    boxes: list[PointsBoxOut]


class PointsResultOut(BaseModel):
    prize: BoxPrize
    value: int
    points: int  # баланс после покупки


class LuckyPrizeOut(BaseModel):
    prize: BoxPrize
    count: int


class LuckyOut(BaseModel):
    price: int
    odds: list[LuckyOddsOut]
    limit: int
    window_days: int
    can_buy: bool
    pending: LuckyPrizeOut | None


class ReviewOut(BaseModel):
    id: int
    order_id: int | None
    stars: int
    text: str | None
    created_at: datetime


MeOut.model_rebuild()


class FriendOut(BaseModel):
    name: str
    joined_at: datetime
    paid_at: datetime | None
    points: int
    cover_at: datetime | None = None  # получил бесплатную обложку


class MilestoneOut(BaseModel):
    friends: int
    prize: str  # "coupon" — бесплатная презентация, "points" — баллы
    points: int  # для "coupon" — сколько купонов
    reached: bool


class ReferralsOut(BaseModel):
    """Пригласить друга: ссылка, кто пришёл, что начислено и что ещё впереди."""

    link: str
    inviter_points: int  # пригласившему за друга, который заплатил
    cover_points: int = 0  # обоим, когда друг получил бесплатную обложку
    friend_points: int  # другу за первую покупку (вместо обычных 50)
    paid: int
    earned: int
    milestones: list[MilestoneOut]
    friends: list[FriendOut]
    invited: bool  # сам пришёл по ссылке и ещё не платил — показываем «×2 баллов за первую покупку»
    welcome: PointsBoxOut | None = None  # приветственный кейс — пока не открыт
