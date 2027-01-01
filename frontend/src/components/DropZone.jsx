import { useEffect, useRef, useState } from "react";

import Tray from "./Tray.jsx";

const hasFiles = (event) => [...(event.dataTransfer?.types ?? [])].includes("Files");

/** A folder looks like a file with no way to open it, so leave folders out. */
function filesIn({ files, items }) {
  const all = [...files];
  if (!items?.length) return { files: all, folders: 0 };
  const folders = [...items]
    .map((item) => item.webkitGetAsEntry?.())
    .filter((entry) => entry?.isDirectory)
    .map((entry) => entry.name);
  const kept = all.filter((file) => !folders.includes(file.name));
  return { files: kept, folders: folders.length };
}

/** Drop files anywhere on the page, or choose them with the button. */
export default function DropZone({ onFiles }) {
  const [isOver, setIsOver] = useState(false);
  const [hadFolder, setHadFolder] = useState(false);
  const receive = useRef(onFiles);
  receive.current = onFiles;

  useEffect(() => {
    // The whole page takes files. Otherwise a near miss makes the browser open the file.
    function over(event) {
      if (!hasFiles(event)) return;
      event.preventDefault();
      setIsOver(true);
    }
    function leave(event) {
      if (event.relatedTarget === null) setIsOver(false);
    }
    function drop(event) {
      if (!hasFiles(event)) return;
      event.preventDefault();
      setIsOver(false);
      const dropped = filesIn(event.dataTransfer);
      setHadFolder(dropped.folders > 0);
      receive.current(dropped.files);
    }
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  }, []);

  function choose(event) {
    const files = [...event.target.files];
    // Lets someone choose the same file twice in a row.
    event.target.value = "";
    setHadFolder(false);
    onFiles(files);
  }

  return (
    <div className="drop-zone" data-over={isOver || undefined}>
      <Tray papers={3} />
      <p className="drop-words">{isOver ? "Let go to send them" : "Drop invoices here"}</p>
      <input
        id="files"
        className="visually-hidden"
        type="file"
        multiple
        accept=".csv,.tsv,.txt,.pdf,.eml,text/csv,application/pdf,message/rfc822"
        onChange={choose}
        aria-describedby="files-help"
      />
      <label className="button primary" htmlFor="files">
        Choose files
      </label>
      <p id="files-help" className="quiet">
        CSV files, PDFs and saved emails (.eml), up to 5 MB each
      </p>
      {hadFolder && (
        <p className="field-problem" role="alert">
          We cannot take a whole folder. Open it and drop the files inside.
        </p>
      )}
    </div>
  );
}
