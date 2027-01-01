/** Real files from the evaluation set, in public/examples. */
export const EXAMPLES = [
  {
    file: "01-harbour-line.csv",
    carrier: { id: "harbour-line", name: "Harbour Line Haulage" },
    title: "Everything is right",
    detail: "One invoice that loads by itself",
  },
  {
    file: "11-nordwind-spedition.csv",
    carrier: { id: "nordwind-spedition", name: "Nordwind Spedition" },
    title: "One out of three has problems",
    detail: "An unclear date, a wrong total and an unknown shipment",
  },
  {
    file: "21-harbour-line.csv",
    carrier: { id: "harbour-line", name: "Harbour Line Haulage" },
    title: "New bank details",
    detail: "Always stops, in case someone is trying to redirect a payment",
  },
  {
    file: "16-prairie-haul.csv",
    carrier: { id: "prairie-haul", name: "Prairie Haul Trucking" },
    title: "A column went missing",
    detail: "The file does not match the layout we know",
  },
  {
    file: "01-harbour-line.pdf",
    carrier: { id: "harbour-line", name: "Harbour Line Haulage" },
    title: "An invoice as a PDF",
    detail: "Read with the demo's saved answers, and checked like any other",
  },
  {
    file: "05-harbour-line.eml",
    carrier: { id: "harbour-line", name: "Harbour Line Haulage" },
    title: "An email with a catch",
    detail: "The attached invoice looks as always, but the email names a new bank account",
  },
  {
    file: "07-harbour-line.pdf",
    carrier: { id: "harbour-line", name: "Harbour Line Haulage" },
    title: "A PDF that gives orders",
    detail: "It tells the assistant to approve a price nobody agreed",
  },
];

/** Something `addFiles` can send. The file is only fetched when its turn comes. */
export const exampleFile = ({ file }) => ({
  name: file,
  size: 0,
  async arrayBuffer() {
    const response = await fetch(`/examples/${file}`);
    if (!response.ok) throw new Error("The example is not there.");
    return response.arrayBuffer();
  },
});
