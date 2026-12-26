import { Link } from "../../router.jsx";
import OutcomeBadge from "../OutcomeBadge.jsx";
import ReasonList from "../ReasonList.jsx";
import NextWaiting from "./NextWaiting.jsx";

/** What became of a file after it was read with another layout. */
export default function ReadAgainResult({ documents, oldId }) {
  return (
    <>
      <ul className="doc-results">
        {documents.map(({ id, number, outcome, reasons }) => (
          <li key={id} className="card">
            <OutcomeBadge outcome={outcome} />
            <Link to={`/documents/${id}`}>{number ?? "No invoice number"}</Link>
            {outcome !== "loaded" && <ReasonList reasons={reasons} />}
          </li>
        ))}
      </ul>
      <NextWaiting id={oldId} />
    </>
  );
}
