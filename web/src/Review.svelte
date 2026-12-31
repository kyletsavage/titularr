<script>
  import { call } from "./api.js";
  import {
    addPlan,
    approvedTitles,
    describe,
    describeResult,
    droppedReason,
    keyOf,
    plural,
    tmdbUrl,
  } from "./review.js";

  let { canChange } = $props();

  let queries = $state([]);
  let name = $state("");
  let preview = $state(null);
  let choices = $state({}); // keyOf(title) -> "approve" or "reject"
  let outcome = $state(null); // what the last add did
  let busy = $state("");
  let error = $state("");
  let dialog = $state();

  const kept = $derived(
    preview?.decisions.filter((d) => d.status === "kept").map((d) => d.candidate) ?? [],
  );
  const dropped = $derived(preview?.decisions.filter((d) => d.status !== "kept") ?? []);
  const approved = $derived(preview ? approvedTitles(preview, choices) : []);
  const plan = $derived(preview ? addPlan(preview, approved) : []);
  const undecided = $derived(kept.filter((t) => !choices[keyOf(t)]).length);
  const blocked = $derived(plan.some((entry) => entry.problem));

  /** Run one action at a time, showing what it's doing and any error. */
  async function during(what, action) {
    busy = what;
    error = "";
    try {
      await action();
    } catch (e) {
      error = e.message;
    } finally {
      busy = "";
    }
  }

  during("Loading the saved queries…", async () => {
    queries = await call("GET", "/queries");
    name = queries[0]?.name ?? "";
  });

  const queryPath = (query) => `/queries/${encodeURIComponent(query)}`;

  async function load() {
    preview = null;
    choices = {};
    preview = await call("GET", `${queryPath(name)}/preview`);
  }

  function search(event) {
    event.preventDefault();
    outcome = null;
    during("Searching TMDB…", load);
  }

  function choose(title, choice) {
    const key = keyOf(title);
    choices[key] = choices[key] === choice ? undefined : choice; // again to undo
  }

  function chooseAll(choice) {
    for (const title of kept) choices[keyOf(title)] = choice;
  }

  const neverShow = (title) =>
    during("Saving…", async () => {
      const id = keyOf(title);
      await call("POST", "/blacklist", { ids: [id], note: describe(title) });
      const decision = preview.decisions.find((d) => keyOf(d.candidate) === id);
      decision.status = "excluded";
      decision.reasons = [`blacklist: id ${id}`];
    });

  function add() {
    dialog.close();
    const titles = approved.map(({ kind, tmdb_id }) => ({ kind, tmdb_id }));
    const names = Object.fromEntries(approved.map((t) => [keyOf(t), describe(t)]));
    during("Adding…", async () => {
      const done = await call("POST", `${queryPath(preview.query)}/add`, { titles });
      outcome = { ...done, names };
      // Settled titles leave the list; failed ones stay, still approved, to try again.
      const failed = new Set(done.results.filter((r) => r.result === "failed").map(keyOf));
      for (const { kind, tmdb_id } of titles) {
        const id = keyOf({ kind, tmdb_id });
        if (failed.has(id)) continue;
        const result = done.results.find((r) => keyOf(r) === id);
        const skipped = done.skipped.find((s) => keyOf(s) === id);
        const decision = preview.decisions.find((d) => keyOf(d.candidate) === id);
        decision.status = "handled";
        decision.reasons = [result ? describeResult(result) : skipped.reason];
      }
    });
  }
</script>

<form class="bar" onsubmit={search}>
  <label for="query">Saved query</label>
  <select id="query" bind:value={name} disabled={!!busy}>
    {#each queries as query (query.name)}<option>{query.name}</option>{/each}
  </select>
  <button class="primary" disabled={!!busy || !name}>Find titles</button>
</form>

{#if busy}<p role="status">{busy}</p>{/if}
{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if !busy && !error && !queries.length}
  <p>No saved queries yet. Add one under <code>queries:</code> in the config file.</p>
{/if}

{#if outcome}
  <section class="card" aria-label="Results">
    <h2>Results</h2>
    <ul>
      {#each outcome.results as r (keyOf(r))}
        <li class={{ error: r.result === "failed" }}>{describe(r)}: {describeResult(r)}</li>
      {/each}
      {#each outcome.skipped as s (keyOf(s))}
        <li>{outcome.names[keyOf(s)]}: skipped ({s.reason})</li>
      {/each}
    </ul>
  </section>
{/if}

{#if preview}
  {#each preview.warnings as warning}<p class="notice">{warning}</p>{/each}
  {#if preview.error}
    <p class="error" role="alert">
      The search stopped part-way, so titles may be missing: {preview.error}
    </p>
  {/if}

  <div class="heading">
    <h2>To review ({kept.length})</h2>
    {#if canChange && kept.length}
      <button onclick={() => chooseAll("approve")} disabled={!!busy}>Approve all</button>
      <button onclick={() => chooseAll(undefined)} disabled={!!busy}>Clear choices</button>
    {/if}
  </div>
  {#if !kept.length}<p>Nothing to add from this query.</p>{/if}
  <ul class="titles">
    {#each kept as title (keyOf(title))}
      <li class={choices[keyOf(title)]}>
        <div class="what">
          <a href={tmdbUrl(title)} target="_blank" rel="noreferrer">{describe(title)}</a>
          <span class="hint">
            {title.kind} · {title.original_language ?? "?"} ·
            {title.vote_average?.toFixed(1) ?? "?"} ({title.vote_count ?? "?"} votes)
          </span>
        </div>
        {#if canChange}
          <div class="actions" role="group" aria-label={describe(title)}>
            <button
              class="approve"
              aria-pressed={choices[keyOf(title)] === "approve"}
              disabled={!!busy}
              onclick={() => choose(title, "approve")}>Approve</button
            >
            <button
              class="reject"
              aria-pressed={choices[keyOf(title)] === "reject"}
              disabled={!!busy}
              onclick={() => choose(title, "reject")}>Reject</button
            >
            <button
              class="quiet"
              title="Add to the blacklist, so no query ever finds it again"
              disabled={!!busy}
              onclick={() => neverShow(title)}>Never show again</button
            >
          </div>
        {/if}
      </li>
    {/each}
  </ul>

  {#if dropped.length}
    <details>
      <summary>Left out ({dropped.length})</summary>
      <ul class="titles">
        {#each dropped as decision (keyOf(decision.candidate))}
          <li>
            <a href={tmdbUrl(decision.candidate)} target="_blank" rel="noreferrer"
              >{describe(decision.candidate)}</a
            >
            <span class="hint">
              {decision.status === "handled" ? decision.reasons[0] : droppedReason(decision)}
            </span>
          </li>
        {/each}
      </ul>
    </details>
  {/if}

  {#if canChange && kept.length}
    <div class="footer">
      <span>{approved.length} approved, {undecided} undecided</span>
      <button
        class="primary"
        disabled={!!busy || !approved.length}
        onclick={() => dialog.showModal()}>Add approved…</button
      >
    </div>
  {/if}
{/if}

<dialog bind:this={dialog} aria-labelledby="confirm-title">
  <h2 id="confirm-title">Add these titles?</h2>
  {#each plan as entry (entry.kind)}
    <h3>{plural(entry.count, entry.kind)} to {entry.app}</h3>
    {#if entry.problem}
      <p class="error">Can't add: {entry.problem}</p>
    {:else}
      <dl>
        <dt>Quality profile</dt>
        <dd>{entry.quality_profile}</dd>
        <dt>Root folder</dt>
        <dd>{entry.root_folder}</dd>
        <dt>Tags</dt>
        <dd>{entry.tags.join(", ") || "none"}</dd>
        <dt>Search now</dt>
        <dd>{entry.search_on_add ? "yes, downloads can start right away" : "no"}</dd>
      </dl>
    {/if}
  {/each}
  <div class="actions">
    <button onclick={() => dialog.close()}>Cancel</button>
    <button class="primary" disabled={blocked} onclick={add}>Add {approved.length}</button>
  </div>
</dialog>
