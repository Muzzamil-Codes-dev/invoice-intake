import { percent, shareInWords } from "../../lib/progress.js";
import { OUTCOMES, OUTCOME_ORDER } from "../../words.js";
import Icon from "../Icon.jsx";

/** How many invoices ended up in each of the four places. The bar only repeats the numbers. */
export default function OutcomeCounts({ outcomes, documents }) {
  return (
    <section aria-labelledby="outcomes-title">
      <h2 id="outcomes-title">Where they ended up</h2>
      <ul className="progress-outcomes">
        {OUTCOME_ORDER.map((outcome) => (
          <li key={outcome} className="card" data-outcome={outcome}>
            <span className="progress-label">
              <Icon name={outcome} />
              {OUTCOMES[outcome].label}
            </span>
            <p className="progress-count">
              <strong>{outcomes[outcome]}</strong> <span>{shareInWords(outcomes[outcome], documents)}</span>
            </p>
            <div className="progress-bar" aria-hidden="true">
              <div style={{ width: `${percent(outcomes[outcome], documents)}%` }} />
            </div>
          </li>
        ))}
      </ul>
      <p className="quiet">Loaded includes the ones a person helped with.</p>
    </section>
  );
}
