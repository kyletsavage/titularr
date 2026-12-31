// Calls to Titularr's HTTP API. The key is kept for this browser tab only.

const STORAGE_KEY = "titularr-api-key";

export const savedKey = () => sessionStorage.getItem(STORAGE_KEY) ?? "";
export const saveKey = (key) => sessionStorage.setItem(STORAGE_KEY, key);
export const forgetKey = () => sessionStorage.removeItem(STORAGE_KEY);

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** Call an API route; returns its JSON, or throws ApiError with the server's reason. */
export async function call(method, path, body) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: {
        "X-Api-Key": savedKey(),
        ...(body && { "Content-Type": "application/json" }),
      },
      body: body && JSON.stringify(body),
    });
  } catch (error) {
    // A header can't hold every character, so fetch also refuses some mistyped keys.
    throw new ApiError(`Can't reach Titularr: ${error.message}`, 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : `HTTP ${response.status}`;
    throw new ApiError(detail, response.status);
  }
  return data;
}
