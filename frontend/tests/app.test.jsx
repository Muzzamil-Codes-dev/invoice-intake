import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import App from "../src/App.jsx";
import LeaveDialog from "../src/components/LeaveDialog.jsx";
import { navigate, useLeaveGuard, useUrl } from "../src/router.jsx";
import { connectMockApi, openPage } from "./helpers.js";

function openApp(path, options) {
  const server = connectMockApi(options);
  openPage(path);
  render(<App />);
  return server;
}

const heading = () => screen.getByRole("heading", { level: 1 }).textContent;

describe("the shell", () => {
  it("goes between the pages, marks the current one and names the tab", async () => {
    openApp("/", { empty: false });
    const user = userEvent.setup();
    const person = await screen.findByRole("link", { name: "Needs a person (8 waiting)" });
    await user.click(person);
    expect(heading()).toBe("Needs a person");
    expect(person.getAttribute("aria-current")).toBe("page");
    expect(document.title).toBe("Needs a person | Invoice intake");
    await user.click(screen.getByRole("link", { name: "How it is going" }));
    expect(heading()).toBe("How it is going");
    await user.click(screen.getByRole("link", { name: /^Invoice intake/ }));
    expect(heading()).toBe("Drop your invoices here");
  });

  it("has a friendly page for a wrong address", () => {
    openApp("/nowhere");
    expect(heading()).toBe("There is no page here");
    expect(screen.getByRole("link", { name: "Go to Drop files" })).toBeTruthy();
  });

  it("switches the theme and remembers it", async () => {
    openApp("/");
    await userEvent.click(screen.getByRole("button", { name: "Use the dark theme" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("invoice-intake-theme")).toBe("dark");
    await userEvent.click(screen.getByRole("button", { name: "Use the light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});

describe("leaving with unsaved changes", () => {
  function Page({ isDirty }) {
    useLeaveGuard(isDirty);
    return (
      <>
        <p>{useUrl().pathname}</p>
        <LeaveDialog />
      </>
    );
  }
  afterEach(() => openPage("/"));

  it("asks first, stays or leaves", async () => {
    openPage("/documents/1");
    render(<Page isDirty />);
    act(() => navigate("/person"));
    await userEvent.click(screen.getByRole("button", { name: "Stay here" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("/documents/1")).toBeTruthy();

    act(() => navigate("/person"));
    await userEvent.click(screen.getByRole("button", { name: "Leave" }));
    expect(await screen.findByText("/person")).toBeTruthy();
  });

  it("holds the browser's Back button too", async () => {
    openPage("/progress");
    openPage("/documents/1");
    render(<Page isDirty />);
    act(() => window.history.back());
    await screen.findByRole("dialog");
    await waitFor(() => expect(window.location.pathname).toBe("/documents/1"));
    expect(screen.getByText("/documents/1")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Leave" }));
    expect(await screen.findByText("/progress")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("does not ask when nothing was changed", () => {
    openPage("/documents/1");
    render(<Page isDirty={false} />);
    act(() => navigate("/person"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("/person")).toBeTruthy();
  });
});
