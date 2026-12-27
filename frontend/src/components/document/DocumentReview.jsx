import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { loadDocument, withLostAnswer } from "../../api.js";
import { NOTE_ID, lineFields, reasonKey, splitReasons, whatIsNeeded } from "../../lib/documentReview.js";
import { useReview, useSending } from "../../lib/documentState.js";
import { useLeaveGuard } from "../../router.jsx";
import { INVOICE_FIELDS } from "../../words.js";
import Button from "../Button.jsx";
import Notice from "../Notice.jsx";
import ActionBar, { NEEDS_ID } from "./ActionBar.jsx";
import ConflictNotice from "./ConflictNotice.jsx";
import EarlierInvoice from "./EarlierInvoice.jsx";
import OriginalTable from "./OriginalTable.jsx";
import RejectButton from "./RejectButton.jsx";
import ReviewSummary from "./ReviewSummary.jsx";
import Suggestion from "./Suggestion.jsx";
import ValueField from "./ValueField.jsx";

/** An invoice that waits for a person: correct it, accept what may be accepted, load or reject. */
export default function DocumentReview({ document, onDecided, onOpenLatest }) {
  const review = useReview(document);
  const { typed, type, corrections, checked, ticks, toggleTick, checkError, isChecking } = review;
  const loading = useSending();
  const [note, setNote] = useState("");
  const [rejectNote, setRejectNote] = useState("");
  const [rejectConflict, setRejectConflict] = useState(null);
  const [wasRefused, setWasRefused] = useState(false);
  const refusal = useRef(null);
  const [pointed, setPointed] = useState({ focus: null, hover: null });
  const point = useCallback((how, field) => setPointed((before) => ({ ...before, [how]: field })), []);

  const { reasons, duplicate } = checked;
  const { byField, wholeDocument } = useMemo(() => splitReasons(reasons, document.values), [reasons, document]);
  const needs = duplicate ? [] : whatIsNeeded({ reasons, ticks, note });
  const hasCorrections = Object.keys(corrections).length > 0;
  const conflict = [loading.error, checkError, rejectConflict].find((error) => error?.status === 409);
  const mayAccept = reasons.some(({ may_accept }) => may_accept);

  // Only compare with the first invoice while its number is what stops this one.
  const hasSameNumber = reasons.some(({ code }) => code === "same_number_different_content");
  const earlier = hasSameNumber ? checked.earlier : null;

  useLeaveGuard(hasCorrections || ticks.size > 0 || Boolean(note.trim() || rejectNote.trim()));

  useEffect(() => {
    // The button that had the focus is disabled now, so go to what happened.
    if (wasRefused) refusal.current?.focus();
  }, [wasRefused]);

  const load = () =>
    loading.send(async () => {
      setWasRefused(false);
      const accepted = duplicate ? [] : reasons.filter((reason) => ticks.has(reasonKey(reason)));
      const { answer: result, decided } = await withLostAnswer(document.id, () =>
        loadDocument(document.id, { corrections, accepted, note }),
      );
      if (decided) {
        onDecided(decided);
        return;
      }
      if (result.saved) {
        onDecided(result.document);
        return;
      }
      const { reasons: left, earlier: first, suggestion } = result;
      review.takeVerdict({ reasons: left, earlier: first, suggestion, duplicate: false });
      setWasRefused(true);
    });

  const fields = (names) =>
    names.map((field) => (
      <ValueField
        key={field}
        field={field}
        read={document.values[field]}
        typed={typed[field]}
        reasons={byField[field]}
        ticks={ticks}
        hasSource={field in document.sources}
        onType={type}
        onTick={toggleTick}
        onPoint={point}
      />
    ));

  let status = null;
  if (conflict) status = "Open the latest first";
  else if (checkError) status = "Your changes have to be checked first";
  else if (isChecking) status = "Checking your changes";

  let message = null;
  if (conflict) message = <ConflictNotice error={conflict} onOpenLatest={onOpenLatest} />;
  else if (checkError) {
    message = (
      <Notice tone="error" title="We could not check your changes" onRetry={review.retryCheck}>
        {checkError.message}
      </Notice>
    );
  } else if (loading.error) {
    message = (
      <Notice tone="error" title={loading.error.isUnknown ? "We do not know if it was loaded" : "It was not loaded"}>
        {loading.error.message}
      </Notice>
    );
  } else if (wasRefused) {
    message = (
      <div ref={refusal} tabIndex={-1}>
        <Notice title="Nothing was loaded yet">
          What stops this invoice has changed since you looked. Please go through it once more.
        </Notice>
      </div>
    );
  }

  return (
    <>
      <div className="doc-desk">
        <OriginalTable
          file={document.file}
          header={document.header}
          rows={document.rows}
          sources={document.sources}
          pointedField={pointed.hover ?? pointed.focus}
          caption="Rows of this invoice as they are in the file"
        />
        <div className="doc-work">
          <Suggestion suggestion={checked.suggestion} />
          <ReviewSummary
            checked={checked}
            hasCorrections={hasCorrections}
            wholeDocument={wholeDocument}
            ticks={ticks}
            onTick={toggleTick}
          />
          {earlier && <EarlierInvoice earlier={earlier} values={checked.values} />}
          <fieldset className="doc-values" disabled={loading.isSending}>
            <legend className="visually-hidden">What we read</legend>
            <div className="card doc-fields">{fields(INVOICE_FIELDS)}</div>
            <ol className="doc-lines" aria-label="Lines">
              {Array.from({ length: document.line_count }, (_, index) => (
                <li key={index} className="card doc-line">
                  {fields(lineFields(index + 1))}
                </li>
              ))}
            </ol>
            <div className="card field">
              <label htmlFor={NOTE_ID}>{mayAccept ? "I accept this because" : "Note, if you like"}</label>
              <textarea
                id={NOTE_ID}
                value={note}
                maxLength={2000}
                onChange={(event) => setNote(event.target.value)}
                aria-describedby={mayAccept ? "note-help" : undefined}
              />
              {mayAccept && (
                <p id="note-help" className="quiet">
                  One note for everything you ticked.
                </p>
              )}
            </div>
          </fieldset>
        </div>
      </div>

      <ActionBar needs={needs} status={status} message={message}>
        <Button
          variant="primary"
          onClick={load}
          isBusy={loading.isSending}
          disabled={status !== null || needs.length > 0}
          aria-describedby={NEEDS_ID}
        >
          {duplicate ? "File it as a duplicate" : "Load this invoice"}
        </Button>
        <RejectButton
          documentId={document.id}
          note={rejectNote}
          onNote={setRejectNote}
          onRejected={onDecided}
          onConflict={setRejectConflict}
        >
          {hasCorrections && "Your changes are not saved with it."}
        </RejectButton>
      </ActionBar>
    </>
  );
}
