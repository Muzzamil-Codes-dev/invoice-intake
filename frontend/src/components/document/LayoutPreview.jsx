import { lineFields, showValue } from "../../lib/documentReview.js";
import { INVOICE_FIELDS, fieldLabel, plural } from "../../words.js";
import ReasonList from "../ReasonList.jsx";

const LINES_SHOWN = 3;

/** The first invoices as the chosen layout reads them. Nothing is saved yet. */
export default function LayoutPreview({ preview }) {
  const { count, documents } = preview;
  return (
    <div className="doc-preview">
      <h3>{`We found ${plural(count, "invoice")} in this file`}</h3>
      <p className="quiet">
        {count > documents.length ? `These are the first ${documents.length}. ` : ""}
        Compare them with the original before you save.
      </p>
      <ol>
        {documents.map((document, index) => (
          <li key={index} className="doc-previewed">
            <ReasonList reasons={document.problems} />
            <Values document={document} />
          </li>
        ))}
      </ol>
    </div>
  );
}

function Values({ document: { values, line_count: lineCount } }) {
  const shown = Math.min(lineCount, LINES_SHOWN);
  const lines = Array.from({ length: shown }, (_, index) => lineFields(index + 1)).flat();
  return (
    <>
      <dl className="doc-pairs">
        {[...INVOICE_FIELDS, ...lines].map((field) => (
          <div key={field}>
            <dt>{fieldLabel(field)}</dt>
            <dd>{showValue(field, values[field])}</dd>
          </div>
        ))}
      </dl>
      {lineCount > shown && <p className="quiet">and {plural(lineCount - shown, "more line")}</p>}
    </>
  );
}
