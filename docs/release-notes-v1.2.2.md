# GHManage 1.2.2

GHManage is a desktop app for reading and managing your GitHub repositories from
a fast, keyboard-driven list.

This release makes GHManage faster. Most views used to start the GitHub CLI for
every request they made, and on Windows that cost from a fifth of a second to
most of a second each time. GHManage now sends those requests to GitHub itself
(#146).

## Faster

- **Most views load in less time.** That's every view except Issues & PRs
  itself. Measured on Windows:
  - Commits, Releases, Branches, Insights, Security Alerts and Notifications
    take between a third and a half less time. Workflow Runs takes about a
    quarter less.
  - Activity, which makes several requests, is about a second quicker, and My
    Work about a second and a half.
- **Issues & PRs** no longer asks GitHub whether the repository is a fork every
  time it loads. That cost almost half a second each time. GHManage now
  remembers the answer until it closes.

## Fixed

- **Run Workflow** on a branch whose name contains `&`, `+`, `#` or a space read
  the workflow's inputs from the wrong place, so it could offer the wrong inputs
  or none. It now reads them from that branch.

## What changed about signing in

Nothing you do changes. GHManage still uses the GitHub CLI's sign-in and never
asks for a password or token. To send requests itself, it borrows `gh`'s token
while it runs and keeps it only in memory.

- **File → Switch GitHub Account…** works as before.
- **A sign-in change made in a terminal** is noticed within a few seconds.
  That includes `gh auth switch` and `gh auth refresh -s …`, for example after
  **Help → GitHub Permissions**.
- **The lists of issues and pull requests**, merging, checks and downloads still
  run `gh` itself.
- **If your network needs something only `gh` handles**, such as a proxy whose
  certificate GHManage won't accept, GHManage goes back to sending every request
  through `gh`. To make it always do that, set the environment variable
  `GHMANAGE_TRANSPORT` to `gh`.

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

`GHManage-1.2.2-win-winget-Setup.exe` is the same file as
`GHManage-win-Setup.exe`, kept under its version's name for winget. The remaining
files (`*.nupkg`, `RELEASES`, `releases.win.json`, `assets.win.json`,
`releases.osx.json`, `assets.osx.json`) are the update feed the installed app
reads. Leave them alone.

## Requirements

- Windows 10 or 11, 64-bit — or an Apple Silicon Mac on macOS 11 or newer
- The [GitHub CLI](https://cli.github.com/), installed and authenticated with
  `gh auth login`
