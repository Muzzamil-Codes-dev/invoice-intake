import { memo, useRef } from "react";

import { fieldId, inputKind, showValue } from "../../lib/documentReview.js";
import { fieldLabel, formatDate } from "../../words.js";
import Button from "../Button.jsx";
import Problem from "./Problem.jsx";

const INPUTS = {
  date: { type: "date", max: "9999-12-31" },
  amount: { type: "text", inputMode: "decimal", autoComplete: "off", maxLength: 100 },
  text: { type: "text", autoComplete: "off", maxLength: 2000 },
};

/**
 * One value to look at or correct, with its problems under it.
 * `typed` is undefined until someone types. Memoised, because an invoice can have 900 of these.
 */
export default memo(function ValueField({ field, read, typed, reasons, ticks, hasSource, onType, onTick, onPoint }) {
  const input = useRef(null);
  const id = fieldId(field);
  const label = fieldLabel(field);
  const isChanged = typed !== undefined && typed.trim() !== (read ?? "").trim();
  const mustFix = reasons?.some(({ may_accept }) => !may_accept);
  const value = typed ?? read ?? "";
  // A date box shows day and month in the order of the browser, so write the month out as well.
  const writtenDate = inputKind(field) === "date" && value ? formatDate(value) : null;
  const describedBy = [writtenDate && `${id}-written`, reasons && `${id}-problems`, isChanged && `${id}-read`, !hasSource && `${id}-source`];

  function undo() {
    onType(field, read ?? "");
    input.current.focus();
  }

  return (
    <div
      className="field doc-field"
      onFocus={() => onPoint("focus", field)}
      onBlur={() => onPoint("focus", null)}
      onMouseEnter={() => onPoint("hover", field)}
      onMouseLeave={() => onPoint("hover", null)}
    >
      <label htmlFor={id}>{label}</label>
      <input
        ref={input}
        id={id}
        {...INPUTS[inputKind(field)]}
        value={value}
        onChange={(event) => onType(field, event.target.value)}
        aria-invalid={mustFix || undefined}
        aria-describedby={describedBy.filter(Boolean).join(" ") || undefined}
      />
      {writtenDate && (
        <p className="quiet" id={`${id}-written`}>
          {writtenDate}
        </p>
      )}
      {isChanged && (
        <div className="doc-read">
          <span id={`${id}-read`}>{read ? `We read ${showValue(field, read)}` : "We read nothing here"}</span>
          <Button variant="text" onClick={undo} aria-label={`Undo ${label}`}>
            Undo
          </Button>
        </div>
      )}
      {reasons && (
        <ul className="reasons" id={`${id}-problems`}>
          {reasons.map((reason, index) => (
            <Problem key={index} reason={reason} ticks={ticks} onTick={onTick} />
          ))}
        </ul>
      )}
      {!hasSource && (
        <p className="quiet" id={`${id}-source`}>
          Not found in the file
        </p>
      )}
    </div>
  );
});
