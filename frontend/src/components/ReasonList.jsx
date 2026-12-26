import { reasonHelp, reasonLabel } from "../words.js";
import Icon from "./Icon.jsx";

/**
 * Reasons in plain words, as the server wrote them.
 * `showLabel` adds the short name above each, `showHelp` what to do about it.
 */
export default function ReasonList({ reasons, showLabel = false, showHelp = false }) {
  if (!reasons.length) return null;
  return (
    <ul className="reasons">
      {reasons.map(({ code, field, message }) => (
        <li key={`${code} ${field} ${message}`}>
          <Icon name="warning" />
          <div>
            {showLabel && <strong>{reasonLabel(code)}</strong>}
            <p>{message}</p>
            {showHelp && <p className="quiet">{reasonHelp(code)}</p>}
          </div>
        </li>
      ))}
    </ul>
  );
}
