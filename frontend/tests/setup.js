import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { resetUploads } from "../src/lib/uploads.js";

window.scrollTo = () => {};
window.matchMedia = () => ({ matches: false });

afterEach(() => {
  cleanup();
  resetUploads();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
