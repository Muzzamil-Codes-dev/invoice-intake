import PageHeading from "../components/PageHeading.jsx";
import { usePageTitle } from "../lib/usePageTitle.js";

export default function ProgressPage() {
  usePageTitle("How it is going");
  return <PageHeading title="How it is going">Counts for each carrier will be shown here.</PageHeading>;
}
