import { useHeldLeave } from "../router.jsx";
import Button from "./Button.jsx";
import Dialog from "./Dialog.jsx";

/** Shown by the app when a page with unsaved changes is about to be left. */
export default function LeaveDialog() {
  const { isAsking, stay, leave } = useHeldLeave();
  if (!isAsking) return null;
  return (
    <Dialog
      title="Leave without saving?"
      onClose={stay}
      actions={
        <>
          <Button variant="primary" onClick={stay}>
            Stay here
          </Button>
          <Button onClick={leave}>Leave</Button>
        </>
      }
    >
      <p>What you typed on this page will be lost.</p>
    </Dialog>
  );
}
