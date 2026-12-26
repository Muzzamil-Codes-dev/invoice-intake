import PageHeading from "../components/PageHeading.jsx";
import { usePageTitle } from "../lib/usePageTitle.js";

export default function DocumentPage({ id }) {
  usePageTitle("One document");
  return <PageHeading title="One document" viewKey={id}>The original and its fields will be shown here.</PageHeading>;
}
