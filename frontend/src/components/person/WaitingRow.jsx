import { Link } from "../../router.jsx";
import { formatMoney, reasonLabel, timeSince } from "../../words.js";
import Icon from "../Icon.jsx";

/** One waiting invoice. The whole row can be clicked, but there is one link to tab to. */
export default function WaitingRow({ document }) {
  const { id, carrier, number, total, currency, file_name: fileName, received_at: receivedAt } = document;
  const others = document.otherReasons.map(reasonLabel).join(", ");

  return (
    <li className="waiting-row">
      <div className="waiting-name">
        <Link to={`/documents/${id}`} className="waiting-link">
          {number ?? `No invoice number, from ${fileName}`}
        </Link>
        <p className="quiet">{carrier.name ?? carrier.id}</p>
      </div>
      <p className="waiting-total">{total === null ? "No total" : formatMoney(total, currency)}</p>
      <p className="waiting-time">Waiting {timeSince(receivedAt)}</p>
      <Icon name="arrow" />
      {others && <p className="waiting-others quiet">Also: {others}</p>}
    </li>
  );
}
