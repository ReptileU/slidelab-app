"""Сценарии, общие для бота, API и фоновых задач: что сказать клиенту и команде и что записать для Claude."""

import html
import logging
from dataclasses import dataclass
from pathlib import Path

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import FSInputFile, InlineKeyboardMarkup, InlineQueryResultCachedPhoto
from sqlalchemy import select

from slidelab.core import repositories as repo
from slidelab.core.enums import GiftKind, Lang, PaidFrom, PaymentProvider, PlanCode, SlideTier
from slidelab.core.i18n import money, t
from slidelab.core.models import Coupon, Gift, Order, PackagePlan, ShowcaseStyle, User
from slidelab.core.services.gifts import gift_card_path, link
from slidelab.core.services.payments import PaidResult, PaymentService
from slidelab.core.services.pipeline import Pipeline, fmt_of, formats_of
from slidelab.core.services.points import PER_PRESENTATION
from slidelab.core.services.referrals import COVER_POINTS, FRIEND_BONUS, INVITER_POINTS, ReferralReward, ReferralService
from slidelab.core.services.referrals import PREFIX as REF_PREFIX
from slidelab.core.services.referrals import code_for as ref_code
from slidelab.telegram import keyboards as kb
from slidelab.telegram import views
from slidelab.telegram.notifier import Notifier, lang_of
from slidelab.telegram.widgets import service as widgets

log = logging.getLogger(__name__)

INVITE_ASSETS = Path(__file__).resolve().parent.parent / "assets" / "invite"
HOWTO_ASSETS = Path(__file__).resolve().parent.parent / "assets" / "howto"


def howto_image(key: str, lang: Lang | None) -> Path | None:
    """Картинка-инструкция «как открыть» (tools/make_howto.py) на языке клиента, если есть."""
    code = lang.value if lang else "ru"
    path = HOWTO_ASSETS / f"{key}_{code}.png"
    if not path.is_file():
        path = HOWTO_ASSETS / f"{key}_ru.png"
    return path if path.is_file() else None


_INVITE_FILE_IDS: dict[Lang, str] = {}  # file_id карточки-приглашения по языку — загружаем один раз


def invite_card_path(lang: Lang) -> Path:
    path = INVITE_ASSETS / f"invite_{lang.value}.jpg"
    return path if path.is_file() else INVITE_ASSETS / "invite_ru.jpg"


PHOTO_MAX = 9_000_000


@dataclass(frozen=True, slots=True)
class Material:
    """Материал клиента: файл (по file_id) или текст."""

    name: str
    file_id: str | None = None
    text: str | None = None


class Flows:
    def __init__(self, notifier: Notifier) -> None:
        self.n = notifier
        self.bot = notifier.bot
        self.session = notifier.session
        self.settings = notifier.settings
        self.pipeline = Pipeline(notifier.settings.work_dir)

    # --- заказ создан -----------------------------------------------------------

    async def write_brief(self, order: Order, user: User) -> None:
        style = await self.session.get(ShowcaseStyle, order.style_id) if order.style_id else None
        style_name = (style.texts.get("ru") or {}).get("name") if style else None
        self.pipeline.write_brief(order, views.client_name(user), style_name, style.key if style else None)

    async def order_created(self, order: Order, user: User, materials: list[Material] | None = None) -> None:
        await self.write_brief(order, user)
        if materials:
            await self.save_materials(order.id, materials)

        await self.n.post_card(order, user)
        if materials:
            await self.materials_to_staff(order, user, materials)

        lang = user.lang
        package = ""
        if order.paid_from is PaidFrom.PACKAGE:
            balance = await PaymentService(self.session).packages.balance(user.id)
            package = t(lang, "package_used", cost=order.package_cost, left=balance.left if balance else 0)
            if order.price:
                package += t(lang, "package_extra", price=money(order.price))
        if order.quick:
            text = t(lang, "order_created_quick", id=order.id)
        elif order.skip_cover:
            key = "order_created_full_paid" if order.is_paid else "order_created_full"
            text = t(lang, key, id=order.id, package=package)
        else:
            text = t(lang, "order_created", id=order.id, package=package)
        if order.design.value == "own" and not order.template_url:
            text += t(lang, "order_created_tpl")
        elif order.has_source_files:
            text += t(lang, "order_created_files")
        await self.n.client_text(user, text, await self.n.menu(user))
        # Живая карточка статуса: сама обновляется по мере работы над заказом
        await widgets.send_status_card(self.bot, order, user, widgets.store_for(self.settings.data_dir))

        if not order.is_paid and order.price > 0 and not order.quick:  # короткой заявке счёт не нужен
            await self.n.send_pay(user, amount=order.price, order=order, early=True)

    async def save_materials(self, order_id: int, materials: list[Material], sub: str = "files") -> None:
        """Материалы клиента — в папку заказа, чтобы Claude их видел."""
        for m in materials:
            try:
                if m.file_id:
                    await self.bot.download(m.file_id, destination=self.pipeline.material_path(order_id, m.name, sub))
                elif m.text:
                    self.pipeline.add_note(order_id, "Клиент (материал текстом)", m.text)
            except (TelegramAPIError, OSError) as e:
                log.warning("Материал к заказу #%s не скачался (%s) — он есть в чате", order_id, e)

    async def materials_to_staff(self, order: Order, user: User, materials: list[Material]) -> None:
        """Как в прежнем боте: материалы клиента — владельцу сразу под карточкой заказа."""
        chat_id = self.settings.staff_chat_id
        if chat_id is None:
            return
        await self.n.staff(
            f"📎 <b>Материалы к #{order.id}</b> · {len(materials)}\n"
            f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code>",
            user=user,
        )
        thread = await self.n.topic_of(user)
        for m in materials:
            try:
                if m.file_id:
                    try:
                        await self.bot.send_document(chat_id, m.file_id, message_thread_id=thread)
                    except TelegramBadRequest:  # file_id фотографии документом не отправить
                        await self.bot.send_photo(chat_id, m.file_id, message_thread_id=thread)
                elif m.text:
                    await self.bot.send_message(chat_id, html.escape(m.text)[:4000], message_thread_id=thread)
            except TelegramAPIError as e:
                log.warning("Материал к заказу #%s не переслан владельцу: %s", order.id, e)

    # --- оплата -----------------------------------------------------------------

    async def announce_paid(self, result: PaidResult, user: User) -> None:
        if result.already_paid:
            return
        p = result.payment
        amount = f"{p.amount} ⭐" if p.currency == "XTR" else f"{money(p.amount)} сум"
        if result.attention:
            await self.n.staff(
                f"⚠️ {html.escape(result.attention)}\nПлатёж {p.id} · {amount}\n"
                f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code>",
                user=user,
            )
        if result.gift is not None:
            # Пакет куплен в подарок: открытка с кнопкой «Забрать подарок» — её пересылают другу
            g = result.gift
            plan_name = t(user.lang, "plan_" + (g.plan_code.value if g.plan_code else "month"))
            await self.n.client(user, "gift_bought", plan=plan_name)
            await self.gift_card(g, user)
            await self.n.staff(
                f"🎁 Пакет «{t(None, 'plan_' + (g.plan_code.value if g.plan_code else 'month'))}» "
                f"куплен в подарок · {amount}\n"
                f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code>",
                user=user,
            )
        if result.prize is not None and result.package is None:
            # Бонус-пакет: выпал купон на одну презентацию (без срока)
            settings = self.settings
            markup = None if settings.legacy_webapp else kb.open_lucky(user.lang or Lang.RU, settings.webapp_url)
            await self.n.client(user, "lucky_paid_coupon", markup)
            await self.n.staff(
                f"🎁 Бонус-пакет оплачен · {amount} · выпал купон на 1 презентацию\n"
                f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code>",
                user=user,
            )
        if result.package is not None and result.prize is not None:
            # Бонус-пакет: что выпало, клиент смотрит в приложении — там «коробка» открывается красиво
            pkg = result.package
            settings = self.settings
            markup = None if settings.legacy_webapp else kb.open_lucky(user.lang or Lang.RU, settings.webapp_url)
            await self.n.client(user, "lucky_paid", markup, left=pkg.left, date=views.date_short(pkg.expires_at))
            await self.n.staff(
                f"🎁 Бонус-пакет оплачен · {amount} · выпало презентаций: {result.prize.count}\n"
                f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code> · осталось {pkg.left}",
                user=user,
            )
        elif result.package is not None:
            pkg = result.package
            name = t(user.lang, "plan_" + pkg.plan_code.value)
            await self.n.client(
                user, "pkg_on", await self.n.menu(user), plan=name, left=pkg.left, date=views.date_short(pkg.expires_at)
            )
            credit = f" · засчитан #{result.credit.order_id}" if result.credit else ""
            await self.n.staff(
                f"📦 Пакет «{t(None, 'plan_' + pkg.plan_code.value)}» оплачен{credit} · {amount}\n"
                f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code> · осталось {pkg.left}",
                user=user,
            )
            if p.plan_code is not None:
                await self.n.send_gift(user, p.plan_code)
        if result.points:
            await self.points_earned(user, result.points)
        if result.referral is not None:
            await self.referral_paid(result.referral)
        if result.order is not None and not (result.attention and not result.started):
            order = result.order
            self.pipeline.sync_status(order)
            self.pipeline.add_note(order.id, "Оплата", amount)
            if result.started:
                await self.n.client(user, "paid_go", id=order.id)
                await self.n.refresh_card(order, f"💰 оплачено {amount} — Claude делает презентацию")
            else:
                await self.n.client(user, "paid_early", id=order.id)
                await self.n.refresh_card(order, f"💰 оплачено {amount} — начнём после одобрения обложки")

    async def referral_joined(self, friend: User, code: str) -> None:
        """Друг открыл бота по ссылке: ему — что он получит, пригласившему — что ждать."""
        service = ReferralService(self.n.session)
        ref = await service.attach(friend, code)
        if ref is None:
            return
        inviter = await service.inviter_of(friend)
        if inviter is None:
            return
        markup = (
            None
            if self.settings.legacy_webapp or not self.settings.webapp_url
            else kb.open_welcome(friend.lang or Lang.RU, self.settings.webapp_url)
        )
        await self.n.client(
            friend,
            "ref_welcome",
            markup,
            name=html.escape(views.client_name(inviter)),
            n=PER_PRESENTATION + FRIEND_BONUS,
            c=COVER_POINTS,
        )
        await self.n.client(
            inviter, "ref_joined", None, name=html.escape(views.client_name(friend)), n=INVITER_POINTS, c=COVER_POINTS
        )

    async def referral_cover(self, friend: User, order_id: int) -> None:
        """Другу ушла первая обложка: баллы ему и пригласившему, обоим — сообщение."""
        reward = await ReferralService(self.n.session).on_cover(friend, order_id)
        if reward is None:
            return
        await self.n.session.commit()
        await self.points_earned(friend, reward.friend_points)
        if reward.inviter_points:
            await self.n.client(
                reward.inviter,
                "ref_cover",
                None,
                name=html.escape(views.client_name(friend)),
                n=reward.inviter_points,
                total=reward.inviter.points or 0,
                more=INVITER_POINTS,
            )

    async def referral_paid(self, reward: ReferralReward) -> None:
        """Приглашённый впервые заплатил: пригласившему баллы (и бонус за 3 / 10 друзей)."""
        inviter = reward.inviter
        name = html.escape(views.client_name(reward.friend))
        key = "ref_paid_coupon" if reward.coupon else "ref_paid_milestone" if reward.milestone else "ref_paid"
        await self.n.client(
            inviter, key, None, name=name, n=reward.points, friends=reward.paid_friends, total=inviter.points or 0
        )

    async def points_earned(self, user: User, n: int) -> None:
        """«+50 баллов» после оплаты деньгами — и сколько осталось до пакета за баллы."""
        from slidelab.core.services import points as pts

        total = user.points or 0
        cheapest = min(b.price for b in pts.BOXES.values())
        lang = user.lang
        nxt = t(lang, "points_ready") if total >= cheapest else t(lang, "points_next", left=cheapest - total)
        settings = self.settings
        # кнопка всегда: человек видит, куда «улетели» баллы, и сколько не хватает до кейса
        markup = None if settings.legacy_webapp else kb.open_cases(user.lang or Lang.RU, settings.webapp_url)
        await self.n.client(user, "points_earned", markup, n=n, total=total, next=nxt)

    # --- подарок: открытка ----------------------------------------------------------

    def gift_caption(self, gift: Gift, giver: User, coupon_slides: SlideTier | None = None) -> str:
        """Текст открытки — для друга, который, может быть, ещё ни разу не открывал бота."""
        lang = giver.lang or Lang.RU
        name = html.escape(views.client_name(giver))
        if gift.kind is GiftKind.COUPON:
            slides = t(lang, f"slides_{(coupon_slides or SlideTier.S20).value}")
            return t(lang, "gift_card_coupon", name=name, slides=slides)
        return t(lang, "gift_card_pack", name=name, count=gift.count)

    async def gift_card(self, gift: Gift, giver: User) -> str | None:
        """Открытка в чат дарителя: картинка, текст и кнопка «Забрать подарок» — переслать другу.

        Пересланное сообщение сохраняет кнопку, так что работает в любом Telegram. Возвращает file_id фото.
        """
        lang = giver.lang or Lang.RU
        coupon = await self.session.get(Coupon, gift.coupon_id) if gift.coupon_id else None
        caption = self.gift_caption(gift, giver, coupon.slides if coupon else None)
        markup = kb.claim_gift(lang, link(self.settings.bot_username, gift))
        photo: str | FSInputFile = gift.card_file_id or FSInputFile(gift_card_path(gift, lang))
        try:
            msg = await self.bot.send_photo(giver.tg_id, photo, caption=caption, reply_markup=markup)
        except TelegramAPIError as e:
            log.warning("Открытка подарка %s не отправлена: %s", gift.id, e)
            return None
        await self.bot.send_message(giver.tg_id, t(lang, "gift_card_forward"))
        if msg.photo:
            gift.card_file_id = msg.photo[-1].file_id
        return gift.card_file_id

    async def prepare_gift_share(self, gift: Gift, giver: User) -> str | None:
        """Готовое сообщение для «Поделиться» в Mini App (Telegram 8.0+): друг увидит открытку с кнопкой."""
        file_id = gift.card_file_id or await self.gift_card(gift, giver)
        if not file_id:
            return None
        coupon = await self.session.get(Coupon, gift.coupon_id) if gift.coupon_id else None
        try:
            prepared = await self.bot.save_prepared_inline_message(
                user_id=giver.tg_id,
                result=InlineQueryResultCachedPhoto(
                    id=gift.code,
                    photo_file_id=file_id,
                    caption=self.gift_caption(gift, giver, coupon.slides if coupon else None),
                    parse_mode="HTML",
                    reply_markup=kb.claim_gift(giver.lang or Lang.RU, link(self.settings.bot_username, gift)),
                ),
                allow_user_chats=True,
                allow_group_chats=True,
            )
        except TelegramAPIError as e:
            log.warning("Подарок %s: не получилось подготовить сообщение для пересылки: %s", gift.id, e)
            return None
        return prepared.id

    # --- приглашение друга: рекламная карточка ---------------------------------

    def invite_link(self, user: User) -> str:
        return f"https://t.me/{self.settings.bot_username}?start={REF_PREFIX}{ref_code(user.id)}"

    async def invite_caption(self, user: User) -> str:
        """Текст для того, кто ещё не знает SlideLab: что это, почему не страшно попробовать, что за подарок."""
        rules = await repo.get_price_rules(self.session)
        return t(
            user.lang,
            "invite_card",
            name=html.escape(views.client_name(user)),
            price=money(rules.first_order_s10),
            n=PER_PRESENTATION + FRIEND_BONUS,
        )

    async def send_invite_card(self, user: User) -> str | None:
        """Карточка с нашими работами и кнопкой «Забрать подарок» — в чат пригласившему, чтобы переслать.

        Возвращает file_id фото (Telegram хранит его — второй раз не загружаем)."""
        lang = user.lang or Lang.RU
        photo: str | FSInputFile = _INVITE_FILE_IDS.get(lang) or FSInputFile(invite_card_path(lang))
        try:
            msg = await self.bot.send_photo(
                user.tg_id,
                photo,
                caption=await self.invite_caption(user),
                reply_markup=kb.claim_invite(lang, self.invite_link(user)),
            )
        except TelegramAPIError as e:
            log.warning("Приглашение для %s не отправлено: %s", user.id, e)
            return None
        await self.bot.send_message(user.tg_id, t(lang, "invite_forward"))
        if msg.photo:
            _INVITE_FILE_IDS[lang] = msg.photo[-1].file_id
        return _INVITE_FILE_IDS.get(lang)

    async def prepare_invite_share(self, user: User) -> str | None:
        """Готовое сообщение для «Поделиться» в Mini App: друг получит карточку с работами и кнопкой."""
        lang = user.lang or Lang.RU
        file_id = _INVITE_FILE_IDS.get(lang) or await self.send_invite_card(user)
        if not file_id:
            return None
        try:
            prepared = await self.bot.save_prepared_inline_message(
                user_id=user.tg_id,
                result=InlineQueryResultCachedPhoto(
                    id=f"invite{user.id}",
                    photo_file_id=file_id,
                    caption=await self.invite_caption(user),
                    parse_mode="HTML",
                    reply_markup=kb.claim_invite(lang, self.invite_link(user)),
                ),
                allow_user_chats=True,
                allow_group_chats=True,
            )
        except TelegramAPIError as e:
            log.warning("Приглашение %s: не получилось подготовить сообщение: %s", user.id, e)
            return None
        return prepared.id

    # --- обложка ----------------------------------------------------------------

    def cover_message(self, order: Order, user: User) -> tuple[str, InlineKeyboardMarkup]:
        """Короткая заявка — «понравилась? оформите всю», обычный заказ — «нравится? → оплата»."""
        s = self.settings
        if order.quick and not s.legacy_webapp and s.webapp_url.startswith("https://"):
            return t(user.lang, "cover_ready_quick", id=order.id), kb.cover_quick(lang_of(user), order.id, s.webapp_url)
        return t(user.lang, "cover_ready", id=order.id), kb.cover(lang_of(user), order.id)

    async def send_cover(self, order: Order, user: User, files: list[Path]) -> None:
        caption, markup = self.cover_message(order, user)
        await self.send_files(user.tg_id, files, caption, markup)

    async def send_cover_file(self, order: Order, user: User, file_id: str, *, photo: bool) -> None:
        """Обложка, которую менеджер прислал вручную (без конвейера)."""
        caption, markup = self.cover_message(order, user)
        if photo:
            await self.bot.send_photo(user.tg_id, file_id, caption=caption, reply_markup=markup)
        else:
            await self.bot.send_document(user.tg_id, file_id, caption=caption, reply_markup=markup)

    # --- выдача готового --------------------------------------------------------

    def available_formats(self, order: Order) -> list[str]:
        files = self.pipeline.delivered_files(order)
        fmts = formats_of(files)
        links = order.deliver_links or {}
        # Google Slides — всегда, если есть PPTX (ссылка или инструкция). Canva — только когда есть готовая
        # ссылка-копия (владелец ответил ею на файлы): без ссылки кнопка лишь заставляет клиента импортировать сам
        if "gslides" in links or "pptx" in fmts:
            fmts.append("gslides")
        if "canva" in links:
            fmts.append("canva")
        return fmts

    def view_url(self, order: Order) -> str | None:
        """Ссылка «Посмотреть»: приложение сразу открывает слайды заказа (нужен готовый PDF)."""
        s = self.settings
        if s.legacy_webapp or not s.webapp_url.startswith("https://"):
            return None
        if not any(p.suffix.lower() == ".pdf" for p in self.pipeline.delivered_files(order)):
            return None
        return f"{s.webapp_url.split('#')[0].split('?')[0].rstrip('/')}/?view={order.id}"

    async def offer_formats(self, order: Order, user: User) -> None:
        fmts = self.available_formats(order)
        view = self.view_url(order)
        if len([f for f in fmts if f != "docx"]) > 1 or view:
            markup = kb.formats(lang_of(user), order.id, fmts, view_url=view)
            await self.n.client(user, "formats_ask" if view is None else "formats_ask_view", markup, id=order.id)
        else:
            await self.deliver(order, user, "all")

    async def deliver(self, order: Order, user: User, choice: str) -> bool:
        """Прислать готовую презентацию в выбранном формате. Первая выдача — с подсказкой про правки."""
        files = self.pipeline.delivered_files(order)
        links = {k: v for k, v in (order.deliver_links or {}).items() if k != "view"}
        first = not order.delivered
        howto: list[str] = []
        if choice == "gslides" and "gslides" not in links:
            url = await self.make_gslides(order, files)
            if url:
                links = {"gslides": url}
                files = [f for f in files if first and fmt_of(f) == "docx"]
                choice = "gslides_link"
        if choice in ("gslides", "canva") and choice not in links:
            # ссылки нет — PPTX и короткая инструкция, как открыть его в своём аккаунте
            files = [f for f in files if fmt_of(f) == "pptx" or (first and fmt_of(f) == "docx")]
            howto, links = [choice], {}
        elif choice not in ("all", "gslides_link"):
            files = [f for f in files if fmt_of(f) == choice or (first and fmt_of(f) == "docx")]
            links = {k: v for k, v in links.items() if k == choice}
        if not files and not links:
            return False

        lang = user.lang
        caption = t(lang, "deck_ready", id=order.id) if first and not links else None
        if files:
            await self.send_files(user.tg_id, files, caption)
        for key, url in links.items():
            await self.n.client(user, "link_" + key, url=html.escape(url))
        for key in howto:
            image = howto_image(key, user.lang)
            if image is not None:  # картинка с шагами понятнее текста, особенно с телефона
                try:
                    await self.bot.send_photo(user.tg_id, FSInputFile(image), caption=t(lang, "how_" + key))
                    continue
                except TelegramAPIError:
                    log.warning("Инструкция-картинка %s не отправилась клиенту %s", image.name, user.tg_id)
            await self.n.client(user, "how_" + key)
        if first:
            order.delivered = True
            await self.n.client(user, "after_delivery", kb.after_delivery(lang_of(user), order.id))
            await self.offer_credit(order, user)
        return True

    async def make_gslides(self, order: Order, files: list[Path]) -> str | None:
        """Своя копия в Google Slides: один раз на заказ, ссылка запоминается в deliver_links."""
        from slidelab.core.services import gslides

        pptx = next((f for f in files if fmt_of(f) == "pptx"), None)
        if pptx is None or not gslides.enabled(self.settings):
            return None
        try:
            url = await gslides.GoogleSlides(self.settings).copy_link(pptx, f"{order.topic} — SlideLab #{order.id}")
        except Exception:
            log.exception("Google Slides для заказа #%s не получились — отдаём PPTX с инструкцией", order.id)
            return None
        order.deliver_links = {**(order.deliver_links or {}), "gslides": url}
        await self.session.flush()
        return url

    async def send_files(
        self, chat_id: int, files: list[Path], caption: str | None = None, markup: InlineKeyboardMarkup | None = None
    ) -> None:
        """Картинки — фото, остальное — документами. Подпись и кнопки — у последнего файла."""
        for i, f in enumerate(files):
            last = i == len(files) - 1
            cap, mk = (caption, markup) if last else (None, None)
            if f.suffix.lower() in (".png", ".jpg", ".jpeg") and f.stat().st_size < PHOTO_MAX:
                await self.bot.send_photo(chat_id, FSInputFile(f), caption=cap, reply_markup=mk)
            else:
                await self.bot.send_document(chat_id, FSInputFile(f), caption=cap, reply_markup=mk)

    # --- зачёт в пакет -----------------------------------------------------------

    async def offer_credit(self, order: Order, user: User) -> None:
        """После сдачи оплаченного заказа — предложить пакет с зачётом этого заказа."""
        payments = PaymentService(self.session)
        if not payments.packages.offer_credit(order, self.settings.credit_days):
            return
        plans = (
            await self.session.scalars(
                select(PackagePlan)
                .where(
                    PackagePlan.is_active, PackagePlan.code != PlanCode.LUCKY
                )  # бонус-пакет — только в приложении, где видны шансы
                .order_by(PackagePlan.sort)
            )
        ).all()
        lang = user.lang
        lines, items = [], []
        for plan in plans:
            credit = await payments.packages.credit_for(order.id, plan.code)
            if credit is None:
                continue
            pay = plan.price - credit.amount
            lines.append(
                t(
                    lang,
                    "credit_line",
                    plan=t(lang, "plan_" + plan.code.value),
                    full=money(plan.price),
                    pay=money(pay),
                    more=plan.count - credit.units,
                )
            )
            items.append((plan.code, pay))
        if not items:
            return
        assert order.credit_until is not None
        await self.n.client(
            user,
            "credit_offer",
            kb.credit_offer(lang_of(user), order.id, items),
            date=views.date_short(order.credit_until),
            amount=money(order.price),
            lines="\n".join(lines),
        )

    async def plan_payment(
        self, user: User, code: PlanCode, credit_order_id: int = 0, *, as_gift: bool = False
    ) -> bool:
        """Показать оплату пакета (с зачётом заказа, если он ещё действует; подарок — без зачёта)."""
        payments = PaymentService(self.session)
        if as_gift:
            credit_order_id = 0
        q = await payments.plan_quote(code, credit_order_id or None, user.id)
        if credit_order_id and q.credit is None:
            return False
        await self.n.client(user, "pkg_requested", plan=t(user.lang, "plan_" + code.value))
        await self.n.send_pay(user, amount=q.amount, plan=code, credit=q.credit)
        # Счёт на перевод заводим сразу: как в прежнем боте, владелец может включить пакет одной кнопкой,
        # не дожидаясь чека (тот же счёт подхватит и чек клиента)
        payment = await payments.for_plan(
            user.id, code, PaymentProvider.MANUAL_CARD, q.credit.order_id if q.credit else None, as_gift=as_gift
        )
        await self.n.staff(
            ("🎁 В подарок · " if as_gift else "")
            + f"📦 Заявка на пакет «{t(None, 'plan_' + code.value)}» — {money(q.amount)} сум"
            + (f" (засчитан #{q.credit.order_id})" if q.credit else "")
            + f"\n{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code>\n"
            "<i>Реквизиты клиенту отправлены. Звёзды подтвердятся сами. Перевод пришёл — включите пакет:</i>",
            kb.staff_receipt(payment.id),
            user=user,
        )
        return True

    async def notify_status(self, order: Order, user: User) -> None:
        await self.n.client(
            user,
            "status_changed",
            await self.n.menu(user),
            id=order.id,
            status=t(user.lang, "st_" + order.status.value),
            topic=html.escape(order.topic[:60]),
        )

    async def sync(self, order: Order) -> None:
        self.pipeline.sync_status(order)
        await self.session.flush()
