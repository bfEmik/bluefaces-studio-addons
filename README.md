# Bluefaces Studio Add-ons

A collection of Blender extensions made by Bluefaces Studio, published as a self-hosted
Blender extension repository. Add the repository to Blender once, install the add-ons you
need, and updates arrive through the same repository.

Requires **Blender 5.0 or newer**.

## Add-ons

| Add-on | What it does |
| --- | --- |
| **Keypose & Breakdown Layers** | Pick keyframes from a source animation layer and build a Keypose layer (NLA, Replace) plus breakdown keys. Find it in the 3D Viewport sidebar (N) under the **Keypose** tab. |
| **Bluefaces Studio Updater** | Tells you when an installed studio add-on has a newer version and lets you update it with one click. Find it in the 3D Viewport sidebar (N) under the **Studio** tab. |

## Installation

1. Open Blender and go to **Edit > Preferences > Get Extensions**.
2. Open the **Repositories** dropdown (top right of the list) and click **+ > Add Remote Repository**.
3. Enter the URL below and set the name to exactly **Bluefaces studio addons**
   (the updater looks for this name):

   ```
   https://bfemik.github.io/bluefaces-studio-addons/index.json
   ```

4. Make sure **Allow Online Access** is on (**Preferences > System > Network**).
   Blender needs it to reach the repository.
5. Find the add-ons in the extensions list and click **Install**.

Install **Bluefaces Studio Updater** together with your other studio add-ons so updates
are never missed.

### Manual install

Download an add-on `.zip` and use **Preferences > Get Extensions > Install from Disk**
(or drag the zip into Blender). Add-ons installed this way are not updated through the
repository.

## Updates

The updater checks the repository when Blender starts and then every 30 minutes while it
stays open. When an installed studio add-on has a newer version:

- the **Studio** tab in the 3D Viewport sidebar shows "N updates waiting", with an
  **Update** button per add-on
- a red notice appears in the top bar and the status bar
- when everything is current the notice disappears and the panel shows
  "No updates - all up to date"

After an update, restart Blender if the add-on does not pick up the new version straight
away. **Help > Check Studio Add-on Updates** runs a check on demand.

If the panel reports a problem, the usual causes are:

- **Online access is off** - enable it in Preferences > System > Network.
- **Repository not found** - add the repository as described in the installation steps.
- **Could not reach the update server** - check your connection; it retries automatically.

## For developers

### Repository layout

```
.github/workflows/publish.yml    builds and publishes the repository
<add-on-folder>/                 one folder per add-on
    __init__.py
    blender_manifest.toml
```

Every folder in the repository root (or under `addons/`) that contains a
`blender_manifest.toml` is built as its own extension.

### Adding a new add-on

1. Create a folder for it with an `__init__.py` and a `blender_manifest.toml`
   (see [Blender's manifest documentation](https://docs.blender.org/manual/en/latest/advanced/extensions/getting_started.html)).
2. Give it a unique `id` and a GPL-compatible `license`.
3. Commit and push to `main`.

### Publishing

Pushing to `main` runs the **Publish extensions** workflow, which:

1. builds every add-on with `blender --command extension build`
2. generates the repository index with `blender --command extension server-generate`
3. deploys the result to GitHub Pages

The patch number of each version is replaced by the workflow run number
(`1.2.0` is published as `1.2.<run number>`), so every build counts as an update.
Raise the major or minor number in the manifest for larger changes.

GitHub Pages must be enabled with **Source: GitHub Actions** (Settings > Pages).

### Validating locally

```
blender --command extension validate <add-on-folder>
blender --command extension build --source-dir <add-on-folder> --output-dir dist
```

## License

The add-ons are released under the GNU General Public License v3.0 or later
(`SPDX:GPL-3.0-or-later`). See [LICENSE](LICENSE).
