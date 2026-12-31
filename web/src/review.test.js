import { expect, test } from "vitest";
import { addPlan, approvedTitles, describeResult, droppedReason } from "./review.js";

const title = (tmdb_id, kind = "movie") => ({ kind, tmdb_id, title: `T${tmdb_id}`, year: 2000 });
const preview = {
  decisions: [
    { candidate: title(1), status: "kept", reasons: [] },
    { candidate: title(2), status: "kept", reasons: [] },
    { candidate: title(3), status: "filtered", reasons: ["a", "b"] },
    { candidate: title(1, "series"), status: "kept", reasons: [] },
  ],
  adding: [
    { kind: "movie", problem: null, tags: ["english"] },
    { kind: "series", problem: "adding needs a sonarr section", tags: [] },
  ],
};

test("only kept titles that were approved are added", () => {
  const choices = { "movie:1": "approve", "movie:2": "reject", "movie:3": "approve" };
  expect(approvedTitles(preview, choices)).toEqual([title(1)]);
  expect(approvedTitles(preview, {})).toEqual([]);
});

test("the plan names only the apps that get titles, with their tags and problems", () => {
  expect(addPlan(preview, [title(1), title(2)])).toMatchObject([
    { app: "Radarr", count: 2, tags: ["english"] },
  ]);
  expect(addPlan(preview, [title(1, "series")])).toMatchObject([
    { app: "Sonarr", count: 1, problem: "adding needs a sonarr section" },
  ]);
});

test("reasons and results read like the command line's", () => {
  expect(droppedReason(preview.decisions[2])).toBe("filtered: a; b");
  expect(droppedReason({ status: "in_library", reasons: [] })).toBe("in library");
  expect(describeResult({ kind: "series", result: "not_found" })).toBe("not found in Sonarr");
  expect(describeResult({ kind: "movie", result: "failed", error: "HTTP 500" })).toBe(
    "failed: HTTP 500",
  );
});
