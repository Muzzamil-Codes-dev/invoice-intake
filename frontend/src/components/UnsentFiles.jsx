import { SERVER_OFF } from "../api.js";
import { forgetFailed, retryFailed } from "../lib/uploads.js";
import { plural } from "../words.js";
import Button from "./Button.jsx";

/** Files that never reached a tray, each with the reason. */
export default function UnsentFiles({ uploads }) {
  const failed = uploads.filter((entry) => entry.status === "failed");
  if (!failed.length) return null;
  const isServerOff = failed.every((entry) => entry.message === SERVER_OFF);

  return (
    <section className="notice unsent" data-tone="error" role="alert">
      <strong>{plural(failed.length, "file")} could not be sent</strong>
      {isServerOff && <p>{SERVER_OFF}</p>}
      <ul>
        {failed.map(({ key, name, message }) => (
          <li key={key}>
            <span className="file-name">{name}</span>
            {!isServerOff && <span>{message}</span>}
          </li>
        ))}
      </ul>
      <div className="button-row">
        {failed.some((entry) => entry.mayRetry) && <Button onClick={retryFailed}>Try again</Button>}
        <Button variant="text" onClick={forgetFailed}>
          Clear
        </Button>
      </div>
    </section>
  );
}
