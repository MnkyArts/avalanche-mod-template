# How this repository works

## The folders

| Path | What |
| --- | --- |
| `package/` | the mod as the game loads it. Everything in here goes into the zip, nothing else |
| `package/resource.toml` | the manifest: [Resource Packages](https://github.com/MnkyArts/ProjectAvalanche/wiki/Resource-Packages) explains every key |
| `avalanche-mod.toml` | the listing in the [mod browser](https://projavalanche.com/mods/publish/): summary, 1 to 3 categories, icon, up to 12 gallery pictures, links |
| `media/` | the icon and the gallery pictures (PNG or JPEG) |
| `README.md` | your mod's page in the mod browser |

## Replacing an older package

For a rename or a merge, list the old **package names** under `[resource]` in `package/resource.toml`:

```toml
replaces = ["example-lights", "example-music"]
```

Project Avalanche v0.4.4 asks the player before disabling the older packages and moving their data.
Use at most eight distinct names. Do not list the current package, `ssx` or `ava`. For an ordinary version
update, keep your package name and leave out `replaces`.

## Try it before you release it

- In the game: `avalanche-game --mod-dev <path>/package` loads the folder as your last mod, without installing it
  ([Making a Mod](https://github.com/MnkyArts/ProjectAvalanche/wiki/Making-a-Mod)).
- From GitHub: every push and pull request runs **Check**. Its run page has the zip under **Artifacts**; install it
  with **Install .zip…** in the launcher's CONTENT, Mods.

## Releases

Every push to `main` that changes something in `package/` is a release. The **Release** workflow:

1. checks the package and the listing; a problem stops it, with the file and line;
2. works out the next version and writes it into `package/resource.toml` (a commit by github-actions[bot]; pull it
   before your next change);
3. packs `package/` as `<name>-<version>.zip`, the same bytes for the same files every time;
4. publishes the release `v<version>` with the zip, and your commit messages since the last release as its notes.
   The notes are the version's changelog on your mod's page.

Changes outside `package/` (the README, the listing, the icon) are not releases: the mod browser reads them from
the repository directly.

### Which version

| In your commit messages | Next version after 1.4.2 |
| --- | --- |
| anything | 1.4.3 |
| `#minor`, or a message starting with `feat:` | 1.5.0 |
| `#major`, `BREAKING CHANGE`, or `feat!:` | 2.0.0 |

- If you raise `version` in `package/resource.toml` yourself, that version is released as it is.
- The first release is the version in `package/resource.toml` (0.1.0 in the template).
- `#beta` in the last commit's message publishes a GitHub **pre-release**: the mod's beta, shown beside the latest
  release. Edit the release on GitHub and untick pre-release to make it the release.
- `[skip release]` in the last commit's message releases nothing; the next release includes those changes.
- A version is never reused, and the package's `name` never changes after the first release.

### By hand

**Actions**, **Release**, **Run workflow**: choose `patch`, `minor` or `major` (or `auto`), and tick **beta** for a
pre-release. It releases whatever is on `main`, even without a change in `package/`.

### If `main` is protected

The workflow pushes the version commit to `main`. If a branch rule stops it, either let GitHub Actions bypass the
rule, or raise `version` in `package/resource.toml` in your pull request: when the version is already new, the
workflow has nothing to push.

## What the check covers

`.github/scripts/avalanche_mod.py check` runs the rules of the wiki's
[Resource Packages](https://github.com/MnkyArts/ProjectAvalanche/wiki/Resource-Packages) and
[Mod Limits](https://github.com/MnkyArts/ProjectAvalanche/wiki/Mod-Limits) that need no game files: the manifest's
keys and values, that every file it names is there, the file names, sizes and counts, image sizes, and the listing.
It does not decode models or sounds and does not know the game's ids: the launcher checks that when a player
installs the zip, and the mod browser before it lists a version. Run it yourself with Python 3.11 or newer:

```sh
python3 .github/scripts/avalanche_mod.py check
python3 .github/scripts/avalanche_mod.py pack --out dist
```
