# Project Avalanche mod template

A starting point for a mod for [Project Avalanche](https://projavalanche.com), the PC port of SSX (2012). It
releases your mod by itself: push a change and a minute later there is a new version on GitHub, with the zip players
install in the launcher, ready for the [mod browser](https://projavalanche.com/mods/).

## Make your mod from it

1. **Use this template**, then **Create a new repository**. Make it public and name it after your mod: the name
   becomes the package's name (`a-z 0-9 - _ .`), which is your mod's address and never changes.
2. Wait a minute. The **Set up** workflow names the package after your repository, puts you in `authors` and the
   licence, and turns this README into your mod's page. Pull that commit before you change anything.
3. Put your work in `package/` and name it in `package/resource.toml`. The example there replaces Elise's first
   board; [Making a Mod](https://github.com/MnkyArts/ProjectAvalanche/wiki/Making-a-Mod) on the wiki goes on from
   there.
4. Write `README.md` for players, and the one-line summary and categories in `avalanche-mod.toml`. Put your icon at
   `media/icon.png`.
5. Push. The **Release** workflow raises the version, builds `<name>-<version>.zip` and publishes the release.
6. To be listed at [projavalanche.com/mods](https://projavalanche.com/mods/), add the topic `project-avalanche-mod`
   under the repository's About, Topics.

[MODDING.md](MODDING.md) explains the folders, the versions and the workflows.

## What is in here

```text
package/                 the mod: what the game loads
  resource.toml          its manifest (name, version, what it adds and replaces)
  textures/              the example's texture
avalanche-mod.toml       the listing: summary, categories, icon, gallery, links
media/icon.png           the icon in the mod browser
README.md                your mod's page (after the set-up)
MODDING.md               how this repository works
LICENSE                  MIT; choose another if you like, but keep one
.github/workflows/       Release, Check and Set up
.github/scripts/         the tool the workflows run (Python, no dependencies)
```

The example texture and icon were made for this template; no game files are in it. Never put the game's own files
in a mod: the launcher refuses them.
