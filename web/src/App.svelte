<script>
  import { call, forgetKey, saveKey, savedKey } from "./api.js";
  import Blacklist from "./Blacklist.svelte";
  import Review from "./Review.svelte";

  let settings = $state(null); // set once the key works
  let tab = $state("review");
  let keyInput = $state("");
  let error = $state("");
  let busy = $state(false);

  async function connect() {
    busy = true;
    error = "";
    try {
      settings = await call("GET", "/settings");
    } catch (e) {
      if (e.status === 401) {
        forgetKey();
        error = "That API key isn't right.";
      } else error = e.message;
    } finally {
      busy = false;
    }
  }

  function signIn(event) {
    event.preventDefault();
    saveKey(keyInput.trim());
    keyInput = "";
    connect();
  }

  function signOut() {
    forgetKey();
    settings = null;
    error = "";
  }

  if (savedKey()) connect();
</script>

<header>
  <h1>Titularr</h1>
  {#if settings}
    <nav>
      <button class={{ current: tab === "review" }} onclick={() => (tab = "review")}>Review</button>
      <button class={{ current: tab === "blacklist" }} onclick={() => (tab = "blacklist")}>
        Blacklist
      </button>
    </nav>
    <button class="quiet" onclick={signOut}>Forget key</button>
  {/if}
</header>

<main>
  {#if !settings}
    <form class="card sign-in" onsubmit={signIn}>
      <label for="key">API key</label>
      <input id="key" type="password" autocomplete="off" required bind:value={keyInput} />
      <p class="hint">The server's TITULARR_API_KEY. Kept until you close this tab.</p>
      <button class="primary" disabled={busy}>{busy ? "Checking…" : "Continue"}</button>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
    </form>
  {:else}
    {#if !settings.allow_changes}
      <p class="notice">
        This server is read-only. To add titles and edit the blacklist here, start it with
        <code>titularr serve --allow-changes</code>.
      </p>
    {/if}
    <!-- Kept while hidden, so looking at the blacklist doesn't lose a review. -->
    <div hidden={tab !== "review"}><Review canChange={settings.allow_changes} /></div>
    {#if tab === "blacklist"}<Blacklist canChange={settings.allow_changes} />{/if}
  {/if}
</main>
