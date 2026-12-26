import { documentCount, shareInWords } from "../../lib/progress.js";
import { OUTCOMES, OUTCOME_ORDER } from "../../words.js";

/**
 * The four counts for each carrier. On a phone the CSS puts the name on a line of its
 * own. Some browsers forget it is a table when `display` changes, so the roles are spelled out.
 */
export default function CarrierTable({ carriers }) {
  return (
    <section aria-labelledby="carriers-title">
      <h2 id="carriers-title">By carrier</h2>
      <table className="card progress-table" role="table" aria-labelledby="carriers-title">
        <thead role="rowgroup">
          <tr role="row">
            <th scope="col" role="columnheader">
              Carrier
            </th>
            {OUTCOME_ORDER.map((outcome) => (
              <th key={outcome} scope="col" role="columnheader">
                {OUTCOMES[outcome].label}
              </th>
            ))}
            <th scope="col" role="columnheader">
              All
            </th>
          </tr>
        </thead>
        <tbody role="rowgroup">
          {carriers.map((carrier) => (
            <CarrierRow key={carrier.id} carrier={carrier} />
          ))}
        </tbody>
      </table>
    </section>
  );
}

function CarrierRow({ carrier }) {
  const all = documentCount(carrier);
  return (
    <tr role="row">
      <th scope="row" role="rowheader">
        {carrier.name ?? carrier.id}{" "}
        <span className="quiet">
          {all === 0 ? "Nothing yet" : `${shareInWords(carrier.needs_person, all)} waiting now`}
        </span>
      </th>
      {OUTCOME_ORDER.map((outcome) => (
        <td key={outcome} role="cell">
          {carrier[outcome]}
        </td>
      ))}
      <td role="cell">{all}</td>
    </tr>
  );
}
