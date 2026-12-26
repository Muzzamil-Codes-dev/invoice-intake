import { reasonLabel } from "../words.js";

/** The different reasons on one document. Three wrong lines are still one reason. */
const codesOf = (document) => [...new Set(document.reasons.map(({ code }) => code))];

function countDocuments(documents) {
  const counts = new Map();
  for (const code of documents.flatMap(codesOf)) counts.set(code, (counts.get(code) ?? 0) + 1);
  return counts;
}

const oldestFirst = (a, b) => new Date(a.received_at) - new Date(b.received_at) || a.id - b.id;

/**
 * Put each waiting document in one group, under the most common of its reasons.
 * The most common reason comes first, and ties go by label so the order never jumps.
 *
 * Returns `[{code, listedAbove, documents}]`. `listedAbove` is how many more have this
 * reason but are in an earlier group. Each document gains `otherReasons`, as codes.
 * `code` is null for documents with no reason left.
 */
export function groupByReason(documents) {
  const counts = countDocuments(documents);
  const ranked = [...counts.keys()].sort(
    (a, b) => counts.get(b) - counts.get(a) || reasonLabel(a).localeCompare(reasonLabel(b), "en"),
  );

  const groups = new Map([...ranked, null].map((code) => [code, []]));
  for (const document of documents.toSorted(oldestFirst)) {
    const codes = codesOf(document);
    const main = ranked.find((code) => codes.includes(code)) ?? null;
    const otherReasons = ranked.filter((code) => codes.includes(code) && code !== main);
    groups.get(main).push({ ...document, otherReasons });
  }

  return [...groups]
    .filter(([, grouped]) => grouped.length > 0)
    .map(([code, grouped]) => ({
      code,
      listedAbove: code === null ? 0 : counts.get(code) - grouped.length,
      documents: grouped,
    }));
}
