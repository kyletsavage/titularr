// What the review page works out from a preview, kept apart from the page for testing.

export const KINDS = {
  movie: { one: "movie", many: "movies", app: "Radarr", tmdb: "movie" },
  series: { one: "series", many: "series", app: "Sonarr", tmdb: "tv" },
};

export const keyOf = (title) => `${title.kind}:${title.tmdb_id}`;

export const plural = (n, kind) => `${n} ${n === 1 ? KINDS[kind].one : KINDS[kind].many}`;

export const describe = (title) => `${title.title} (${title.year ?? "?"})`;

export const tmdbUrl = (title) =>
  `https://www.themoviedb.org/${KINDS[title.kind].tmdb}/${title.tmdb_id}`;

/** Why a title was dropped, in the CLI's words. */
export function droppedReason({ status, reasons }) {
  if (status === "no_match") return "no match";
  if (status === "in_library") return "in library";
  return `${status}: ${reasons.join("; ")}`;
}

/** The kept titles whose choice is "approve". `choices` maps keyOf(title) to a choice. */
export const approvedTitles = (preview, choices) =>
  preview.decisions
    .filter((d) => d.status === "kept" && choices[keyOf(d.candidate)] === "approve")
    .map((d) => d.candidate);

/**
 * What adding `titles` would do, one entry per app: how many go where, with which
 * settings. Tags change what the apps grab, so they're always named.
 */
export function addPlan(preview, titles) {
  return preview.adding
    .map((settings) => ({
      ...settings,
      app: KINDS[settings.kind].app,
      count: titles.filter((t) => t.kind === settings.kind).length,
    }))
    .filter((entry) => entry.count > 0);
}

/** What one title's result means, for people. */
export function describeResult({ kind, result, error }) {
  const { app } = KINDS[kind];
  if (result === "added") return `added to ${app}`;
  if (result === "exists") return `already in ${app}`;
  if (result === "not_found") return `not found in ${app}`;
  return `failed: ${error}`;
}
