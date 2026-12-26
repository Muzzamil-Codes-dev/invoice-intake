import { listDocuments } from "../api.js";
import EmptyState from "../components/EmptyState.jsx";
import Notice from "../components/Notice.jsx";
import PageHeading from "../components/PageHeading.jsx";
import Spinner from "../components/Spinner.jsx";
import WaitingGroup from "../components/person/WaitingGroup.jsx";
import { groupByReason } from "../lib/grouping.js";
import { useLoad } from "../lib/useLoad.js";
import { usePageTitle } from "../lib/usePageTitle.js";
import { Link } from "../router.jsx";

export default function PersonPage() {
  usePageTitle("Needs a person");
  const { data, error, isLoading, reload } = useLoad(listDocuments);
  const groups = data ? groupByReason(data.documents) : [];

  return (
    <>
      {/* A new viewKey moves focus here when "Try again" goes away. */}
      <PageHeading title="Needs a person" viewKey={error ? "error" : "page"}>
        These invoices could be right, but someone has to decide. They are grouped by what stopped them when
        they came in, the most common first.
      </PageHeading>

      {isLoading && <Spinner label="Getting the list" />}
      {error && (
        <Notice tone="error" title="We could not get the list" onRetry={reload}>
          {error.message}
        </Notice>
      )}
      {data && groups.length === 0 && (
        <EmptyState title="Nothing is waiting for you">
          <p>Every invoice so far has been dealt with. New ones that need a decision will show up here.</p>
          <Link to="/" className="button primary">
            Drop files
          </Link>
        </EmptyState>
      )}
      {groups.length > 0 && (
        <div className="waiting-groups">
          {groups.map((group) => (
            <WaitingGroup key={group.code} group={group} />
          ))}
        </div>
      )}
    </>
  );
}
