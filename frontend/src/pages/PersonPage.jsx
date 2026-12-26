import PageHeading from "../components/PageHeading.jsx";
import { usePageTitle } from "../lib/usePageTitle.js";

export default function PersonPage() {
  usePageTitle("Needs a person");
  return <PageHeading title="Needs a person">Invoices that wait for a decision will be listed here.</PageHeading>;
}
