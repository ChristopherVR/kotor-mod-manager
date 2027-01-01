import { test, expect, type Page } from "@playwright/test";

const mods = Array.from({ length: 60 }, (_, i) => ({
  install_order: i + 1, file_id: String(i + 100), slug: "sample-mod",
  name: i === 0 ? "Community Patch" : `Graphics mod ${i}`,
  url: "https://example.test/mod.zip", game: "KOTOR1", section: "", category: "Graphics",
  note: "Install the TPC version.", instructions: "Install the TPC version.",
  option_hint: "", install_method_hint: "loose", build_key: "k1_full",
  source_host: "deadlystream", auto_downloadable: true,
}));

async function mockBackend(page: Page) {
  let settings = { language: "en", download_dir: "C:\\Downloads", nexus_api_key: "", seven_zip_path: "" };
  await page.route("http://127.0.0.1:8756/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/extractor/status") {
      await route.fulfill({ json: { seven_zip_path: settings.seven_zip_path || null } });
      return;
    }
    if (path === "/api/settings") {
      if (route.request().method() === "POST") {
        settings = route.request().postDataJSON();
        await route.fulfill({ json: { ok: true } });
      } else {
        await route.fulfill({ json: settings });
      }
      return;
    }
    const responses: Record<string, unknown> = {
      "/api/status": { version: "0.16.18", logged_in: true, pipeline_running: false },
      "/api/settings": { language: "en", download_dir: "C:\\Downloads", nexus_api_key: "" },
      "/api/builds": { builds: [{ key: "k1_full", label: "KOTOR 1 - Full Build", game: "KOTOR1" }] },
      "/api/credentials": { username: "Test player" },
      "/api/profiles": { profiles: [{ id: "KOTOR1", name: "KOTOR 1", game: "KOTOR1" }], active: "KOTOR1" },
      "/api/library": { mods: [] }, "/api/conflicts": { conflicts: [] },
      "/api/cache": { count: 0, entries: [], total_bytes: 0, in_use_bytes: 0 },
      "/api/mod/info": { description: "Community mod.", images: [] },
      "/api/source-site": { url: "https://kotor.neocities.org", username: "", has_password: false },
    };
    await route.fulfill({ json: path.endsWith("/load") ? { ok: true, mods } : responses[path] ?? {} });
  });
}

test.beforeEach(async ({ page }) => {
  await mockBackend(page);
  await page.goto("/");
  await expect(page.getByRole("checkbox", { name: "Community Patch", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Install 60 mods", exact: true })).toBeVisible();
});

test("navigation preserves build search and selection", async ({ page }) => {
  await page.getByRole("checkbox", { name: "Community Patch", exact: true }).click();
  await page.getByRole("textbox", { name: "Search mods…" }).fill("Community");
  await page.getByRole("button", { name: "Installed mods", exact: true }).click();
  await page.getByRole("button", { name: "Builds", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Search mods…" })).toHaveValue("Community");
  await expect(page.getByRole("checkbox", { name: "Community Patch", exact: true })).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Install 59 mods", exact: true })).toBeVisible();
});

test("Space toggles a checkbox without opening mod details", async ({ page }) => {
  const checkbox = page.getByRole("checkbox", { name: "Community Patch", exact: true });
  await checkbox.focus();
  await page.keyboard.press("Space");
  await expect(checkbox).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Close", exact: true })).toHaveCount(0);
});

test("navigation preserves mod-list scroll position", async ({ page }) => {
  const list = page.locator("div.overflow-auto").filter({ has: page.getByRole("checkbox", { name: "Community Patch", exact: true }) });
  await list.evaluate(el => { el.scrollTop = 500; });
  const before = await list.evaluate(el => el.scrollTop);
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Builds", exact: true }).click();
  expect(await list.evaluate(el => el.scrollTop)).toBe(before);
});

test("settings tabs preserve unsaved changes", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("textbox", { name: "Download folder", exact: true }).fill("D:\\My mods");
  await page.getByRole("button", { name: "Account", exact: true }).click();
  await page.getByRole("button", { name: "General", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Download folder", exact: true })).toHaveValue("D:\\My mods");
});

test("browser back follows the visible screen", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Mod builds", exact: true })).toBeVisible();
});

test("saving General keeps credentials saved in Account", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("textbox", { name: "Download folder", exact: true }).fill("D:\\My mods");
  await page.getByRole("button", { name: "Account", exact: true }).click();
  await page.locator("#nexuskey").fill("test-api-key");
  const accountSave = page.waitForResponse(r => r.url().endsWith("/api/settings") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Save API key", exact: true }).click();
  await accountSave;
  await page.getByRole("button", { name: "General", exact: true }).click();
  const generalSave = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  expect((await generalSave).postDataJSON()).toMatchObject({
    nexus_api_key: "test-api-key", download_dir: "D:\\My mods",
  });
});

test("saving General keeps the screen size, however it was typed", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const size = page.getByLabel("Screen size for widescreen mods", { exact: true });
  const save = page.getByRole("button", { name: "Save", exact: true });
  await size.fill("big");
  await expect(save).toBeDisabled();
  await expect(page.getByText("Write the size as width x height", { exact: false })).toBeVisible();
  await size.fill("1280 * 800");
  const saved = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await save.click();
  expect((await saved).postDataJSON()).toMatchObject({ preferred_resolution: "1280x800" });
  await page.reload();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(size).toHaveValue("1280x800");
});

test("General editing waits for saved settings to load", async ({ page }) => {
  let releaseSettings!: () => void;
  const settingsReady = new Promise<void>(resolve => { releaseSettings = resolve; });
  await page.route("http://127.0.0.1:8756/api/settings", async route => {
    if (route.request().method() === "GET") await settingsReady;
    await route.fallback();
  });
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const folder = page.getByRole("textbox", { name: "Download folder", exact: true });
  const save = page.getByRole("button", { name: "Save", exact: true });
  try {
    await expect(folder).toBeDisabled();
    await expect(folder.locator("..").getByRole("button")).toBeDisabled();
    await expect(page.getByPlaceholder("1920x1080", { exact: true })).toBeDisabled();
    await expect(save).toBeDisabled();
  } finally {
    releaseSettings();
  }
  await expect(folder).toBeEnabled();
  await expect(folder).toHaveValue("C:\\Downloads");
  await folder.fill("D:\\My mods");
  await page.getByRole("button", { name: "Account", exact: true }).click();
  await page.locator("#nexuskey").fill("test-api-key");
  const accountSaved = page.waitForResponse(r => r.url().endsWith("/api/settings") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Save API key", exact: true }).click();
  await accountSaved;
  await page.getByRole("button", { name: "General", exact: true }).click();
  await expect(folder).toHaveValue("D:\\My mods");
  const saved = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await save.click();
  expect((await saved).postDataJSON()).toMatchObject({
    download_dir: "D:\\My mods", nexus_api_key: "test-api-key",
  });
});

test("Nexus key editing waits for saved settings to load", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  let releaseSettings!: () => void;
  const settingsReady = new Promise<void>(resolve => { releaseSettings = resolve; });
  await page.route("http://127.0.0.1:8756/api/settings", async route => {
    await settingsReady;
    await route.fallback();
  });
  await page.getByRole("button", { name: "Account", exact: true }).click();
  const key = page.locator("#nexuskey");
  const save = page.getByRole("button", { name: "Save API key", exact: true });
  await expect(key).toBeDisabled();
  await expect(save).toBeDisabled();
  releaseSettings();
  await expect(key).toBeEnabled();
  await key.fill("test-api-key");
  const saved = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await save.click();
  expect((await saved).postDataJSON()).toMatchObject({ nexus_api_key: "test-api-key" });
});

test("a late settings response cannot clear a new Nexus key", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(page.getByLabel("Download folder", { exact: true })).toBeEnabled();
  await expect(page.getByLabel("7-Zip executable (optional)", { exact: true })).toBeEnabled();

  // Strict Mode starts two loads. Hold the obsolete one until after typing.
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  const settings = "http://127.0.0.1:8756/api/settings";
  await page.route(settings, async route => {
    await delayed;
    await route.fallback();
  }, { times: 1 });
  const firstLoad = page.waitForRequest(settings);
  await page.getByRole("button", { name: "Account", exact: true }).click();
  const request = await firstLoad;
  const finished = page.waitForEvent("requestfinished", r => r === request);
  const key = page.locator("#nexuskey");
  try {
    await expect(key).toBeEnabled();
    await key.fill("new-test-key");
  } finally {
    release();
  }
  await finished;
  const saved = page.waitForRequest(r => r.url() === settings && r.method() === "POST");
  await page.getByRole("button", { name: "Save API key", exact: true }).click();
  expect((await saved).postDataJSON()).toMatchObject({ nexus_api_key: "new-test-key" });
});

test("7-Zip path can be saved and cleared without overwriting other settings", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const path = page.getByLabel("7-Zip executable (optional)", { exact: true });
  await expect(path).toBeEnabled();
  await path.fill("D:\\Portable Tools\\7z.exe");
  const saved = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await page.getByRole("button", { name: "Save 7-Zip path", exact: true }).click();
  expect((await saved).postDataJSON()).toMatchObject({
    seven_zip_path: "D:\\Portable Tools\\7z.exe", download_dir: "C:\\Downloads",
  });
  await expect(page.getByRole("status")).toContainText("D:\\Portable Tools\\7z.exe");

  // Saving another General field must retain the executable override.
  await page.getByLabel("Download folder", { exact: true }).fill("D:\\Mods");
  const generalSaved = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  expect((await generalSaved).postDataJSON()).toMatchObject({ seven_zip_path: "D:\\Portable Tools\\7z.exe" });

  const cleared = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await page.getByRole("button", { name: "Clear", exact: true }).click();
  expect((await cleared).postDataJSON()).toMatchObject({ seven_zip_path: "", download_dir: "D:\\Mods" });
  await expect(path).toHaveValue("");
  await expect(page.getByRole("status")).toContainText("7-Zip was not found");
});

test("asking before adding a mod twice can be switched off", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Patcher", exact: true }).click();
  const ask = page.getByRole("switch", { name: "Ask before adding a mod twice", exact: true });
  await expect(ask).toBeChecked();
  const saved = page.waitForRequest(r => r.url().endsWith("/api/settings") && r.method() === "POST");
  await ask.click();
  expect((await saved).postDataJSON()).toMatchObject({ ask_if_installed: false, download_dir: "C:\\Downloads" });
  await expect(ask).not.toBeChecked();
});

test("mod details do not duplicate guide instructions", async ({ page }) => {
  await page.getByRole("button", { name: /1 Community Patch Pending/ }).click();
  await expect(page.getByText("Install the TPC version.", { exact: true })).toHaveCount(1);
});

test("switching appearance preserves the build and remembers the theme", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const patch = page.getByRole("checkbox", { name: "Community Patch", exact: true });
  await patch.click();
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(page.locator("html")).toHaveClass(/light/);
  await expect(patch).not.toBeChecked();
  await expect(page.getByRole("heading", { name: "Mod builds" })).toHaveCSS("animation-name", "none");
  await page.reload();
  await expect(page.getByRole("button", { name: "Switch to dark mode" })).toBeVisible();
  await expect(page.locator("html")).toHaveClass(/light/);
});

for (const [error, message] of [
  ["rejected", "Nexus did not accept this key."],
  ["connection", "Nexus could not be reached"],
  ["certificate", "A secure connection to Nexus could not be made"],
  ["bad_characters", "This key contains characters"],
  ["something_new", "Key invalid or could not be verified."],
]) {
  test(`a failed Nexus key check explains itself: ${error}`, async ({ page }) => {
    await page.route("**/api/nexus/validate**", route => route.fulfill({ json: { ok: false, error } }));
    await page.goto("/#settings");
    await page.reload();
    await page.getByRole("button", { name: "Account", exact: true }).click();
    await page.getByRole("textbox", { name: "API key", exact: true }).fill("some-key");
    await page.getByRole("button", { name: "Save API key", exact: true }).click();
    await expect(page.getByRole("alert")).toContainText(message);
  });
}

for (const [error, done] of [["rate_limited", true], ["rejected", false]] as const) {
  test(`first-run setup after a key check that was ${error}`, async ({ page }) => {
    await page.route("**/api/setup", route => route.fulfill({ json: { show: true } }));
    await page.route("**/api/games/detect", route => route.fulfill({ json: { installs: [] } }));
    await page.route("**/api/nexus/validate**", route => route.fulfill({ json: { ok: false, error } }));
    await page.reload();
    const wizard = page.getByRole("dialog");
    await wizard.getByRole("button", { name: "Get started", exact: true }).click();
    await wizard.getByRole("button", { name: "Skip for now", exact: true }).click();   // no game yet
    await wizard.getByRole("button", { name: "Next", exact: true }).click();           // DeadlyStream is signed in
    const field = page.locator("#nexuskey");
    await field.fill("some-key");
    await page.getByRole("button", { name: "Save API key", exact: true }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(wizard.getByRole("button", { name: done ? "Next" : "Skip for now", exact: true })).toBeVisible();
  });
}

// The player's own builds ---------------------------------------------------

async function mockOwnBuild(page: Page) {
  const own = {
    key: "custom_1", label: "My build", game: "KOTOR1", custom: true, url: "",
    sources: ["k1_full"], added: [], removed: ["999"], rules: { "101": { option: "Brown robes" } },
  };
  const sent: { path: string; body: any }[] = [];
  await page.route("http://127.0.0.1:8756/api/builds**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST" && !path.endsWith("/load")) {
      sent.push({ path, body: route.request().postDataJSON() });
      await route.fulfill({ json: { ok: true, build: own, name: "Extra mod", file_id: "guide:extra", rules: {} } });
      return;
    }
    if (path === "/api/builds") {
      await route.fulfill({ json: { builds: [
        { key: "k1_full", label: "KOTOR 1 - Full Build", game: "KOTOR1" },
        { key: "k1_spoilerfree", label: "KOTOR 1 - Spoiler-Free", game: "KOTOR1" },
        { key: "k2_full", label: "KOTOR 2 - Full Build", game: "KOTOR2" }, own] } });
      return;
    }
    await route.fallback();
  });
  await page.route("http://127.0.0.1:8756/api/builds/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/load")) { await route.fallback(); return; }
    sent.push({ path, body: route.request().postDataJSON() });
    await route.fulfill({ json: { ok: true, build: own, name: "Extra mod", file_id: "guide:extra", rules: {} } });
  });
  await page.reload();
  await expect(page.getByRole("checkbox", { name: "Community Patch", exact: true })).toBeVisible();
  return sent;
}

test("two official builds can be combined into a new one", async ({ page }) => {
  const sent = await mockOwnBuild(page);
  await page.getByRole("button", { name: "New build", exact: true }).click();
  const dialog = page.getByRole("dialog");
  // The build on screen is ticked already; the other game's builds are not offered.
  await expect(dialog.getByRole("checkbox", { name: "KOTOR 1 - Full Build" })).toBeChecked();
  await expect(dialog.getByRole("checkbox", { name: "KOTOR 2 - Full Build" })).toHaveCount(0);
  await dialog.getByRole("button", { name: "Create build", exact: true }).click();
  await expect(dialog.getByRole("alert")).toHaveText("Give the build a name first.");
  await dialog.getByLabel("Name", { exact: true }).fill("Both");
  await dialog.getByRole("checkbox", { name: "KOTOR 1 - Spoiler-Free" }).click();
  await dialog.getByRole("button", { name: "Create build", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(sent[0]).toEqual({ path: "/api/builds",
    body: { label: "Both", game: "KOTOR1", url: "", sources: ["k1_full", "k1_spoilerfree"] } });
  await expect(page.getByRole("button", { name: "Add mod", exact: true })).toBeVisible();
});

/** Open "New build" while the list of builds is still on its way. */
async function openNewBuildEarly(page: Page) {
  await mockOwnBuild(page);
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("http://127.0.0.1:8756/api/builds", async route => { await held; await route.fallback(); });
  await page.reload();
  await expect(page.getByRole("checkbox", { name: "Community Patch", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "New build", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("checkbox")).toHaveCount(0);
  return { dialog, release };
}

test("the build on screen is ticked even when the list of builds arrives late", async ({ page }) => {
  const { dialog, release } = await openNewBuildEarly(page);
  await dialog.getByLabel("Name", { exact: true }).fill("Early");
  release();
  await expect(dialog.getByRole("checkbox", { name: "KOTOR 1 - Full Build" })).toBeChecked();
  await expect(dialog.getByLabel("Name", { exact: true })).toHaveValue("Early");
});

test("a late list of builds does not undo the game the player picked", async ({ page }) => {
  const { dialog, release } = await openNewBuildEarly(page);
  await dialog.locator("#build-game").selectOption("KOTOR2");
  release();
  await expect(dialog.getByRole("checkbox", { name: "KOTOR 2 - Full Build" })).not.toBeChecked();
  await expect(dialog.locator("#build-game")).toHaveValue("KOTOR2");
});

test("an own build can be edited and keeps the selection", async ({ page }) => {
  const sent = await mockOwnBuild(page);
  await expect(page.getByRole("button", { name: "Add mod", exact: true })).toHaveCount(0);
  await page.getByRole("combobox", { name: "Mod builds" }).selectOption("custom_1");
  await page.getByRole("checkbox", { name: "Community Patch", exact: true }).click();

  await page.getByRole("button", { name: "Add mod", exact: true }).click();
  await page.getByLabel("Link or file").fill("https://mega.nz/file/a#b");
  await page.getByLabel("Install after").selectOption("101");
  await page.getByRole("dialog").getByRole("button", { name: "Add mod", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("checkbox", { name: "Community Patch", exact: true })).not.toBeChecked();

  await page.getByText("Graphics mod 1", { exact: true }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Install choices" }).click();
  await expect(page.getByLabel("Installer option")).toHaveValue("Brown robes");
  await page.getByLabel("Leave out these files or folders").fill("Extras\n\n .txi ");
  await page.getByRole("button", { name: "Save", exact: true }).click();

  await page.getByText("Graphics mod 2", { exact: true }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Take out of this build" }).click();
  await page.getByRole("button", { name: "Put back 1 removed" }).click();

  await expect.poll(() => sent.map(s => s.path.split("/mods/")[1])).toEqual(["add", "rules", "remove", "restore"]);
  expect(sent[0].body).toEqual({ url: "https://mega.nz/file/a#b", name: "", after: "101" });
  expect(sent[1].body.rules).toMatchObject({ option: "Brown robes", file_except: ["Extras", ".txi"], file_only: [] });
  expect(sent[2].body).toEqual({ file_id: "102" });
});

test("an install goes to the active copy of the game", async ({ page }) => {
  await page.route("http://127.0.0.1:8756/api/install/start", route =>
    route.fulfill({ json: { ok: true, total: 60, game_path: "" } }));
  const started = page.waitForRequest(r => r.url().endsWith("/api/install/start"));
  await page.getByRole("button", { name: "Install 60 mods", exact: true }).click();
  expect((await started).postDataJSON()).toMatchObject({ profile: "KOTOR1", build_key: "k1_full" });
});

test("a mobile build explains the separate copy and links to its guide", async ({ page }) => {
  const url = "https://example.test/mobile-guide";
  await page.route("http://127.0.0.1:8756/api/builds", route => route.fulfill({ json: { builds: [
    { key: "k1_full", label: "KOTOR 1 - Full Build", game: "KOTOR1" },
    { key: "k1_full_mobile", label: "KOTOR 1 Mobile - Full Build", game: "KOTOR1", mobile: true, url }] } }));
  await page.reload();
  const note = page.getByRole("note").filter({ hasText: "separate copy of the game" });
  await expect(page.getByRole("checkbox", { name: "Community Patch", exact: true })).toBeVisible();
  await expect(note).toHaveCount(0);
  await page.getByRole("combobox", { name: "Mod builds" }).selectOption("k1_full_mobile");
  await expect(note).toBeVisible();
  const opened = page.waitForRequest(r => decodeURIComponent(r.url()).includes(url) || (r.postData() ?? "").includes(url));
  await note.getByRole("button", { name: "Open build guide" }).click();
  await opened;
});

test("a KOTOR 2 mobile build asks for a folder of its own", async ({ page }) => {
  await page.route("http://127.0.0.1:8756/api/builds", route => route.fulfill({ json: { builds: [
    { key: "k1_full", label: "KOTOR 1 - Full Build", game: "KOTOR1" },
    { key: "k2_full_mobile", label: "KOTOR 2 Mobile - Full Build", game: "KOTOR2", mobile: true }] } }));
  await page.route("http://127.0.0.1:8756/api/install/start", route => route.fulfill({ status: 400,
    json: { ok: false, error: "phone_folder_needed", game: "KOTOR2", path: "C:\\Games\\KOTOR2" } }));
  await page.reload();
  await page.getByRole("combobox", { name: "Mod builds" }).selectOption("k2_full_mobile");
  await expect(page.getByRole("note").filter({ hasText: "empty folder called mods_english" })).toBeVisible();
  await page.getByRole("button", { name: /^Install \d+ mods$/ }).click();
  await expect(page.getByText("needs a folder of its own").first()).toBeVisible();
});
