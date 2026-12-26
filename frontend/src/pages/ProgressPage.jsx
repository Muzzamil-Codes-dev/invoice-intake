import { getProgress } from "../api.js";
import EmptyState from "../components/EmptyState.jsx";
import Notice from "../components/Notice.jsx";
import PageHeading from "../components/PageHeading.jsx";
import Spinner from "../components/Spinner.jsx";
import CarrierTable from "../components/progress/CarrierTable.jsx";
import OutcomeCounts from "../components/progress/OutcomeCounts.jsx";
import TopReasons from "../components/progress/TopReasons.jsx";
import { useLoad } from "../lib/useLoad.js";
import { usePageTitle } from "../lib/usePageTitle.js";
import { Link } from "../router.jsx";
import { plural } from "../words.js";

export default function ProgressPage() {
  usePageTitle("How it is going");
  const { data, error, isLoading, reload } = useLoad(getProgress);
  const hasDocuments = data !== null && data.documents > 0;

  return (
    <>
      {/* A new viewKey moves focus here when "Try again" goes away. */}
      <PageHeading title="How it is going" viewKey={error ? "error" : "page"}>
        {hasDocuments && `${plural(data.documents, "invoice")} from ${plural(data.files, "file")} so far.`}
      </PageHeading>

      {isLoading && <Spinner label="Adding it up" />}
      {error && (
        <Notice tone="error" title="We could not get the numbers" onRetry={reload}>
          {error.message}
        </Notice>
      )}
      {data && !hasDocuments && (
        <EmptyState title="Nothing to count yet">
          <p>Once you drop your first file, you can see here how each carrier is doing.</p>
          <Link to="/" className="button primary">
            Drop files
          </Link>
        </EmptyState>
      )}
      {hasDocuments && (
        <div className="progress-parts">
          <OutcomeCounts outcomes={data.outcomes} documents={data.documents} />
          <TopReasons reasons={data.reasons} />
          <CarrierTable carriers={data.carriers} />
        </div>
      )}
    </>
  );
}
