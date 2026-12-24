import { Check, ChevronRight, Copy, CreditCard, ImagePlus, Star, Zap } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";

import { ApiError } from "../lib/api";
import { useCatalog, useT } from "../lib/app";
import { money } from "../lib/i18n";
import { copyText } from "../lib/clipboard";
import { shrink } from "../lib/image";
import { alert, haptic, openInvoice, openLink } from "../lib/tg";
import type { Invoice } from "../lib/types";
import { Button, Cell, Group, Sheet } from ".";


/** Способ оплаты: крупная плитка на всю ширину. main — чёрное стекло, основной способ. */
function PayWay({
  main,
  icon,
  title,
  text,
  disabled,
  onClick,
}: {
  main?: boolean;
  icon: ReactNode;
  title: string;
  text: string;
  disabled: boolean;
  onClick: () => void;
}) {
  return (
    <button className={main ? "pay-way main" : "pay-way"} disabled={disabled} onClick={onClick}>
      <i>{icon}</i>
      <span>
        <b>{title}</b>
        <small>{text}</small>
      </span>
      <ChevronRight size={20} />
    </button>
  );
}

/**
 * Выбор способа оплаты. Звёзды — счёт Telegram, не выходя из приложения.
 * Перевод — тоже здесь: номера карт копируются касанием, скриншот оплаты уходит владельцу.
 */
export function PaySheet({
  open,
  title,
  amount,
  onClose,
  createInvoice,
  sendReceipt,
  onPaid,
  onReceipt,
  extra,
}: {
  open: boolean;
  title: string;
  amount: number;
  onClose: () => void;
  createInvoice: (provider: "stars" | "click" | "card") => Promise<Invoice>;
  sendReceipt: (image: string) => Promise<unknown>;
  onPaid: () => void;
  onReceipt: () => void;
  /** Под способами оплаты — например «Хочу сначала бесплатную титулку» */
  extra?: ReactNode;
}) {
  const t = useT();
  const catalog = useCatalog();
  const [busy, setBusy] = useState(false);
  const [card, setCard] = useState<Invoice | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [shot, setShot] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const rate = catalog.data?.prices.uzs_per_star ?? 155;
  // Как to_stars на сервере: вверх до кратного 5, минимум 5 — иначе в счёте будет другая цифра
  const stars = Math.max(5, Math.ceil(amount / (rate * 5)) * 5);
  const starsOn = catalog.data?.stars ?? true;

  function close() {
    onClose();
    // даём шторке закрыться, потом сбрасываем шаг
    setTimeout(() => {
      setCard(null);
      setShot(null);
      setCopied(null);
    }, 300);
  }

  async function pay(provider: "stars" | "click" | "card") {
    if (busy) return;
    setBusy(true);
    try {
      const invoice = await createInvoice(provider);
      if (invoice.provider !== "card" && invoice.url) {
        onClose();
        const status = await openInvoice(invoice.url);
        if (status === "paid") {
          haptic.success();
          onPaid();
        }
      } else if (invoice.url) {
        // перевод: сумма, карты и чек — на странице сайта
        onClose();
        openLink(invoice.url);
      } else {
        setCard(invoice);
      }
    } catch (e) {
      haptic.error();
      await alert(e instanceof ApiError ? e.message : t("error"));
    } finally {
      setBusy(false);
    }
  }

  async function copy(number: string) {
    const digits = number.replace(/\s/g, "");
    if (await copyText(digits)) {
      haptic.success();
      setCopied(number);
      setTimeout(() => setCopied((c) => (c === number ? null : c)), 1800);
    } else {
      haptic.error();
    }
  }

  async function pick(file: File | undefined) {
    if (!file) return;
    try {
      setShot(await shrink(file));
      haptic.tap();
    } catch {
      haptic.error();
      await alert(t("pay_shot_bad"));
    }
  }

  async function send() {
    if (!shot || busy) return;
    setBusy(true);
    try {
      await sendReceipt(shot);
      haptic.success();
      close();
      onReceipt();
    } catch (e) {
      haptic.error();
      await alert(e instanceof ApiError ? e.message : t("error"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onClose={close} title={card ? t("pay_card") : title}>
      <div className="pay-total">
        <span>{t("pay_total")}</span>
        <b className="tabular">
          {money(amount)} <small>{t("sum")}</small>
        </b>
      </div>

      {!card ? (
        <div className="pay-ways">
          {catalog.data?.click && (
            <PayWay main icon={<Zap />} title={t("pay_click")} text={t("pay_click_x")} disabled={busy} onClick={() => pay("click")} />
          )}
          {(catalog.data?.card ?? true) && (
            <PayWay
              main={!catalog.data?.click}
              icon={<CreditCard />}
              title={t("pay_card")}
              text={t(catalog.data?.pay_site ? "pay_card_site" : "pay_card_x")}
              disabled={busy}
              onClick={() => pay("card")}
            />
          )}
          {starsOn && (
            <PayWay
              icon={<Star fill="currentColor" />}
              title={t("pay_stars")}
              text={t("pay_stars_x", { stars })}
              disabled={busy}
              onClick={() => pay("stars")}
            />
          )}
        </div>
      ) : (
        <>
          <div className="footnote secondary" style={{ margin: "0 4px 6px" }}>
            {t("pay_copy_hint")}
          </div>
          <Group icons>
            {card.cards.map((c) => (
              <Cell
                key={c.number}
                icon={<CreditCard />}
                title={<span className="tabular" style={{ whiteSpace: "nowrap" }}>{c.number}</span>}
                subtitle={copied === c.number ? t("pay_copied") : c.label}
                accessory={
                  copied === c.number ? (
                    <Check size={20} className="cell-check" />
                  ) : (
                    <Copy size={18} className="secondary" style={{ flex: "0 0 auto" }} />
                  )
                }
                onClick={() => copy(c.number)}
              />
            ))}
          </Group>
          {card.name && (
            <div className="footnote secondary" style={{ margin: "6px 4px 0" }}>
              {t("pay_holder", { name: card.name })}
            </div>
          )}

          <div className="footnote secondary" style={{ margin: "18px 4px 6px" }}>
            {t("pay_shot_hint")}
          </div>
          <input
            ref={picker}
            type="file"
            accept="image/*"
            hidden
            onChange={(e) => {
              void pick(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          {shot ? (
            <button className="pay-shot" onClick={() => picker.current?.click()} aria-label={t("pay_shot_change")}>
              <img src={shot} alt="" />
              <span>{t("pay_shot_change")}</span>
            </button>
          ) : (
            <Button kind="tinted" onClick={() => picker.current?.click()}>
              <ImagePlus size={18} /> {t("pay_shot")}
            </Button>
          )}
          <div className="mt-12">
            <Button disabled={!shot || busy} onClick={send}>
              {busy ? "…" : t("pay_shot_send")}
            </Button>
          </div>
        </>
      )}
      {extra}
    </Sheet>
  );
}
