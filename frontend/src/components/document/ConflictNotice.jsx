import { useSending } from "../../lib/documentState.js";
import Button from "../Button.jsx";
import Notice from "../Notice.jsx";

/** Someone else got there first. Nothing typed is lost until the person opens the latest. */
export default function ConflictNotice({ error, onOpenLatest }) {
  const { send, isSending, error: problem } = useSending();
  return (
    <Notice tone="error" title="Nothing was saved">
      <p>{problem ? problem.message : `${error.message} What you typed stays here until you open the latest.`}</p>
      <Button isBusy={isSending} onClick={() => send(onOpenLatest)}>
        Open the latest
      </Button>
    </Notice>
  );
}
