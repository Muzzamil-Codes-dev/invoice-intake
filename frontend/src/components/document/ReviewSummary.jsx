import { SUMMARY_ID } from "../../lib/documentReview.js";
import Notice from "../Notice.jsx";
import Problem from "./Problem.jsx";

/** The top of the page: problems of the whole document, and how many are under the fields. */
export default function ReviewSummary({ checked, hasCorrections, wholeDocument, ticks, onTick }) {
  const { duplicate, reasons } = checked;
  if (duplicate) {
    return (
      <Notice title="We already have this one">
        {hasCorrections
          ? "With your changes it is the same as an invoice that is already loaded."
          : "The same invoice was loaded from another file since this one came in."}{" "}
        File it as a duplicate, and nothing is added or paid twice.
      </Notice>
    );
  }
  if (!reasons.length) {
    return (
      <Notice tone="good" title="Nothing stops this one now">
        Everything checks out, so you can load it.
      </Notice>
    );
  }
  const underFields = reasons.length - wholeDocument.length;
  return (
    <section className="card doc-summary" aria-labelledby={SUMMARY_ID}>
      <h2 id={SUMMARY_ID} tabIndex={-1}>
        What to look at
      </h2>
      {wholeDocument.length > 0 && (
        <ul className="reasons">
          {wholeDocument.map((reason, index) => (
            <Problem key={index} reason={reason} ticks={ticks} onTick={onTick} />
          ))}
        </ul>
      )}
      {underFields > 0 && (
        <p>
          {underFields === 1
            ? "One value below needs you. Its problem is written under it."
            : `${underFields} problems below need you. Each is written under its value.`}
        </p>
      )}
    </section>
  );
}
