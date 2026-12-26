import { OUTCOME_ORDER } from "../words.js";

/** How many documents a carrier has sent, whatever became of them. */
export const documentCount = (carrier) =>
  OUTCOME_ORDER.reduce((sum, outcome) => sum + carrier[outcome], 0);

/** `percent(1, 4)` is 25. A share of nothing is 0. */
export const percent = (part, whole) => (whole === 0 ? 0 : (part / whole) * 100);

/** A share to read, such as "38%". A few never round to none, nor nearly all to all. */
export function shareInWords(part, whole) {
  const share = percent(part, whole);
  if (share > 0 && share < 1) return "under 1%";
  if (share > 99 && share < 100) return "over 99%";
  return `${Math.round(share)}%`;
}
