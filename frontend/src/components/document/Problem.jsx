import { reasonKey, tickId } from "../../lib/documentReview.js";
import { acceptLabel, reasonHelp } from "../../words.js";
import Icon from "../Icon.jsx";

const LINES_HELP = "Lines cannot be added here. Reject this one and ask the carrier for a new one.";

/** One reason in plain words. If a person may accept it, there is a tick box to do so. */
export default function Problem({ reason, ticks, onTick }) {
  const messageId = `about-${tickId(reason)}`;
  return (
    <li>
      <Icon name="warning" />
      <div>
        <div id={messageId}>
          <p>{reason.message}</p>
          <p className="quiet">{reason.field === "lines" ? LINES_HELP : reasonHelp(reason.code)}</p>
        </div>
        {reason.may_accept && (
          <label className="doc-tick">
            <input
              type="checkbox"
              id={tickId(reason)}
              checked={ticks.has(reasonKey(reason))}
              onChange={() => onTick(reason)}
              aria-describedby={messageId}
            />
            {acceptLabel(reason.code)}
          </label>
        )}
        {reason.code === "bank_changed" && (
          <p className="quiet">
            Accepting covers this invoice only. The details on file stay as they are, so the next invoice stops too.
          </p>
        )}
      </div>
    </li>
  );
}
