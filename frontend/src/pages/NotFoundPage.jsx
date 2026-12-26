import EmptyState from "../components/EmptyState.jsx";
import PageHeading from "../components/PageHeading.jsx";
import { usePageTitle } from "../lib/usePageTitle.js";
import { Link } from "../router.jsx";

export default function NotFoundPage() {
  usePageTitle("Page not found");
  return (
    <>
      <PageHeading title="There is no page here" />
      <EmptyState title="This tray is empty">
        <p>The address may be mistyped, or the page has moved.</p>
        <Link to="/" className="button primary">
          Go to Drop files
        </Link>
      </EmptyState>
    </>
  );
}
