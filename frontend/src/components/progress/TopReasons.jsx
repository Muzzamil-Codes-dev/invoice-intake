import { Link } from "../../router.jsx";
import { plural, reasonLabel } from "../../words.js";

const SHOWN = 5;

/** The most common reasons and who to call about each. The server sorts them. */
export default function TopReasons({ reasons }) {
  return (
    <section aria-labelledby="reasons-title">
      <h2 id="reasons-title">What stops them most</h2>
      {reasons.length === 0 ? (
        <p>Nothing is waiting for a person right now.</p>
      ) : (
        <>
          <p className="quiet">
            This counts only what is waiting now, not what was already decided. Under each reason is the carrier it
            comes from most, so you know who to call.
            {reasons.length > SHOWN && ` These are the ${SHOWN} most common of ${reasons.length}.`}
          </p>
          <ol className="card progress-reasons">
            {reasons.slice(0, SHOWN).map(({ code, count, carrier, carrier_count: carrierCount }) => (
              <li key={code}>
                <strong>{reasonLabel(code)}</strong>
                <span className="progress-reason-count">{plural(count, "invoice")}</span>
                <span className="quiet">
                  {carrier.name ?? carrier.id}, {carrierCount} of {count}
                </span>
              </li>
            ))}
          </ol>
          <Link to="/person" className="button">
            See everything that waits
          </Link>
        </>
      )}
    </section>
  );
}
