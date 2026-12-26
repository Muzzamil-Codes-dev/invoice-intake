import { getCarriers } from "../../api.js";
import { allFields, showValue, wasReadAgain } from "../../lib/documentReview.js";
import { useLoad } from "../../lib/useLoad.js";
import { DECISIONS, OUTCOMES, fieldLabel, timeAgo } from "../../words.js";
import Notice from "../Notice.jsx";
import OutcomeBadge from "../OutcomeBadge.jsx";
import ReasonList from "../ReasonList.jsx";
import NextWaiting from "./NextWaiting.jsx";
import OriginalTable from "./OriginalTable.jsx";

const JUST_DECIDED = {
  loaded: "It is in the invoice records.",
  duplicate: "We already had this one, so nothing was added.",
  rejected: "Nothing was added to the invoice records.",
};

/** A document nobody has to decide any more. Read only. */
export default function DecidedDocument({ document, isNew }) {
  const { outcome, decisions, reasons, values, line_count: lineCount } = document;
  const isReadAgain = wasReadAgain(document);
  const isUnexplained = outcome === "rejected" && reasons.length > 0;

  return (
    <>
      <div className="doc-outcome">
        {isReadAgain ? (
          <Notice title="This file was read again">What we found in it then has taken the place of this page.</Notice>
        ) : (
          <Notice tone={isNew && outcome === "loaded" ? "good" : "info"}>
            <OutcomeBadge outcome={outcome} />
            <p>{isNew ? JUST_DECIDED[outcome] : OUTCOMES[outcome].meaning}</p>
          </Notice>
        )}
        <NextWaiting id={document.id} />
      </div>
      <div className="doc-desk">
        <OriginalTable
          file={document.file}
          header={document.header}
          rows={document.rows}
          caption="Rows of this invoice as they are in the file"
        />
        <div className="doc-work">
          {decisions.length > 0 && (
            <section className="card doc-decisions" aria-labelledby="decisions-title">
              <h2 id="decisions-title">What was decided</h2>
              {decisions.map((decision, index) => (
                <Decision key={index} decision={decision} />
              ))}
            </section>
          )}
          {isUnexplained && (
            <section className="card doc-decisions" aria-labelledby="stopped-title">
              <h2 id="stopped-title">What stopped it</h2>
              <ReasonList reasons={reasons} />
            </section>
          )}
          {lineCount > 0 && (
            <section className="card doc-decisions" aria-labelledby="values-title">
              <h2 id="values-title">Its values</h2>
              <dl className="doc-pairs">
                {allFields(lineCount).map((field) => (
                  <div key={field}>
                    <dt>{fieldLabel(field)}</dt>
                    <dd>{showValue(field, values[field])}</dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
        </div>
      </div>
    </>
  );
}

const fullTime = (moment) => new Date(moment).toLocaleString("en-GB", { dateStyle: "long", timeStyle: "short" });

function Decision({ decision }) {
  const { action, changes, accepted, note, decided_at: decidedAt } = decision;
  return (
    <article className="doc-decision">
      <h3>{DECISIONS[action]}</h3>
      <p className="quiet">
        <time dateTime={decidedAt}>{fullTime(decidedAt)}</time>, {timeAgo(decidedAt)}
      </p>
      {changes.length > 0 && (
        <>
          <h4>Changed</h4>
          <ul className="doc-changes">
            {changes.map(({ field, from, to }) => (
              <li key={field}>
                <strong>{fieldLabel(field)}</strong> from <ChangedValue field={field} value={from} /> to{" "}
                <ChangedValue field={field} value={to} />
              </li>
            ))}
          </ul>
        </>
      )}
      {accepted.length > 0 && (
        <>
          <h4>Accepted</h4>
          <ReasonList reasons={accepted} />
        </>
      )}
      {note && (
        <>
          <h4>Note</h4>
          <p className="doc-note">{note}</p>
        </>
      )}
    </article>
  );
}

function ChangedValue({ field, value }) {
  if (field === "carrier") return <CarrierName id={value} />;
  return <span>{showValue(field, value)}</span>;
}

/** A decision only holds the carrier's id, which is not a name people use. */
function CarrierName({ id }) {
  const { data } = useLoad(getCarriers);
  return <span>{data?.carriers.find((carrier) => carrier.id === id)?.name ?? id}</span>;
}
