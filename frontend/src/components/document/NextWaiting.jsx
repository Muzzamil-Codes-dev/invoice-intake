import { listDocuments } from "../../api.js";
import { nextWaiting } from "../../lib/documentReview.js";
import { useLoad } from "../../lib/useLoad.js";
import { Link } from "../../router.jsx";
import Icon from "../Icon.jsx";

/** The way on: the next document that waits, or the list when we cannot tell. */
export default function NextWaiting({ id }) {
  const { data, error } = useLoad(listDocuments, id);
  if (!data && !error) return null;
  if (error) {
    return (
      <Link to="/person" className="button">
        See what is waiting
      </Link>
    );
  }
  const next = nextWaiting(data.documents, id);
  if (!next) return <p>Nothing else is waiting. Well done.</p>;
  return (
    <Link to={`/documents/${next.id}`} className="button primary doc-next">
      <span className="file-name">Next: {next.number ?? next.file_name}</span>
      <Icon name="arrow" />
    </Link>
  );
}
