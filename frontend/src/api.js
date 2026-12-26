const TIMEOUT_MS = 20_000;
const UPLOAD_TIMEOUT_MS = 120_000;

export const SERVER_OFF = "The server is not answering. Check that it is running, then try again.";

const PLAIN_SENTENCES = {
  403: "The server refused this. Open the page at its usual address and try again.",
  404: "We cannot find that. It may have been moved.",
  409: "Someone changed this since you opened it. Load the page again to see how it is now.",
  413: "This file is over 5 MB.",
  422: "The server could not use what was sent.",
};

/**
 * What went wrong, with a sentence to show as `message`.
 * `status` is the HTTP status, or 0 when the server could not be reached.
 */
export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }

  /** False when sending the very same thing again cannot help. */
  get mayRetry() {
    return this.status === 0 || this.status >= 500;
  }
}

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

async function request(path, { method = "GET", json, bytes, signal, timeout = TIMEOUT_MS } = {}) {
  const limit = AbortSignal.timeout(timeout);
  const headers = { Accept: "application/json" };
  if (json) headers["Content-Type"] = "application/json";
  if (bytes) headers["Content-Type"] = "application/octet-stream";

  let response;
  let data;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      body: json ? JSON.stringify(json) : bytes,
      signal: signal ? AbortSignal.any([signal, limit]) : limit,
    });
    data = await readJson(response);
  } catch {
    // The caller gave up on this one, so there is nothing to tell anyone.
    if (signal?.aborted) throw signal.reason;
    throw new ApiError(0, SERVER_OFF);
  }
  if (signal?.aborted) throw signal.reason;

  if (!response.ok && typeof data?.error === "string") throw new ApiError(response.status, data.error);
  // Our server always answers in JSON. Anything else came from something in between.
  if (data === null) throw new ApiError(0, SERVER_OFF);
  if (!response.ok) {
    const sentence = PLAIN_SENTENCES[response.status] ?? "Something went wrong on the server. Please try again.";
    throw new ApiError(response.status, sentence);
  }
  return data;
}

const post = (path, json, signal) => request(path, { method: "POST", json, signal });
const filePath = (id) => `/files/${encodeURIComponent(id)}`;
const documentPath = (id) => `/documents/${encodeURIComponent(id)}`;

/** `{carriers: [{id, name, layout_id}]}`, `layout_id` being null without a saved layout */
export const getCarriers = (signal) => request("/carriers", { signal });

/** `bytes` is the file as an ArrayBuffer. Returns `{file_id, documents}`. */
export const sendFile = ({ carrierId, name, bytes }) =>
  request(`/files?${new URLSearchParams({ carrier: carrierId, name })}`, {
    method: "POST",
    bytes,
    timeout: UPLOAD_TIMEOUT_MS,
  });

/** The address of the file exactly as it came, for a plain download link. */
export const originalUrl = (fileId) => `/api${filePath(fileId)}/original`;

/** `{attempt, carrier_id, has_layout, header, sample_rows, map, unsure}` */
export function getLayout(fileId, { delimiter, encoding } = {}, signal) {
  const query = new URLSearchParams();
  if (delimiter) query.set("delimiter", delimiter);
  if (encoding) query.set("encoding", encoding);
  return request(`${filePath(fileId)}/layout${query.size ? `?${query}` : ""}`, { signal });
}

/** `{count, documents: [{line_count, values, problems}]}`, the first three. Saves nothing. */
export const previewLayout = (fileId, map, signal) =>
  post(`${filePath(fileId)}/layout/preview`, { map }, signal);

/**
 * `map` is null to use the carrier's saved one. A new map names the `layout_id` it `replaces`, and
 * needs `noBankDetails` when it has no column for them. Returns the same as `sendFile`.
 */
export const readAgain = (fileId, { attempt, carrierId, map = null, replaces = null, noBankDetails = false }) =>
  post(`${filePath(fileId)}/read-again`, {
    attempt,
    carrier_id: carrierId,
    map,
    replaces,
    no_bank_details: noBankDetails,
  });

/** `{documents}`, everything waiting for a person, oldest first. */
export const listDocuments = (signal) => request("/documents", { signal });

export const getDocument = (id, signal) => request(documentPath(id), { signal });

/** `corrections` is `{field: text}`. Returns `{values, reasons, duplicate}`. Saves nothing. */
export const checkDocument = (id, corrections, signal) =>
  post(`${documentPath(id)}/check`, { corrections }, signal);

/**
 * `accepted` takes reasons just as `checkDocument` returned them.
 * Returns `{saved: true, document}` or `{saved: false, reasons}`.
 */
export const loadDocument = (id, { corrections = {}, accepted = [], note = "" }) =>
  post(`${documentPath(id)}/load`, {
    corrections,
    accepted: accepted.map(({ code, field, message }) => ({ code, field, message })),
    note,
  });

/**
 * Run a load or a reject. When its answer gets lost, look at the document before saying anything:
 * the server may have done it. Returns `{answer}`, or `{decided}` with the document. An error
 * with `isUnknown` means that nobody can tell yet.
 */
export async function withLostAnswer(id, decide) {
  try {
    return { answer: await decide() };
  } catch (error) {
    if (!error.mayRetry) throw error;
    let document;
    try {
      document = await getDocument(id);
    } catch {
      error.isUnknown = true;
      throw error;
    }
    if (document.outcome === "needs_person") throw error;
    return { decided: document };
  }
}

/** Returns the document. The note is required. */
export const rejectDocument = (id, { note }) => post(`${documentPath(id)}/reject`, { note });

export const getProgress = (signal) => request("/progress", { signal });
