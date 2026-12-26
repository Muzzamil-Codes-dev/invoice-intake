import { compareInvoices } from "../../lib/documentReview.js";
import { fieldLabel, plural } from "../../words.js";

/** How this invoice differs from the loaded one with the same number. */
export default function EarlierInvoice({ earlier, values }) {
  const differences = compareInvoices(earlier.values, values);
  return (
    <section className="card doc-earlier" aria-labelledby="earlier-title">
      <h2 id="earlier-title">How it differs from the first one</h2>
      <p>If you load this one, it replaces the first. The first is kept and marked as replaced.</p>
      {differences.length === 0 && <p className="quiet">Every value here reads the same in both.</p>}
      {differences.length > 0 && <p>{plural(differences.length, "value is", "values are")} different.</p>}
      {differences.length > 0 && (
        <div className="doc-differences" role="region" aria-label="Differences" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th scope="col">Field</th>
                <th scope="col">First one</th>
                <th scope="col">This one</th>
              </tr>
            </thead>
            <tbody>
              {differences.map(({ field, first, second }) => (
                <tr key={field}>
                  <th scope="row">{fieldLabel(field)}</th>
                  <td>{first}</td>
                  <td>{second}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
