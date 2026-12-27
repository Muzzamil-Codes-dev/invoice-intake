import { SUGGESTIONS, timeAgo } from "../../words.js";
import Icon from "../Icon.jsx";

const TITLE_ID = "suggestion-title";

/**
 * What an assistant suggested, for a person to weigh. A carrier's text may have fooled it, so
 * this looks like neither a decision nor a check of ours: no outcome colour, no button, no tick.
 * Text and name are only ever text, and <bdi> keeps odd letters from reordering our own words.
 */
export default function Suggestion({ suggestion }) {
  if (!suggestion) return null;
  const { action, why, by, at } = suggestion;
  return (
    <section className="card doc-suggestion" aria-labelledby={TITLE_ID}>
      <h2 id={TITLE_ID}>
        <Icon name="suggestion" />
        <span>
          Suggested by the assistant, asked by <bdi>{by}</bdi>, {timeAgo(at)}
        </span>
      </h2>
      <p>{SUGGESTIONS[action]}</p>
      <blockquote>
        <p>
          &quot;<bdi>{why}</bdi>&quot;
        </p>
      </blockquote>
      <p>It can be wrong. Check it before you decide.</p>
    </section>
  );
}
