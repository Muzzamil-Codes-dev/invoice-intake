import { outcomeLabel } from "../words.js";
import Icon from "./Icon.jsx";

export default function OutcomeBadge({ outcome }) {
  return (
    <span className="badge" data-outcome={outcome}>
      <Icon name={outcome} size={16} />
      {outcomeLabel(outcome)}
    </span>
  );
}
