import { layoutId } from "../../lib/documentLayout.js";
import Icon from "../Icon.jsx";

/**
 * One choice about a layout. `options` is `[[value, label]]` and `empty` the words for no
 * choice. `isUnsure` says that the file itself does not tell, so a person has to.
 */
export default function ChoiceField({ name, label, value, options, empty, isUnsure = false, onChange }) {
  const id = layoutId(name);
  return (
    <div className="field" data-unsure={isUnsure || undefined}>
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-describedby={isUnsure ? `${id}-unsure` : undefined}
      >
        {empty && <option value="">{empty}</option>}
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
      {isUnsure && (
        <p className="doc-unsure" id={`${id}-unsure`}>
          <Icon name="warning" />
          We are not sure about this one, so please choose.
        </p>
      )}
    </div>
  );
}
