import { useRef, useState } from "react";

import { rejectDocument } from "../../api.js";
import { useSending } from "../../lib/documentState.js";
import Button from "../Button.jsx";
import Dialog from "../Dialog.jsx";
import Notice from "../Notice.jsx";

/** Rejects a document, after asking why. The note lives in the page, so closing keeps it. */
export default function RejectButton({ documentId, note, onNote, onRejected, onConflict, children }) {
  const [isOpen, setIsOpen] = useState(false);
  const [isNoteMissing, setIsNoteMissing] = useState(false);
  const { send, isSending, error } = useSending();
  const input = useRef(null);

  function reject() {
    setIsNoteMissing(!note.trim());
    if (!note.trim()) {
      input.current.focus();
      return;
    }
    send(async () => {
      try {
        onRejected(await rejectDocument(documentId, { note }));
      } catch (problem) {
        if (problem.status !== 409) throw problem;
        setIsOpen(false);
        onConflict(problem);
      }
    });
  }

  return (
    <>
      <Button onClick={() => setIsOpen(true)}>Reject</Button>
      {isOpen && (
        <Dialog
          title="Reject this one?"
          onClose={() => setIsOpen(false)}
          actions={
            <>
              <Button onClick={() => setIsOpen(false)}>Keep it</Button>
              <Button variant="danger" isBusy={isSending} onClick={reject}>
                Reject it
              </Button>
            </>
          }
        >
          <p>It will not go into the invoice records. {children}</p>
          <div className="field">
            <label htmlFor="reject-note">Why do you reject it?</label>
            <textarea
              id="reject-note"
              ref={input}
              value={note}
              maxLength={2000}
              onChange={(event) => onNote(event.target.value)}
              aria-invalid={(isNoteMissing && !note.trim()) || undefined}
              aria-describedby={isNoteMissing ? "reject-problem" : undefined}
            />
            {isNoteMissing && !note.trim() && (
              <p id="reject-problem" className="field-problem" role="alert">
                Write a note first, so others know why.
              </p>
            )}
          </div>
          {error && (
            <Notice tone="error" title="It was not rejected">
              {error.message}
            </Notice>
          )}
        </Dialog>
      )}
    </>
  );
}
