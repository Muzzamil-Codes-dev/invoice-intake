import { useWaitingCount } from "../lib/waiting.js";
import { Link } from "../router.jsx";
import ThemeToggle from "./ThemeToggle.jsx";
import Tray from "./Tray.jsx";

export default function SiteHeader({ routeName }) {
  const waiting = useWaitingCount();
  const current = (name) => (routeName === name ? "page" : undefined);

  return (
    <header className="site-header">
      <Link to="/" className="brand">
        <Tray papers={1} />
        <span>
          Invoice intake
          <small>Northgate Freight</small>
        </span>
      </Link>
      <nav aria-label="Main">
        <Link to="/" aria-current={current("drop")}>
          Drop files
        </Link>
        <Link to="/person" aria-current={current("person")}>
          Needs a person
          {waiting > 0 && (
            <>
              <span className="count" aria-hidden="true">
                {waiting}
              </span>{" "}
              <span className="visually-hidden">{`(${waiting} waiting)`}</span>
            </>
          )}
        </Link>
        <Link to="/progress" aria-current={current("progress")}>
          How it is going
        </Link>
      </nav>
      <ThemeToggle />
    </header>
  );
}
