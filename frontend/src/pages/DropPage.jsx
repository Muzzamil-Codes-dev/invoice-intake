import { useEffect, useRef, useState } from "react";

import { getCarriers } from "../api.js";
import Button from "../components/Button.jsx";
import DropZone from "../components/DropZone.jsx";
import ExampleFiles from "../components/ExampleFiles.jsx";
import Notice from "../components/Notice.jsx";
import OutcomeTrays from "../components/OutcomeTrays.jsx";
import PageHeading from "../components/PageHeading.jsx";
import UnsentFiles from "../components/UnsentFiles.jsx";
import { addFiles, refreshOutcomes, useUploads } from "../lib/uploads.js";
import { useLoad } from "../lib/useLoad.js";
import { usePageTitle } from "../lib/usePageTitle.js";
import { plural } from "../words.js";

export default function DropPage() {
  usePageTitle("Drop files");
  const carriers = useLoad(getCarriers);
  const uploads = useUploads();
  const [carrierId, setCarrierId] = useState("");
  const [held, setHeld] = useState([]);
  const select = useRef(null);
  const list = carriers.data?.carriers ?? [];
  const carrier = list.find(({ id }) => id === carrierId);
  const needsCarrier = held.length > 0 && !carrier;

  useEffect(() => {
    refreshOutcomes();
  }, []);

  function receive(files) {
    if (!files.length) return;
    if (carrier) {
      addFiles([...held, ...files], carrier);
      setHeld([]);
      return;
    }
    setHeld([...held, ...files]);
    // Closing the browser's file window hands focus back to "Choose files" first.
    setTimeout(() => select.current?.focus());
  }

  function sendHeld() {
    addFiles(held, carrier);
    setHeld([]);
  }

  return (
    <>
      <PageHeading title="Drop your invoices here">
        We read each one, load what is right, and tell you in plain words about the rest.
      </PageHeading>

      <div className="drop-desk">
        <section className="drop-card" aria-label="Send files">
          <div className="field">
            <label htmlFor="carrier">Which carrier are they from?</label>
            <select
              id="carrier"
              ref={select}
              value={carrierId}
              onChange={(event) => setCarrierId(event.target.value)}
              aria-invalid={needsCarrier || undefined}
              aria-describedby={needsCarrier ? "carrier-problem" : undefined}
            >
              <option value="">{carriers.isLoading ? "One moment" : "Choose a carrier"}</option>
              {list.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
            {needsCarrier && (
              <p id="carrier-problem" className="field-problem" role="alert">
                Choose the carrier first. We kept your {plural(held.length, "file")}.
              </p>
            )}
          </div>

          {carriers.error && (
            <Notice tone="error" title="We could not get the list of carriers" onRetry={carriers.reload}>
              {carriers.error.message}
            </Notice>
          )}

          <DropZone onFiles={receive} />

          {held.length > 0 && (
            <div className="held">
              <ul aria-label="Files not sent yet">
                {held.map((file, index) => (
                  <li key={`${index} ${file.name}`}>{file.name}</li>
                ))}
              </ul>
              <div className="button-row">
                {carrier && (
                  <Button variant="primary" onClick={sendHeld}>
                    Send {plural(held.length, "file")} from {carrier.name}
                  </Button>
                )}
                <Button variant="text" onClick={() => setHeld([])}>
                  Remove
                </Button>
              </div>
            </div>
          )}
        </section>

        <ExampleFiles />
      </div>

      <UnsentFiles uploads={uploads} />
      <OutcomeTrays uploads={uploads} />
    </>
  );
}
