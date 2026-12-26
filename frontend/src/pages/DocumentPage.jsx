import { useState } from "react";

import { getDocument } from "../api.js";
import DecidedDocument from "../components/document/DecidedDocument.jsx";
import DocumentReview from "../components/document/DocumentReview.jsx";
import LayoutFlow from "../components/document/LayoutFlow.jsx";
import ReadAgainResult from "../components/document/ReadAgainResult.jsx";
import Notice from "../components/Notice.jsx";
import PageHeading from "../components/PageHeading.jsx";
import Spinner from "../components/Spinner.jsx";
import { announce } from "../lib/announce.js";
import { isDecided } from "../lib/documentReview.js";
import { describeOutcomes } from "../lib/uploads.js";
import { useLoad } from "../lib/useLoad.js";
import { usePageTitle } from "../lib/usePageTitle.js";
import { refreshWaiting } from "../lib/waiting.js";
import { Link } from "../router.jsx";
import { outcomeLabel, timeAgo } from "../words.js";

function titleOf(document, readAgain) {
  if (!document) return "One document";
  if (readAgain) return "We read the file again";
  if (document.needs_layout) return "Show us how to read this file";
  return document.values.number ? `Invoice ${document.values.number}` : "Invoice without a number";
}

/** One document: decide it, show how to read its file, or see what was decided. */
export default function DocumentPage({ id }) {
  const { data: document, error, reload, setData } = useLoad((signal) => getDocument(id, signal), id);
  const [isNew, setIsNew] = useState(false);
  const [readAgain, setReadAgain] = useState(null);
  // Goes up when another version of the document takes over, so nothing typed is carried along.
  const [version, setVersion] = useState(1);
  const title = titleOf(document, readAgain);
  usePageTitle(title);

  function show(latest) {
    setData(latest);
    setVersion((before) => before + 1);
  }

  function showDecided(latest) {
    show(latest);
    setIsNew(true);
    announce(`${outcomeLabel(latest.outcome)}.`);
    refreshWaiting();
  }

  function showReadAgain(result) {
    setReadAgain(result);
    setVersion((before) => before + 1);
    announce(`We read the file again. ${describeOutcomes(result.documents)}.`);
    refreshWaiting();
  }

  // Fetched first and shown after, so a server that is off costs nobody their typing.
  async function openLatest() {
    show(await getDocument(id));
    refreshWaiting();
  }

  return (
    <>
      <PageHeading title={title} viewKey={version}>
        {document && (
          <>
            From {document.carrier.name ?? "a carrier we do not know"}, in{" "}
            <span className="file-name">{document.file.name}</span>, received {timeAgo(document.file.received_at)}
          </>
        )}
      </PageHeading>

      {!document && !error && <Spinner label="Getting the document" />}
      {!document && error && (
        <Notice tone="error" title="We could not open this one" onRetry={error.mayRetry ? reload : undefined}>
          <p>{error.message}</p>
          <Link to="/person">See what is waiting</Link>
        </Notice>
      )}
      {document && (
        <Body
          key={version}
          document={document}
          isNew={isNew}
          readAgain={readAgain}
          onDecided={showDecided}
          onReadAgain={showReadAgain}
          onOpenLatest={openLatest}
        />
      )}
    </>
  );
}

function Body({ document, isNew, readAgain, onDecided, onReadAgain, onOpenLatest }) {
  if (readAgain) return <ReadAgainResult documents={readAgain.documents} oldId={document.id} />;
  if (isDecided(document)) return <DecidedDocument document={document} isNew={isNew} />;
  if (document.needs_layout) {
    return (
      <LayoutFlow document={document} onDecided={onDecided} onReadAgain={onReadAgain} onOpenLatest={onOpenLatest} />
    );
  }
  return <DocumentReview document={document} onDecided={onDecided} onOpenLatest={onOpenLatest} />;
}
