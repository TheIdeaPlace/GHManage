# GHManage 1.2.3

GHManage is a desktop app for reading and managing your GitHub repositories from
a fast, keyboard-driven list.

This release fixes rows being read twice by NVDA in a few places on Windows
(#134). Thanks to [AndreLBGit](https://github.com/AndreLBGit), who found the cause
and wrote the fix (#153).

## Fixed

- **Adding a name to a checklist.** After you added a name with **New Label…** in
  Set Labels, **New Project…** in Set Projects, or **Add Repository…** in Choose
  Repositories, NVDA could read the new row twice. The same could happen when the
  name was already listed.
- **Saving Choose Repositories** in Categories mode. NVDA could read the
  **Choose Repositories…** entry twice as you came back to the main window.

In each case, focus now moves to the row once, so NVDA should read it once. JAWS
already read these rows once, and still does. Nothing changes on the Mac.

## Before you start

GHManage uses the [GitHub CLI](https://cli.github.com/)'s sign-in, so install it
and sign in first:

```
gh auth login
```

GHManage never asks for or stores credentials of its own.

## Updating

If you already have GHManage installed you do not need to download anything; this
version will arrive on its own. If you've turned off **Help → Automatic Updates**,
choose **Help → Check for Updates…** to get it.

## Downloads

| File | Use it if |
|------|-----------|
| `GHManage-win-Setup.exe` | Windows, installed and updating itself |
| `GHManage-win-Portable.zip` | Windows, a folder to run from anywhere, no install, no updates |
| `GHManage-osx.dmg` | macOS, drag to Applications |
| `GHManage-osx-Portable.zip` | macOS, unzip it yourself |

`GHManage-1.2.3-win-winget-Setup.exe` is the same file as
`GHManage-win-Setup.exe`, kept under its version's name for winget. The remaining
files (`*.nupkg`, `RELEASES`, `releases.win.json`, `assets.win.json`,
`releases.osx.json`, `assets.osx.json`) are the update feed the installed app
reads. Leave them alone.

## Requirements

- Windows 10 or 11, 64-bit — or an Apple Silicon Mac on macOS 11 or newer
- The [GitHub CLI](https://cli.github.com/), installed and authenticated with
  `gh auth login`
