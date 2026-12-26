import { useState } from "react";

import { Link } from "../router.jsx";
import { OUTCOMES, OUTCOME_ORDER, plural } from "../words.js";
import Icon from "./Icon.jsx";
import ReasonList from "./ReasonList.jsx";
import Spinner from "./Spinner.jsx";

const SHOWN_AT_FIRST = 5;

/** What became of the files sent since the page was opened, in one tray for each outcome. */
export default function OutcomeTrays({ uploads }) {
  const documents = uploads.flatMap((entry) =>
    entry.documents.map((document) => ({ ...document, fileName: entry.name, carrier: entry.carrier })),
  );
  const sending = uploads.find((entry) => entry.status === "sending");
  const waiting = uploads.filter((entry) => entry.status === "waiting").length;

  return (
    <section className="results" aria-labelledby="results-title">
      <div className="results-heading">
        <h2 id="results-title">Where they went</h2>
        <p className="quiet">
          {documents.length
            ? `${plural(documents.length, "invoice")} since you opened this page`
            : "Every invoice ends up in one of these four"}
        </p>
      </div>
      {sending && (
        <p className="reading">
          <Spinner />
          <span>
            Reading <span className="file-name">{sending.name}</span>
            {waiting > 0 && `, ${waiting} more to go`}
          </span>
        </p>
      )}
      <div className="trays">
        {OUTCOME_ORDER.map((outcome) => (
          <OutcomeTray
            key={outcome}
            outcome={outcome}
            documents={documents.filter((document) => document.outcome === outcome)}
          />
        ))}
      </div>
    </section>
  );
}

function OutcomeTray({ outcome, documents }) {
  const [showsAll, setShowsAll] = useState(false);
  const { label, meaning } = OUTCOMES[outcome];
  // The newest is on top, like paper in a tray.
  const newestFirst = documents.toReversed();
  const shown = showsAll ? newestFirst : newestFirst.slice(0, SHOWN_AT_FIRST);

  return (
    <section className="outcome-tray" data-outcome={outcome} aria-labelledby={`tray-${outcome}`}>
      <h3 id={`tray-${outcome}`}>
        <Icon name={outcome} size={20} />
        {label}
        <span className="tray-count">{documents.length}</span>
      </h3>
      <p className="quiet">{meaning}</p>
      {shown.length > 0 && (
        <ul className="slips">
          {shown.map((document) => (
            <Slip key={document.id} document={document} />
          ))}
        </ul>
      )}
      {documents.length > shown.length && (
        <button type="button" className="text-button" onClick={() => setShowsAll(true)}>
          Show all {documents.length}
        </button>
      )}
    </section>
  );
}

function Slip({ document }) {
  const { id, number, outcome, reasons, fileName, carrier, isHandled } = document;
  return (
    <li className="slip">
      <strong>{number ?? "No invoice number"}</strong>
      <p className="quiet">
        {carrier.name}, <span className="file-name">{fileName}</span>
      </p>
      <ReasonList reasons={reasons} />
      {outcome === "needs_person" && isHandled && <p className="quiet">Read again since, so nothing is left to do.</p>}
      {outcome === "needs_person" && !isHandled && (
        <Link to={`/documents/${id}`} className="slip-link">
          {number ? `Look at ${number}` : `Look at ${fileName}`}
          <Icon name="arrow" />
        </Link>
      )}
    </li>
  );
}
