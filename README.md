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

