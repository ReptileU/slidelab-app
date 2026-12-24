import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, Leaf, Plus, Zap } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { api, ApiError } from "../lib/api";
import { useCatalog, useLang, useMe, useT } from "../lib/app";
import { money } from "../lib/i18n";
import {
  breakdown,
  deadlineKey,
  earliestNormal,
  estimate,
  formatDue,
  NORMAL_MIN_HOURS,
  type PriceLine,
  slidesKey,
  TIERS,
  tierOld,
  tierPrice,
  toLocalInput,
} from "../lib/order";
import { alert, confirm, haptic } from "../lib/tg";
import { unlockAudio } from "../lib/sound";
import type {
  Deadline,
  Design,
  Lang,
  OrderDraft,
  Package,
  Quote,
  SlideTier,
} from "../lib/types";
import { CouponTear } from "../ui/CouponTear";
import { DesignPicker } from "../ui/FormKit";
import { PaidOverlay } from "../ui/PaidOverlay";
import { SlidePreview } from "../ui/SlidePreview";
import { BackButton, MainButton } from "../ui/TelegramButtons";
import {
  Cell,
  CostTag,
  Group,
  PriceTag,
  Section,
  Segmented,
  Skeleton,
  TextArea,
  TextInput,
  ToggleCell,
} from "../ui";

const DRAFT_KEY = "sl_draft";
const SIGN_KEY = "sl_sign"; // имя, группа и преподаватель — чтобы во второй раз не вводить

/** Один вопрос — один экран. */
const STEPS = ["topic", "look", "size", "when", "sign", "check"] as const;
type Step = (typeof STEPS)[number];
/** Обложка уже понравилась: тема и стиль известны, спрашиваем только остальное. */
const COMPLETE_STEPS: Step[] = ["size", "when", "check"];
const AUTO_NEXT_MS = 420; // чтобы человек успел увидеть, что выбор отметился

/** Дата сдачи «через N дней» — к 18:00. */
function dueIn(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  d.setHours(18, 0, 0, 0);
  return d.toISOString();
}

function savedSign(): Partial<Draft> {
  try {
    const x = JSON.parse(localStorage.getItem(SIGN_KEY) ?? "{}") as Record<string, unknown>;
    const text = (v: unknown) => (typeof v === "string" ? v : "");
    return { title_author: text(x.author), title_group: text(x.group), title_teacher: text(x.teacher) };
  } catch {
    return {};
  }
}

type Draft = Omit<OrderDraft, "slides" | "deadline"> & {
  slides: OrderDraft["slides"] | null;
  deadline: OrderDraft["deadline"] | null;
  key: string; // ключ идемпотентности: повторная отправка не создаст второй заказ
};

function newKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto)
    return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

function emptyDraft(lang: Lang): Draft {
  return {
    topic: "",
    slides: null,
    deadline: null,
    pres_lang: lang,
    design: "ours",
    style_key: null,
    template_url: "",
    extra_text: true,
    extra_notes: false,
    need_humor: false,
    title_author: "",
    title_group: "",
    title_teacher: "",
    ...savedSign(),
    contact: "",
    comment: "",
    sources: "",
    has_source_files: false,
    key: newKey(),
  };
}

function loadDraft(lang: Lang): Draft {
  try {
    const raw = localStorage.getItem(DRAFT_KEY);
    if (raw)
{
      const { title_plate: _old, ...saved } = JSON.parse(raw) as Partial<Draft> & { title_plate?: boolean };
      return { ...emptyDraft(lang), ...saved };
    }
  } catch {
    /* повреждённый черновик — начинаем заново */
  }
  return emptyDraft(lang);
}

export function NewOrder() {
  const t = useT();
  const nav = useNavigate();
  const qc = useQueryClient();
  const { lang } = useLang();
  const [params] = useSearchParams();
  const me = useMe();
  const [testOrder, setTestOrder] = useState(false); // только для команды: бесплатно, не в статистике
  const catalog = useCatalog();
  // ?complete=<id> — обложка по короткой заявке понравилась: дооформляем ту же заявку (тема и стиль уже есть)
  const completeId = Number(params.get("complete")) || null;
  const quickOrder = useQuery({
    queryKey: ["order", completeId],
    queryFn: () => api.order(completeId!),
    enabled: completeId !== null,
  });
  const steps: readonly Step[] = completeId ? COMPLETE_STEPS : STEPS;
  const [step, setStepRaw] = useState<Step>(steps[0]!);
  const [editing, setEditing] = useState(false); // пришли поправить строку из проверки — «Готово» вернёт обратно
  const [more, setMore] = useState(false);
  const auto = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(auto.current), []);
  const setStep = (s: Step) => {
    window.clearTimeout(auto.current);
    setShowNeed(false);
    setStepRaw(s);
    window.scrollTo({ top: 0 });
  };
  const [draft, setDraft] = useState<Draft>(() => {
    const d = loadDraft(lang);
    const style = params.get("style");
    const design = params.get("design") as Design | null;
    if (style) return { ...d, design: "ours", style_key: style };
    if (design) return { ...d, design };
    return d;
  });

  // подставляем тему, язык, стиль и имя из короткой заявки — один раз, когда она загрузилась
  const [prefilled, setPrefilled] = useState(false);
  useEffect(() => {
    const o = quickOrder.data;
    if (!o || prefilled) return;
    setPrefilled(true);
    setDraft((d) => ({
      ...d,
      topic: o.topic,
      pres_lang: o.pres_lang,
      design: "ours",
      style_key: o.style_key ?? null,
      title_author: o.title_author ?? d.title_author,
    }));
  }, [quickOrder.data, prefilled]);

  useEffect(() => {
    if (completeId) return; // дооформление не трогает черновик обычной анкеты
    try {
      localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    } catch {
      /* без черновика тоже работает */
    }
  }, [draft]);

  const set = <K extends keyof Draft>(k: K, v: Draft[K]) =>
    setDraft((d) => ({ ...d, [k]: v }));
  const c = catalog.data;
  const first = me.data?.first_order_price ?? null;
  const style = c?.styles.find((s) => s.key === draft.style_key);

  // Чего не хватает на шаге — как в прежней витрине: кнопка подсказывает, поля подсвечиваются
  const dueOk =
    !!draft.due_at &&
    new Date(draft.due_at).getTime() >= earliestNormal().getTime() - 60_000;
  type Miss = "topic" | "template" | "slides" | "deadline" | "due";
  const missOn = (s: Step): Miss[] => {
    if (s === "topic") return draft.topic.trim().length < 3 ? ["topic"] : [];
    if (s === "look") return draft.design === "own" && (draft.template_url ?? "").trim().length <= 3 ? ["template"] : [];
    if (s === "size") return draft.slides ? [] : ["slides"];
    if (s === "when") return !draft.deadline ? ["deadline"] : draft.deadline === "normal" && !dueOk ? ["due"] : [];
    if (s === "check") return STEPS.filter((x) => x !== "check").flatMap(missOn);
    return [];
  };
  const missing = missOn(step);
  /** Первый экран, где чего-то не хватает. */
  const incomplete = () => STEPS.find((s) => s !== "check" && missOn(s).length > 0);
  const [showNeed, setShowNeed] = useState(false);
  const need = (k: Miss) => showNeed && missing.includes(k);
  const step2Ok = !missOn("size").length && !missOn("when").length;

  const quote = useQuery({
    queryKey: [
      "quote",
      draft.slides,
      draft.deadline,
      draft.extra_text,
      draft.extra_notes,
    ],
    queryFn: () =>
      api.quote({
        slides: draft.slides!,
        deadline: draft.deadline!,
        extra_text: draft.extra_text,
        extra_notes: draft.extra_notes,
      }),
    enabled: step2Ok,
    retry: 1,
  });
  // Цена видна сразу, даже пока сервер не ответил (или недоступен); его ответ — точнее, он в приоритете
  const notesFree = !!c?.plans.find((p) => p.code === me.data?.package?.plan)
    ?.notes_free;
  const voucher = me.data?.voucher ?? null; // оплаченная презентация от отменённого заказа
  const local: Quote | null =
    c && draft.slides
      ? estimate(
          c.prices,
          { ...draft, slides: draft.slides },
          first,
          me.data?.package ?? null,
          notesFree,
          voucher,
        )
      : null;
  const shown = (step2Ok && quote.data) || local;
  // Цена без скидки — чтобы зачеркнуть её рядом со скидочной
  const full: number | null =
    c && draft.slides
      ? estimate(
          c.prices,
          { ...draft, slides: draft.slides },
          null,
          null,
          notesFree,
        ).price
      : null;
  // Сколько именно стоит «срочно» для выбранного объёма (пока объём не выбран — для самого маленького)
  const urgentTier: SlideTier =
    draft.slides && draft.slides !== "s30" ? draft.slides : "s10";
  const urgentCalc = (deadline: Deadline) =>
    c
      ? estimate(
          c.prices,
          { ...draft, slides: urgentTier, deadline },
          first,
          me.data?.package ?? null,
          notesFree,
          voucher,
        ).price
      : 0;
  const urgentExtra = urgentCalc("urgent") - urgentCalc("normal");
  const lines: PriceLine[] | null =
    c && draft.slides
      ? breakdown(
          c.prices,
          { ...draft, slides: draft.slides },
          first,
          me.data?.package ?? null,
          notesFree,
          voucher,
        )
      : null;

  const [torn, setTorn] = useState<{ order: number; slides: SlideTier; pay: boolean } | null>(null);
  const [paid, setPaid] = useState<{
    order: number;
    cost: number;
    pkg: Package;
  } | null>(null);
  // звук «оплачено» на iOS играет только после касания — «будим» звук на первом касании формы
  useEffect(() => {
    const once = () => unlockAudio();
    window.addEventListener("pointerdown", once, { once: true });
    return () => window.removeEventListener("pointerdown", once);
  }, []);

  const submit = useMutation({
    mutationFn: (full: boolean) => {
      const { key, ...fields } = draft;
      const plate = (v?: string | null) => v?.trim() || null;
      const body: OrderDraft = {
        ...fields,
        slides: draft.slides!,
        deadline: draft.deadline!,
        due_at:
          draft.deadline === "normal" && draft.due_at
            ? new Date(draft.due_at).toISOString()
            : null,
        topic: draft.topic.trim(),
        template_url:
          draft.design === "own" ? draft.template_url?.trim() || null : null,
        style_key: draft.design === "ours" ? draft.style_key : null,
        contact: draft.contact?.trim() || null,
        comment: draft.comment?.trim() || null,
        sources: draft.sources?.trim() || null,
        title_author: plate(draft.title_author),
        title_group: plate(draft.title_group),
        title_teacher: plate(draft.title_teacher),
        skip_cover: full,
        test: testOrder && !!me.data?.is_staff,
      };
      if (completeId) return api.completeOrder(completeId, { ...body, skip_cover: false });
      return api.createOrder(body, key);
    },
    onSuccess: (order) => {
      if (!completeId) localStorage.removeItem(DRAFT_KEY);
      try {
        const { title_author: author, title_group: group, title_teacher: teacher } = draft;
        localStorage.setItem(SIGN_KEY, JSON.stringify({ author, group, teacher }));
      } catch {
        /* не запомнили — введут снова */
      }
      qc.invalidateQueries({ queryKey: ["order", order.id] });
      qc.invalidateQueries({ queryKey: ["orders"] });
      const pkg = me.data?.package;
      // Оплачено из пакета — сначала «карта и галочка», потом экран заказа
      if (order.paid_from === "package" && pkg) {
        setPaid({
          order: order.id,
          cost: order.package_cost,
          pkg: { ...pkg, left: Math.max(0, pkg.left - order.package_cost) },
        });
        return;
      }
      // Оплачено купоном (отменённым заказом) — купон рвётся, потом экран заказа
      if (order.by_voucher) {
        qc.invalidateQueries({ queryKey: ["me"] });
        setTorn({
          order: order.id,
          slides: order.slides,
          pay: (!!order.skip_cover || !!completeId) && !order.is_paid && order.price > 0,
        });
        return;
      }
      haptic.success();
      qc.invalidateQueries({ queryKey: ["me"] });
      if ((order.skip_cover || completeId) && !order.is_paid && order.price > 0) {
        nav(`/orders/${order.id}?pay=1`, { replace: true }); // «сразу всю» или дооформили обложку — к оплате
        return;
      }
      if (completeId) {
        nav(`/orders/${order.id}`, { replace: true }); // оплачено пакетом/купоном — сразу в работу
        return;
      }
      nav(`/order/done/${order.id}`, { replace: true });
    },
    onError: (e) => {
      haptic.error();
      // 422 — неполная заявка: возвращаем к шагу, где не хватает данных, а не показываем техническую ошибку
      if (e instanceof ApiError && e.status === 422) {
        setStep(incomplete() ?? "check");
        setShowNeed(true);
        void alert(t("error"));
        return;
      }
      // Лимит бесплатных обложек — предлагаем тот же заказ с оплатой сразу (ему лимит не нужен)
      if (e instanceof ApiError && e.code === "cover_limit") {
        void confirm(t("cover_limit")).then((ok) => ok && submit.mutate(true));
        return;
      }
      void alert(e instanceof ApiError ? e.message : t("error"));
    },
  });

  const idx = steps.indexOf(step);
  const back = () => {
    if (editing) {
      setEditing(false);
      setStep("check");
    } else if (idx > 0) setStep(steps[idx - 1]!);
    else nav(-1);
  };
  const forward = () => {
    if (editing) {
      setEditing(false);
      setStep("check");
    } else setStep(steps[idx + 1] ?? "check");
  };
  const next = () => {
    if (missing.length) {
      haptic.error();
      const where = step === "check" ? incomplete() : undefined;
      if (where) {
        setEditing(true);
        setStep(where);
      }
      setShowNeed(true);
      return;
    }
    if (step === "check") go(false);
    else forward();
  };
  /** Выбор одним касанием: отметили — и сами листаем дальше. */
  const choose = (patch: Partial<Draft>) => {
    haptic.select();
    setDraft((d) => ({ ...d, ...patch }));
    window.clearTimeout(auto.current);
    auto.current = window.setTimeout(forward, AUTO_NEXT_MS);
  };
  const edit = (s: Step) => {
    haptic.select();
    setEditing(true);
    setStep(s);
  };
  // full=true — «Оплатить сразу всю»; основная кнопка всегда бесплатная титулка
  const go = (full: boolean) => {
    if (submit.isPending) return;
    if (full) haptic.tap();
    submit.mutate(full);
  };
  const sign = [draft.title_author, draft.title_group, draft.title_teacher];
  const signed = sign.some((x) => x?.trim());
  const buttonText = missing.length
    ? t("left", {
        items: missing
          .map((k) => t(`miss_${k}` as Parameters<typeof t>[0]))
          .join(", "),
      })
    : step !== "check"
      ? editing
        ? t("done_edit")
        : step === "sign" && !signed
          ? t("skip")
          : t("next")
      : completeId
        ? t("complete_go") // дооформляем: обложка уже есть — дальше оплата
        : shown?.paid_from === "package"
          ? t("send") // из пакета презентация списывается сразу — «бесплатно» тут было бы неправдой
          : t("send_free_cover");

  return (
    <div className="page no-tabbar">
      {torn && (
        <CouponTear
          slides={torn.slides}
          onDone={() =>
            nav(torn.pay ? `/orders/${torn.order}?pay=1` : `/order/done/${torn.order}`, { replace: true })
          }
        />
      )}
      {paid && (
        <PaidOverlay
          pkg={paid.pkg}
          holder={me.data?.first_name || "SlideLab"}
          cost={paid.cost}
          onDone={() => {
            qc.invalidateQueries({ queryKey: ["me"] });
            nav(`/order/done/${paid.order}`, { replace: true });
          }}
          onBuy={() => {
            qc.invalidateQueries({ queryKey: ["me"] });
            nav("/packages", { replace: true });
          }}
        />
      )}
      <BackButton onClick={back} />
      <header className="fs-top">
        <div className="fs-bars" role="progressbar" aria-valuemin={1} aria-valuemax={steps.length} aria-valuenow={Math.max(1, idx + 1)}>
          {steps.map((s, i) => (
            <i key={s} className={editing || i <= idx ? "on" : ""} />
          ))}
        </div>
        <span className="footnote secondary tabular">
          {completeId ? `${t("complete_kicker")} · ` : ""}
          {!editing && idx >= 0 && t("step", { n: idx + 1, of: steps.length })}
        </span>
      </header>

      <SlidePreview
        topic={draft.topic}
        design={draft.design}
        styleKey={draft.style_key}
        slides={draft.slides}
        urgent={draft.deadline === "urgent"}
        sign={sign}
        note={step === "topic" || step === "look"}
      />

      {/* key — каждый вопрос мягко въезжает заново */}
      <div className="fs" key={step}>
        <h1 className="fs-q">{t(`q_${step}`)}</h1>
        <p className="fs-h">{t(`q_${step}_h`)}</p>

        {step === "topic" && (
          <>
            <div className={need("topic") ? "fs-need" : ""}>
              <Group>
                <TextArea value={draft.topic} onChange={(v) => set("topic", v)} placeholder={t("f_topic_ph")} maxLength={300} rows={2} />
              </Group>
            </div>
            {!draft.topic.trim() && (
              <div className="fs-ideas">
                <span>{t("q_ideas")}</span>
                {(["idea1", "idea2", "idea3"] as const).map((k) => (
                  <button key={k} type="button" className="chip" onClick={() => { haptic.select(); set("topic", t(k)); }}>
                    {t(k)}
                  </button>
                ))}
              </div>
            )}
            <div className="fs-lang">
              <span>{t("fb_lang_t")}</span>
              <Segmented
                value={draft.pres_lang}
                onChange={(v) => set("pres_lang", v)}
                options={[
                  { value: "ru", label: "Русский" },
                  { value: "uz", label: "O‘zbek" },
                  { value: "en", label: "English" },
                ]}
              />
            </div>
          </>
        )}

        {step === "look" && (
          <DesignPicker
            value={{ design: draft.design, style_key: draft.style_key ?? null, template_url: draft.template_url ?? null }}
            onChange={(v) => setDraft((d) => ({ ...d, design: v.design, style_key: v.style_key, template_url: v.template_url }))}
            need={need("template")}
          />
        )}

        {step === "size" && (
          <div className={`tiles${need("slides") ? " fs-need" : ""}`} role="radiogroup">
            {c ? (
              TIERS.map((tier, i) => (
                <Tile
                  key={tier}
                  on={draft.slides === tier}
                  icon={<SheetsIcon n={i + 1} />}
                  title={t(slidesKey(tier))}
                  text={t(`sz_${tier}`)}
                  side={
                    <PriceTag
                      now={money(tierPrice(c.prices, tier, first))}
                      old={tierOld(c.prices, tier, first) ? money(tierOld(c.prices, tier, first)!) : null}
                      sum={t("sum")}
                    />
                  }
                  onClick={() =>
                    choose({
                      slides: tier,
                      ...(tier === "s30" && draft.deadline === "urgent" ? { deadline: null } : {}), // 21–30 слайдов срочно не делаем
                    })
                  }
                />
              ))
            ) : (
              <Skeleton height={240} />
            )}
          </div>
        )}

        {step === "when" && (
          <div className={`tiles${need("deadline") ? " fs-need" : ""}`} role="radiogroup">
            <Tile
              on={draft.deadline === "normal"}
              icon={<CalendarDays size={22} />}
              title={t("dl_normal")}
              text={draft.deadline === "normal" && dueOk ? formatDue(draft.due_at!, lang) : t("wn_normal")}
              onClick={() => {
                haptic.select();
                window.clearTimeout(auto.current);
                set("deadline", "normal");
              }}
            />
            {draft.deadline === "normal" && (
              <div className={`due-pick${need("due") ? " fs-need" : ""}`}>
                <div className="due-chips">
                  {([3, 7, 14] as const).map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={`chip${draft.due_at === dueIn(n) ? " on" : ""}`}
                      onClick={() => choose({ due_at: dueIn(n) })}
                    >
                      {t(`due_${n}`)}
                    </button>
                  ))}
                </div>
                <label className="field-cell due-cell">
                  <span className="field-label">{t("due_other")}</span>
                  <input
                    className="field"
                    type="datetime-local"
                    min={toLocalInput(earliestNormal())}
                    step={1800}
                    value={draft.due_at ? toLocalInput(new Date(draft.due_at)) : ""}
                    onChange={(e) => set("due_at", e.target.value ? new Date(e.target.value).toISOString() : null)}
                  />
                </label>
                {draft.due_at && !dueOk && <p className="due-warn">{t("due_too_soon", { h: NORMAL_MIN_HOURS })}</p>}
              </div>
            )}
            <Tile
              on={draft.deadline === "relaxed"}
              icon={<Leaf size={22} />}
              title={t("dl_relaxed")}
              text={t("wn_relaxed")}
              onClick={() => choose({ deadline: "relaxed" })}
            />
            <Tile
              on={draft.deadline === "urgent"}
              disabled={draft.slides === "s30"}
              icon={<Zap size={22} />}
              title={t("dl_urgent")}
              text={draft.slides === "s30" ? t("dl_urgent_x") : t("wn_urgent")}
              side={
                c && (
                  <CostTag on={draft.deadline === "urgent"}>
                    +{money(urgentExtra)} {t("sum")}
                  </CostTag>
                )
              }
              onClick={() => choose({ deadline: "urgent" })}
            />
          </div>
        )}

        {step === "sign" && (
          <Group>
            <TextInput value={draft.title_author ?? ""} onChange={(v) => set("title_author", v)} label={t("f_author")} placeholder={t("f_author_ph")} maxLength={120} />
            <TextInput value={draft.title_group ?? ""} onChange={(v) => set("title_group", v)} label={t("f_group")} placeholder={t("f_group_ph")} maxLength={60} />
            <TextInput value={draft.title_teacher ?? ""} onChange={(v) => set("title_teacher", v)} label={t("f_teacher")} placeholder={t("f_teacher_ph")} maxLength={120} />
          </Group>
        )}
      </div>

      {step === "check" && (
        <>
          <Section>
            <Group>
              <Cell title={draft.topic} onClick={() => edit("topic")} chevron />
              <Cell
                title={t("d_design")}
                value={draft.design === "own" ? t("ds_own") : (style?.name ?? t("ds_ours"))}
                onClick={() => edit("look")}
                chevron
              />
              <Cell title={t("d_slides")} value={draft.slides && t(slidesKey(draft.slides))} onClick={() => edit("size")} chevron />
              <Cell
                title={t("d_deadline")}
                value={
                  draft.deadline === "normal" && draft.due_at
                    ? formatDue(draft.due_at, lang)
                    : draft.deadline && t(deadlineKey(draft.deadline))
                }
                onClick={() => edit("when")}
                chevron
              />
              <Cell title={t("d_lang")} value={{ ru: "Русский", uz: "O‘zbek", en: "English" }[draft.pres_lang]} onClick={() => edit("topic")} chevron />
              <Cell
                title={t("x_plate")}
                subtitle={signed ? sign.filter((x) => x?.trim()).join(" · ") : t("optional")}
                onClick={() => edit("sign")}
                chevron
              />
            </Group>
          </Section>

          {/* платное — с суммой на виду */}
          {c && (
            <Section>
              <Group>
                <ToggleCell
                  title={t("x_notes")}
                  subtitle={t("x_notes_x")}
                  tag={
                    notesFree && me.data?.package ? (
                      <CostTag free>{t("in_price")}</CostTag>
                    ) : (
                      <CostTag on={draft.extra_notes}>
                        +{money(c.prices.extra_notes)} {t("sum")}
                      </CostTag>
                    )
                  }
                  on={draft.extra_notes}
                  onChange={(v) => set("extra_notes", v)}
                />
              </Group>
            </Section>
          )}

          {!more && !draft.comment && !draft.sources && !draft.contact && !draft.has_source_files ? (
            <button type="button" className="fs-more" onClick={() => { haptic.tap(); setMore(true); }}>
              <Plus size={18} /> {t("more_open")}
            </button>
          ) : (
            <Section title={`${t("more_t")} · ${t("optional")}`}>
              <Group>
                <TextArea value={draft.comment ?? ""} onChange={(v) => set("comment", v)} label={t("f_comment")} placeholder={t("f_comment_ph")} maxLength={400} rows={2} />
                <TextArea value={draft.sources ?? ""} onChange={(v) => set("sources", v)} label={t("f_sources")} placeholder={t("f_sources_ph")} maxLength={1500} rows={2} />
                <TextInput value={draft.contact ?? ""} onChange={(v) => set("contact", v)} label={t("f_contact")} placeholder={t("f_contact_ph")} maxLength={60} inputMode="tel" />
                <ToggleCell title={t("f_files")} on={draft.has_source_files} onChange={(v) => set("has_source_files", v)} />
              </Group>
            </Section>
          )}

          {me.data?.is_staff && !completeId && (
            <div className="mt-8">
              <Group>
                <ToggleCell title={t("f_test")} subtitle={t("f_test_s")} on={testOrder} onChange={setTestOrder} />
              </Group>
            </div>
          )}

          {shown ? (
            <PriceCard
              q={shown}
              old={full}
              lines={lines}
              slides={draft.slides}
            />
          ) : (
            <Skeleton height={28} width={140} />
          )}

          {/* Вторая кнопка: не ждать титулку, а оплатить и получить всю презентацию */}
          {!completeId && shown && shown.paid_from !== "package" && shown.price > 0 && !missing.length && (
            <div className="full-now">
              <button className="full-now-btn" disabled={submit.isPending} onClick={() => go(true)}>
                <Zap size={18} />
                <span>{t("send_pay_now", { price: `${money(shown.price)} ${t("sum")}` })}</span>
              </button>
              <p className="footnote secondary">{t("full_now_x")}</p>
            </div>
          )}
        </>
      )}

      {!paid && !torn && (
        <MainButton
          text={buttonText}
          muted={missing.length > 0}
          loading={submit.isPending}
          onClick={next}
        />
      )}
    </div>
  );
}

/** Крупная карточка-ответ: значок, название, пояснение, справа — цена. */
function Tile({
  on,
  icon,
  title,
  text,
  side,
  disabled,
  onClick,
}: {
  on: boolean;
  icon: ReactNode;
  title: string;
  text: string;
  side?: ReactNode;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button type="button" role="radio" aria-checked={on} className={`tile${on ? " on" : ""}`} disabled={disabled} onClick={onClick}>
      <span className="tile-ic">{on ? <Check size={22} strokeWidth={3} /> : icon}</span>
      <span className="tile-t">
        <b>{title}</b>
        <span>{text}</span>
      </span>
      {side && <span className="tile-s">{side}</span>}
    </button>
  );
}

/** Стопка слайдов: 1, 2 или 3 листа — объём виден без чтения. */
function SheetsIcon({ n }: { n: number }) {
  return (
    <span className="sheets" aria-hidden>
      {Array.from({ length: n }, (_, i) => (
        <i key={i} style={{ transform: `translate(${(i - (n - 1) / 2) * 4}px, ${(i - (n - 1) / 2) * -4}px)` }} />
      ))}
    </span>
  );
}

function PriceCard({
  payNow = false,
  q,
  old,
  lines,
  slides,
}: {
  payNow?: boolean;
  q: Quote;
  old?: number | null;
  lines: PriceLine[] | null;
  slides: SlideTier | null;
}) {
  const t = useT();
  const label = (l: PriceLine) =>
    l.key === "base"
      ? slides
        ? t(slidesKey(slides))
        : t("price_base")
      : l.key === "voucher"
        ? t(l.amount ? "price_voucher_more" : "price_voucher")
      : l.key === "package"
        ? t("price_package", {
            cost: q.package_cost,
            left: q.package_left_after ?? 0,
          })
        : l.key === "urgent"
          ? t("dl_urgent")
          : t("x_notes");
  // строки показываем, только если они сходятся с итогом сервера — иначе одна сумма
  const sum = lines?.reduce((a, l) => a + l.amount, 0);
  const showLines = !!lines && sum === q.price && (lines.length > 1 || (lines[0]?.key === "voucher" && lines[0].amount > 0));
  return (
    <Section title={t("price_t")} footer={payNow ? t("price_pay_now") : t("price_free_now")}>
      <div className="card price-card">
        {showLines &&
          lines!.map((l) => (
            <div
              key={l.key}
              className={`price-line${l.key === "urgent" || l.key === "notes" ? " extra" : ""}`}
            >
              <span>{label(l)}</span>
              <span className="tabular">
                {l.key === "voucher" && !l.amount ? (
                  <span className="secondary">{t("price_voucher_paid")}</span>
                ) : (
                  <>
                    {l.key === "base" || l.key === "package" || l.key === "voucher" ? "" : "+"}
                    {money(l.amount)} {t("sum")}
                  </>
                )}
              </span>
            </div>
          ))}
        {!showLines && q.voucher && (
          <div className="price-line">
            <span>{t("price_voucher")}</span>
          </div>
        )}
        {!showLines && q.paid_from === "package" && (
          <div className="price-line">
            <span>
              {t("price_package", {
                cost: q.package_cost,
                left: q.package_left_after ?? 0,
              })}
            </span>
          </div>
        )}
        <div
          className={`row spread price-total${showLines ? " sep" : ""}`}
          style={{ flexWrap: "wrap", gap: 8 }}
        >
          <span className="subhead secondary">
            {t(q.paid_from === "package" || q.voucher ? "price_extra" : "price_total")}
          </span>
          <span className="title2 tabular">
            <PriceTag
              now={money(q.price)}
              old={
                (q.first_order_discount || q.voucher || q.discount_pct) && old && old > q.price
                  ? money(old)
                  : null
              }
              sum={t("sum")}
            />
          </span>
        </div>
        {q.first_order_discount && (
          <span className="badge gold mt-8">{t("price_first")}</span>
        )}
        {!!q.discount_pct && (
          <span className="disc-badge mt-8">
            <b>−{q.discount_pct}%</b> {t("disc_applied")}
          </span>
        )}
      </div>
    </Section>
  );
}
