<script>
  import { call } from "./api.js";

  let { canChange } = $props();

  const TYPES = {
    titles: { label: "Title contains", hint: "e.g. sing-along" },
    ids: { label: "TMDB ID", hint: "movie:1399 or series:1399" },
    regexes: { label: "Regex", hint: "e.g. ^the " },
  };
  const TYPE_NAMES = { title: "title contains", id: "TMDB ID", regex: "regex" };

  let rules = $state([]);
  let loaded = $state(false);
  let type = $state("titles");
  let value = $state("");
  let note = $state("");
  let message = $state("");
  let error = $state("");
  let busy = $state(false);

  async function during(action) {
    busy = true;
    error = message = "";
    try {
      await action();
    } catch (e) {
      error = e.message;
    } finally {
      busy = false;
    }
  }

  async function load() {
    rules = await call("GET", "/blacklist");
    loaded = true;
  }
  during(load);

  function add(event) {
    event.preventDefault();
    during(async () => {
      const done = await call("POST", "/blacklist", { [type]: [value], note: note.trim() || null });
      if (done.existing.length) message = "That rule was already there.";
      value = note = "";
      await load();
    });
  }

  const remove = (rule) =>
    during(async () => {
      await call("DELETE", `/blacklist/${rule.id}`);
      await load();
    });
</script>

<h2>Blacklist</h2>
<p class="hint">No query ever keeps titles that match these. Titles already added stay.</p>

{#if canChange}
  <form class="bar" onsubmit={add}>
    <select aria-label="Rule type" bind:value={type}>
      {#each Object.entries(TYPES) as [key, { label }] (key)}
        <option value={key}>{label}</option>
      {/each}
    </select>
    <input aria-label="Rule" placeholder={TYPES[type].hint} required bind:value />
    <input aria-label="Note" placeholder="Note (optional)" bind:value={note} />
    <button class="primary" disabled={busy}>Add rule</button>
  </form>
{/if}
{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if message}<p role="status">{message}</p>{/if}

{#if loaded && !rules.length}<p>The blacklist is empty.</p>{/if}
<ul class="titles">
  {#each rules as rule (rule.id)}
    <li>
      <div class="what">
        <span><span class="hint">{TYPE_NAMES[rule.type]}</span> <code>{rule.value}</code></span>
        {#if rule.note}<span class="hint">{rule.note}</span>{/if}
      </div>
      {#if canChange}
        <button disabled={busy} aria-label="Remove {rule.value}" onclick={() => remove(rule)}>
          Remove
        </button>
      {/if}
    </li>
  {/each}
</ul>
