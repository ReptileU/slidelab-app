import type { Lang } from "../types";

import * as form from "./form";
import * as order from "./order";
import * as rewards from "./rewards";
import * as wallet from "./wallet";
import * as builder from "./builder";
import * as common from "./common";

// Тексты разложены по разделам приложения (form, order, rewards, wallet, common) — правка одного раздела не трогает остальные.
const ru = {
  ...form.ru,
  ...order.ru,
  ...rewards.ru,
  ...wallet.ru,
  ...builder.ru,
  ...common.ru,
} as const;

export type Key = keyof typeof ru;
type Dict = Record<Key, string>;

const uz: Dict = {
  ...form.uz,
  ...order.uz,
  ...rewards.uz,
  ...wallet.uz,
  ...builder.uz,
  ...common.uz,
};
const en: Dict = {
  ...form.en,
  ...order.en,
  ...rewards.en,
  ...wallet.en,
  ...builder.en,
  ...common.en,
};

export const DICTS: Record<Lang, Dict> = { ru, uz, en };

export function translate(
  lang: Lang,
  key: Key,
  vars?: Record<string, string | number>,
): string {
  let text = DICTS[lang][key] ?? ru[key];
  if (vars)
    for (const [k, v] of Object.entries(vars))
      text = text.replace(`{${k}}`, String(v));
  return text;
}

export function guessLang(code?: string): Lang {
  if (code === "uz") return "uz";
  if (code && !["ru", "uk", "be", "kk"].some((p) => code.startsWith(p)))
    return "en";
  return "ru";
}

/** 29000 → «29 000» */
export function money(n: number): string {
  return n.toLocaleString("ru-RU").replace(/\s/g, " ");
}

// Во многих телефонах нет узбекских названий месяцев — вместо «22-dekabr» они показывают «M12 22»
const UZ_MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"];

export function formatDate(iso: string, lang: Lang): string {
  const date = new Date(iso);
  if (lang === "uz") return `${date.getDate()}-${UZ_MONTHS[date.getMonth()]}`;
  return date.toLocaleDateString(lang === "en" ? "en-GB" : "ru-RU", {
    day: "numeric",
    month: "long",
  });
}
