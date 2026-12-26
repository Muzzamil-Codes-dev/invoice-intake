import { plural, reasonHelp, reasonLabel } from "../../words.js";
import WaitingRow from "./WaitingRow.jsx";

/** One reason, what to do about it, and the invoices it stopped. */
export default function WaitingGroup({ group }) {
  const { code, listedAbove, documents } = group;
  const titleId = `reason-${code ?? "none"}`;

  return (
    <section className="card waiting-group" aria-labelledby={titleId}>
      <div className="waiting-heading">
        <h2 id={titleId}>{reasonLabel(code)}</h2>
        <span className="waiting-count">{plural(documents.length, "invoice")}</span>
      </div>
      <p>{reasonHelp(code) || "Open it to see what is left to decide."}</p>
      {listedAbove > 0 && (
        <p className="quiet">
          {plural(listedAbove, "more invoice")} with this {listedAbove === 1 ? "is" : "are"} listed above.
        </p>
      )}
      <ul className="waiting-list">
        {documents.map((document) => (
          <WaitingRow key={document.id} document={document} />
        ))}
      </ul>
    </section>
  );
}
