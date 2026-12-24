import { Zap } from "lucide-react";

import { useCatalog, useT } from "../lib/app";
import type { Design, SlideTier } from "../lib/types";

/** Палитра наброска по словам темы (ru/uz/en). Не нашли — спокойный графит. */
const MOODS: [string, RegExp][] = [
  ["sea", /мор[еяс]|океан|вод[аыео]|эколог|климат|природ|dengiz|orol|suv|ekolog|iqlim|tabiat|\bsea\b|ocean|water|climate|ecolog|nature/i],
  ["neon", /игр|гта|gta|кибер|нейро|робот|искусственн|програм|\bии\b|o[‘'’]yin|kiber|neyro|robot|sun[‘'’]iy|dastur|game|cyber|\bai\b|artificial|software|digital/i],
  ["gold", /эконом|банк|финанс|бизнес|рынок|рынк|инвест|маркетинг|iqtisod|moliya|biznes|bozor|invest|market|econom|financ|business/i],
  ["leaf", /медиц|биолог|здоров|врач|хими|сельск|tibbiyot|biolog|sog[‘'’]liq|kimyo|qishloq|medic|health|chemi|agricult/i],
  ["sand", /истор|войн|древн|культур|литерат|искусств[оа]\b|архитект|tarix|urush|qadim|madaniyat|adabiyot|san[’'‘]at|me[’'‘]mor|histor|\bwar\b|ancient|cultur|literat|architect/i],
];

function mood(topic: string): string {
  return MOODS.find(([, re]) => re.test(topic))?.[0] ?? "graphite";
}

const SHEETS: Record<SlideTier, number> = { s10: 1, s20: 2, s30: 3 };

/**
 * Живая обложка над анкетой: собирается на глазах, пока человек отвечает.
 * Это набросок (так и подписан) — настоящую обложку делает дизайнер.
 */
export function SlidePreview({
  topic,
  design,
  styleKey,
  slides = null,
  urgent = false,
  sign = [],
  note = true,
}: {
  topic: string;
  design: Design;
  styleKey?: string | null;
  slides?: SlideTier | null;
  urgent?: boolean;
  /** строки подписи: имя, группа, преподаватель */
  sign?: (string | null | undefined)[];
  note?: boolean;
}) {
  const t = useT();
  const catalog = useCatalog();
  const style = design === "ours" ? catalog.data?.styles.find((s) => s.key === styleKey) : undefined;
  const title = topic.trim();
  const look = design === "own" ? "own" : style ? "photo" : mood(title);
  const lines = sign.map((x) => x?.trim()).filter(Boolean);
  const size = title.length > 90 ? "s" : title.length > 40 ? "m" : "l";
  return (
    <figure className="sprev" aria-hidden>
      <div className="sprev-stack" data-sheets={slides ? SHEETS[slides] : 0}>
        <i />
        <i />
        <i />
        <div className={`sprev-slide ${look}`}>
          {style?.images[0] && <img key={style.key} src={style.images[0]} alt="" />}
          <b className={`sprev-title ${size}${title ? "" : " blank"}`}>{title || t("pv_empty")}</b>
          {lines.length > 0 && (
            <span className="sprev-sign">
              {lines.map((l) => (
                <span key={l}>{l}</span>
              ))}
            </span>
          )}
          {urgent && (
            <span className="sprev-zap">
              <Zap size={12} fill="currentColor" />
            </span>
          )}
        </div>
      </div>
      {note && <figcaption>{style ? style.name : design === "own" ? t("dp_own_t") : t("pv_note")}</figcaption>}
    </figure>
  );
}
