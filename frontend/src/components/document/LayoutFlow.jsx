import { useRef, useState } from "react";

import { getCarriers, getLayout, previewLayout, readAgain } from "../../api.js";
import { announce } from "../../lib/announce.js";
import { NO_BANK, choicesFrom, layoutId, mapFrom, usableColumns, whatLayoutNeeds } from "../../lib/documentLayout.js";
import { useSending } from "../../lib/documentState.js";
import { useLoad } from "../../lib/useLoad.js";
import { useLeaveGuard } from "../../router.jsx";
import {
  DATE_ORDERS,
  DECIMAL_MARKS,
  DELIMITERS,
  ENCODINGS,
  LAYOUT_COLUMNS,
  OPTIONAL_COLUMNS,
  plural,
} from "../../words.js";
import Button from "../Button.jsx";
import Notice from "../Notice.jsx";
import ReasonList from "../ReasonList.jsx";
import Spinner from "../Spinner.jsx";
import ActionBar, { NEEDS_ID } from "./ActionBar.jsx";
import ChoiceField from "./ChoiceField.jsx";
import ConflictNotice from "./ConflictNotice.jsx";
import LayoutPreview from "./LayoutPreview.jsx";
import OriginalTable from "./OriginalTable.jsx";
import RejectButton from "./RejectButton.jsx";
import Suggestion from "./Suggestion.jsx";

const PREVIEW_ID = "layout-preview";

/** A file that did not match a saved layout: say which column is which, look, then save. */
export default function LayoutFlow({ document, onReadAgain, onDecided, onOpenLatest }) {
  // The delimiter and encoding, once someone picks others than the suggested ones.
  const [format, setFormat] = useState({});
  const layout = useLoad((signal) => getLayout(document.file.id, format, signal), document.file.id);
  const carriers = useLoad(getCarriers);
  const [chosenCarrier, setChosenCarrier] = useState(null);
  const [changes, setChanges] = useState({});
  // The carrier someone confirmed it for, so another carrier needs a new yes.
  const [noBankFor, setNoBankFor] = useState(null);
  const [preview, setPreview] = useState(null);
  const [triedKey, setTriedKey] = useState(null);
  const [rejectNote, setRejectNote] = useState("");
  const [rejectConflict, setRejectConflict] = useState(null);
  const previewing = useSending();
  const saving = useSending();

  const carrierId = chosenCarrier ?? (document.carrier.name ? document.carrier.id : "");
  const carrier = carriers.data?.carriers.find(({ id }) => id === carrierId);
  const choices = layout.data && choicesFrom(layout.data, changes);
  const map = choices && mapFrom(choices, layout.data.map);

  const hasNoBank = noBankFor !== null && noBankFor === carrierId;

  // A preview counts only for the very choices it was made with.
  const key = JSON.stringify([carrierId, map]);
  const latestKey = useRef(key);
  latestKey.current = key;
  const isPreviewed = preview?.key === key;

  const hasChanges = Object.keys(changes).length > 0 || Object.keys(format).length > 0 || chosenCarrier !== null;
  useLeaveGuard(hasChanges || Boolean(rejectNote.trim()));

  function changeFormat(change) {
    setFormat({ ...format, ...change });
    // The columns can have other names now, so begin with a new suggestion.
    setChanges({});
    layout.reload();
  }

  const showPreview = () =>
    previewing.send(async () => {
      setTriedKey(key);
      const answer = await previewLayout(document.file.id, map);
      if (latestKey.current !== key) return;
      setPreview({ key, ...answer });
      announce(`We found ${plural(answer.count, "invoice")} in this file.`);
    });

  const read = (withMap) =>
    saving.send(async () => {
      const { attempt } = layout.data;
      const replaces = carrier?.layout_id ?? null;
      onReadAgain(
        await readAgain(document.file.id, { attempt, carrierId, map: withMap, replaces, noBankDetails: hasNoBank }),
      );
    });

  const openNeeds = choices ? whatLayoutNeeds({ carrierId, choices, hasNoBank }) : [];
  const mapNeeds = openNeeds.filter(
    ({ target }) => target !== layoutId("carrier") && target !== layoutId(NO_BANK),
  );
  const lookFirst = { text: "Look at the preview", target: PREVIEW_ID };
  const needs = mapNeeds.length || isPreviewed ? openNeeds : [lookFirst, ...openNeeds];
  const conflict = [saving.error, rejectConflict].find((error) => error?.status === 409);

  let status = null;
  if (conflict) status = "Open the latest first";
  else if (layout.isLoading) status = "Reading the file";
  else if (layout.error) status = "We could not read the file this way";

  let message = null;
  if (conflict) message = <ConflictNotice error={conflict} onOpenLatest={onOpenLatest} />;
  else if (saving.error) {
    message = (
      <Notice tone="error" title="The layout was not saved">
        {saving.error.message}
      </Notice>
    );
  }

  const column = (field) => {
    const isOptional = OPTIONAL_COLUMNS.includes(field);
    return (
      <ChoiceField
        key={field}
        name={field}
        label={LAYOUT_COLUMNS[field]}
        value={choices.columns[field]}
        options={usableColumns(layout.data.header).map((name) => [name, name])}
        empty={isOptional ? "Not in this file" : "Choose a column"}
        isUnsure={layout.data.unsure.includes(field)}
        onChange={(name) => setChanges({ ...changes, columns: { ...changes.columns, [field]: name } })}
      />
    );
  };

  return (
    <>
      <div className="doc-desk">
        <OriginalTable
          file={document.file}
          header={layout.data?.header ?? []}
          rows={(layout.data?.sample_rows ?? []).map((cells) => ({ cells }))}
          caption="The first rows of the file"
        />

        <fieldset className="doc-work" disabled={saving.isSending}>
          <legend className="visually-hidden">The layout of this file</legend>
          <Suggestion suggestion={document.suggestion} />
          <ReasonList reasons={document.reasons} />

          <section className="card doc-choices" aria-labelledby="carrier-title">
            <h2 id="carrier-title">Who it is from</h2>
            <ChoiceField
              name="carrier"
              label="Carrier"
              value={carrierId}
              options={(carriers.data?.carriers ?? (document.carrier.name ? [document.carrier] : [])).map(
                ({ id, name }) => [id, name],
              )}
              empty={carriers.isLoading ? "One moment" : "Choose a carrier"}
              onChange={setChosenCarrier}
            />
            {carriers.error && (
              <Notice tone="error" title="We could not get the list of carriers" onRetry={carriers.reload}>
                {carriers.error.message}
              </Notice>
            )}
            {carrier?.layout_id && layout.data && (
              <Notice title={`${carrier.name} already has a layout`}>
                <p>Try that one first if this file should look like the others. Saving a new one replaces it.</p>
                <Button isBusy={saving.isSending} disabled={Boolean(conflict)} onClick={() => read(null)}>
                  Use the saved layout
                </Button>
              </Notice>
            )}
          </section>

          {!layout.data && !layout.error && <Spinner label="Looking at the columns" />}
          {layout.error && (
            <Notice tone="error" title="We could not read the file this way" onRetry={layout.reload}>
              {layout.error.message}
            </Notice>
          )}

          {layout.data && (
            <>
              <section className="card doc-choices" aria-labelledby="columns-title">
                <h2 id="columns-title">Which column is which</h2>
                <p className="quiet">We filled in what we recognised. Check each one against the original.</p>
                <div className="doc-pair-grid">{Object.keys(LAYOUT_COLUMNS).map(column)}</div>
                {!choices.columns.bank_account && (
                  <Notice title="No column for bank details">
                    <p>Bank details will not be checked for this carrier, so a changed account would go unnoticed.</p>
                    <label className="doc-tick">
                      <input
                        type="checkbox"
                        id={layoutId(NO_BANK)}
                        checked={hasNoBank}
                        disabled={!carrierId}
                        onChange={(event) => setNoBankFor(event.target.checked ? carrierId : null)}
                      />
                      This file has no bank details, and I am fine with that
                    </label>
                  </Notice>
                )}
              </section>

              <section className="card doc-choices" aria-labelledby="writing-title">
                <h2 id="writing-title">How it is written</h2>
                <div className="doc-pair-grid">
                  <ChoiceField
                    name="date_order"
                    label="Date order"
                    value={choices.date_order}
                    options={Object.entries(DATE_ORDERS)}
                    empty="Choose the order"
                    isUnsure={layout.data.unsure.includes("date_order")}
                    onChange={(value) => setChanges({ ...changes, date_order: value })}
                  />
                  <ChoiceField
                    name="decimal_mark"
                    label="Decimal mark"
                    value={choices.decimal_mark}
                    options={Object.entries(DECIMAL_MARKS)}
                    empty="Choose the mark"
                    isUnsure={layout.data.unsure.includes("decimal_mark")}
                    onChange={(value) => setChanges({ ...changes, decimal_mark: value })}
                  />
                  <ChoiceField
                    name="delimiter"
                    label="What separates the columns"
                    value={format.delimiter ?? layout.data.map.delimiter}
                    options={Object.entries(DELIMITERS)}
                    onChange={(delimiter) => changeFormat({ delimiter })}
                  />
                  <ChoiceField
                    name="encoding"
                    label="How letters are saved"
                    value={format.encoding ?? layout.data.map.encoding}
                    options={Object.entries(ENCODINGS)}
                    onChange={(encoding) => changeFormat({ encoding })}
                  />
                </div>
              </section>

              <section className="card doc-choices" aria-labelledby={PREVIEW_ID}>
                <h2 id={PREVIEW_ID} tabIndex={-1}>
                  See if it works
                </h2>
                <p>
                  {preview && !isPreviewed
                    ? "You changed something, so look at the preview again."
                    : "This only shows what we would read. It saves nothing."}
                </p>
                <Button
                  isBusy={previewing.isSending}
                  disabled={mapNeeds.length > 0 || status !== null}
                  onClick={showPreview}
                  aria-describedby={NEEDS_ID}
                >
                  Show the preview
                </Button>
                {previewing.error && triedKey === key && (
                  <Notice tone="error" title="This layout does not work yet">
                    {previewing.error.message}
                  </Notice>
                )}
                {isPreviewed && <LayoutPreview preview={preview} />}
              </section>
            </>
          )}
        </fieldset>
      </div>

      <ActionBar needs={needs} status={status} message={message}>
        <Button
          variant="primary"
          isBusy={saving.isSending}
          disabled={status !== null || needs.length > 0 || !isPreviewed}
          onClick={() => read(map)}
          aria-describedby={NEEDS_ID}
        >
          Save the layout and read the file
        </Button>
        <RejectButton
          documentId={document.id}
          note={rejectNote}
          onNote={setRejectNote}
          onRejected={onDecided}
          onConflict={setRejectConflict}
        />
      </ActionBar>
    </>
  );
}
