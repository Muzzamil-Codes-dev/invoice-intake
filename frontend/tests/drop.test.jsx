import { act, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import App from "../src/App.jsx";
import { EXAMPLES } from "../src/examples.js";
import { MAX_BYTES } from "../src/lib/uploads.js";
import { connectMockApi, harbourFile, openPage } from "./helpers.js";

const tray = (name) => within(screen.getByRole("region", { name: new RegExp(`^${name}`) }));
const uploads = ({ calls }) => calls.filter(({ method, url }) => method === "POST" && url.startsWith("/api/files?"));
const announced = () => document.getElementById("announcer").textContent;

function dropFiles(files) {
  const event = createEvent.drop(screen.getByText("Drop invoices here"));
  Object.defineProperty(event, "dataTransfer", { value: { files, types: ["Files"], items: [] } });
  fireEvent(screen.getByText("Drop invoices here"), event);
  return event;
}

async function openDrop(options) {
  const server = connectMockApi(options);
  openPage("/");
  render(<App />);
  await screen.findByRole("option", { name: "Harbour Line Haulage" });
  return { server, user: userEvent.setup() };
}

const chooseCarrier = (user, name = "Harbour Line Haulage") =>
  user.selectOptions(screen.getByLabelText("Which carrier are they from?"), name);

describe("dropping files", () => {
  it("shows results for the first and third when the second fails", async () => {
    const { server, user } = await openDrop();
    server.answer = ({ url }) =>
      url.includes("two.csv") && new Response('{"error": "Something broke here."}', { status: 500 });
    await chooseCarrier(user);
    const event = dropFiles([
      harbourFile("one.csv"),
      harbourFile("two.csv"),
      harbourFile("three.csv", { number: "HL-3", shipment: "NF-1" }),
    ]);

    expect(event.defaultPrevented).toBe(true);
    expect(await tray("Needs a person").findByText("HL-3")).toBeTruthy();
    expect(tray("Loaded").getByText("HL-1")).toBeTruthy();
    expect(tray("Needs a person").getByText("We have no shipment NF-1, which is on line 1.")).toBeTruthy();
    const problem = screen.getByRole("alert");
    expect(within(problem).getByText("two.csv")).toBeTruthy();
    expect(within(problem).getByText("Something broke here.")).toBeTruthy();
    await waitFor(() =>
      expect(announced()).toBe(
        "Finished 3 files. 1 needs a person, 1 loaded. 1 file could not be sent.",
      ),
    );

    server.answer = null;
    await user.click(within(problem).getByRole("button", { name: "Try again" }));
    // The same invoice as the first one.
    expect(await tray("Duplicate").findByText("HL-1")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("sends one at a time", async () => {
    const { server, user } = await openDrop();
    let open = 0;
    let most = 0;
    server.answer = async ({ url }) => {
      if (!url.startsWith("/api/files?")) return;
      open += 1;
      most = Math.max(most, open);
      await new Promise((resolve) => setTimeout(resolve, 5));
      open -= 1;
    };
    await chooseCarrier(user);
    dropFiles([harbourFile("one.csv"), harbourFile("two.csv")]);
    dropFiles([harbourFile("three.csv")]);
    await waitFor(() => expect(uploads(server)).toHaveLength(3));
    await waitFor(() => expect(announced()).toMatch(/^Finished 3 files/));
    expect(most).toBe(1);
  });

  it("asks for a carrier and keeps the files", async () => {
    const { server, user } = await openDrop();
    dropFiles([harbourFile("one.csv"), harbourFile("two.csv", { number: "HL-2", shipment: "NF-20002" })]);

    const select = screen.getByLabelText("Which carrier are they from?");
    await waitFor(() => expect(document.activeElement).toBe(select));
    expect(screen.getByRole("alert").textContent).toBe(
      "Choose the carrier first. We kept your 2 files.",
    );
    expect(uploads(server)).toHaveLength(0);

    await chooseCarrier(user);
    // Moving through the list with the arrow keys must not send anything yet.
    expect(uploads(server)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Send 2 files from Harbour Line Haulage" }));
    await waitFor(() => expect(uploads(server)).toHaveLength(2));
    expect(uploads(server)[0].url).toBe("/api/files?carrier=harbour-line&name=one.csv");
  });

  it("works with only a keyboard", async () => {
    const { user } = await openDrop();
    const tabTo = async (element) => {
      for (let i = 0; i < 20 && document.activeElement !== element; i += 1) await user.tab();
      expect(document.activeElement).toBe(element);
    };
    const chooser = screen.getByLabelText("Choose files");
    await tabTo(chooser);
    await user.upload(chooser, harbourFile("one.csv", { shipment: "NF-1" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByLabelText("Which carrier are they from?")),
    );
    await chooseCarrier(user);
    await tabTo(screen.getByRole("button", { name: /^Send 1 file/ }));
    await user.keyboard("{Enter}");

    const link = await screen.findByRole("link", { name: "Look at HL-1" });
    await tabTo(link);
    await user.keyboard("{Enter}");
    expect(window.location.pathname).toMatch(/^\/documents\/\d+$/);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });

  it("refuses a file over 5 MB and sends the others", async () => {
    const { server, user } = await openDrop();
    await chooseCarrier(user);
    const big = harbourFile("big.csv");
    Object.defineProperty(big, "size", { value: MAX_BYTES + 1 });
    dropFiles([big, harbourFile("one.csv")]);

    expect(await tray("Loaded").findByText("HL-1")).toBeTruthy();
    const problem = screen.getByRole("alert");
    expect(problem.textContent).toMatch(/big\.csv.*over 5 MB/);
    expect(within(problem).queryByRole("button", { name: "Try again" })).toBeNull();
    expect(uploads(server)).toHaveLength(1);
    await user.click(within(problem).getByRole("button", { name: "Clear" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says so when the server goes away, and tries again", async () => {
    const { server, user } = await openDrop();
    await chooseCarrier(user);
    server.isOff = true;
    dropFiles([harbourFile("one.csv")]);
    const problem = await screen.findByRole("alert");
    expect(problem.textContent).toMatch(/The server is not answering/);

    server.isOff = false;
    await user.click(within(problem).getByRole("button", { name: "Try again" }));
    expect(await tray("Loaded").findByText("HL-1")).toBeTruthy();
  });
});

it("offers to try again when the server is off from the start", async () => {
  const server = connectMockApi();
  server.isOff = true;
  openPage("/");
  render(<App />);
  const problem = await screen.findByRole("alert");
  expect(problem.textContent).toMatch(/The server is not answering/);
  server.isOff = false;
  await userEvent.click(within(problem).getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("option", { name: "Harbour Line Haulage" })).toBeTruthy();
});

describe("results", () => {
  it("sends each example with one click", async () => {
    const { user } = await openDrop();
    for (const { title } of EXAMPLES) await user.click(screen.getByRole("button", { name: new RegExp(title) }));

    expect(await tray("Needs a person").findByRole("link", { name: "Look at 16-prairie-haul.csv" })).toBeTruthy();
    expect(tray("Loaded").getByText("HL-01429")).toBeTruthy();
    expect(tray("Needs a person").getByText(/bank details are not the ones/)).toBeTruthy();
    expect(tray("Loaded").getByRole("heading").textContent).toBe("Loaded3");
    expect(tray("Needs a person").getByRole("heading").textContent).toBe("Needs a person6");
  });

  it("says which carrier each example is from as the labels do", async () => {
    const { readFileSync } = await import("node:fs");
    for (const { file, carrier } of EXAMPLES) {
      const folder = `../evaluation/${file.endsWith(".csv") ? "data" : "documents"}`;
      const labels = JSON.parse(readFileSync(`${folder}/labels.json`, "utf8"));
      expect(labels.files.find((label) => label.file === file).carrier_id).toBe(carrier.id);
      expect(readFileSync(`public/examples/${file}`).equals(readFileSync(`${folder}/${file}`))).toBe(true);
    }
  });

  it("keeps the results, and moves one that was decided meanwhile", async () => {
    const { server, user } = await openDrop();
    await chooseCarrier(user);
    dropFiles([harbourFile("one.csv", { shipment: "NF-1" })]);
    await user.click(await screen.findByRole("link", { name: "Look at HL-1" }));
    const id = window.location.pathname.split("/").at(-1);
    server.ask("POST", `/documents/${id}/reject`, { note: "Not ours" });

    act(() => openPage("/"));
    expect(await tray("Rejected").findByText("HL-1")).toBeTruthy();
    expect(tray("Needs a person").queryByText("HL-1")).toBeNull();
  });
});
