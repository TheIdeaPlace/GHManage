# GHManage Privacy Policy

Effective December 30, 2026. This policy covers GHManage for Windows and Mac, versions 1.2.0 and later.

GHManage is a free, open-source desktop app for working with GitHub. It runs on your computer and works with GitHub using the account you signed in to with the GitHub CLI (`gh`). There is no GHManage account.

In short:

- What you read and change on GitHub goes between your computer and GitHub. It does not go to the developer.
- GHManage has no analytics, telemetry or advertising.
- Your settings, favorites and logs stay on your computer.
- The developer receives information from GHManage only when you send a bug report or suggestion. You can read all of it before you send it, and it is public.

GHManage's source code is at [github.com/TheIdeaPlace/GHManage](https://github.com/TheIdeaPlace/GHManage).

## What GHManage accesses on GitHub

GHManage uses your GitHub account to show and change what you ask it to. Depending on the views and commands you use, that includes:

- your profile, organizations, followers, and the people you follow
- repositories you can see, including private ones, with their files, branches, commits, releases and settings
- issues, pull requests, reviews, comments, discussions, projects and gists
- notifications, activity, and starred and watched repositories
- workflows, workflow runs, logs and artifacts
- security alerts and repository traffic, where your account has access to them

This can include personal information about you and other people, such as names, user names, email addresses in commits, and what people wrote. GHManage uses it to show you the lists and details you open, and to make the changes you choose. It does not sell it, use it for advertising, or send it to the developer.

What GHManage can reach is limited by your GitHub account and by the permissions `gh` has. **Help → GitHub Permissions** lists the extra permissions some features need.

## Your GitHub sign-in

You sign in with `gh`, not with GHManage. GHManage never asks for your GitHub password. It asks `gh` to make requests or, in version 1.2.2 and later, asks `gh` for its access token and sends most requests to GitHub itself. GHManage keeps the token in memory while it runs. It does not write the token to a file or a log, and it sends it only to GitHub.

## What is stored on your computer

GHManage keeps these files in `%APPDATA%\ghmanage` on Windows and `~/.config/ghmanage` on a Mac:

| File | What it holds |
|------|---------------|
| `settings.json` | Your choices, such as columns, announcements and automatic updates, and the repositories you chose for lists that cover several repositories. A damaged settings file is kept beside it with `.bak` and the date in its name. |
| `favorites.json` | The repository, title, address and type of each favorite, and when you added it. |
| `pinned_repos.json`, `hidden_repos.json` | The names of repositories you added to the repository list or removed from it. |
| `saved_searches.json` | The name and text of each search you saved. |
| `running.flag` | A process number, used to tell whether GHManage closed normally. It is removed when GHManage closes. |

It also keeps logs, in `%APPDATA%\ghmanage` and its `logs` folder on Windows, and in `~/Library/Logs/GHManage` on a Mac:

| File | What it holds |
|------|---------------|
| `ghmanage.log` | When GHManage started, errors, and whether a bug report was sent. An error can include file paths, repository names or other text GHManage was working with. The file is limited to half a megabyte, and up to three older ones are kept. |
| `crash.txt` | Technical details of a crash. It is cleared each time GHManage starts. |
| `ghmanage-update.log` | Update checks, downloads and errors. |

**Open Diff** saves the changes you open as a file in a `GHManage` folder in your computer's temporary folder, so another app can open it. That file can hold code from a private repository, and it stays there until you or your system removes it. Files you download from GitHub are saved in the folder you choose. Text you copy goes to the clipboard.

GHManage does not upload these files. Part of a log can be included in a bug report, as described below, if you choose to send it.

## What is sent, and where

GHManage's connections use HTTPS.

| Where | When | What is sent |
|-------|------|--------------|
| GitHub | When GHManage loads or refreshes a list or details, and when you search or make a change | The request, your GitHub access token, and anything you typed or chose for it |
| GitHub, for updates | When an installed copy starts, unless you turn off **Help → Automatic Updates**, and when you choose **Help → Check for Updates** | A request for GHManage's public releases, and a download if there is a newer one |
| The bug-report service | Only when you choose to send a report | The report you wrote, as shown in its preview |
| Your web browser | When you open a link, the user guide or a GitHub page | The address you opened |

Like any internet connection, each of these shows the service your IP address. GitHub handles what it receives under the [GitHub General Privacy Statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).

What you post to GitHub, such as a comment or an issue, can be seen by everyone with access to that repository.

### The GitHub CLI

`gh` is a separate program made by GitHub. Recent versions of it send usage information to GitHub, which can include times when GHManage runs it. GHManage does not control or receive that information. GitHub explains what is sent and how to turn it off in [GitHub CLI telemetry](https://docs.github.com/en/github-cli/github-cli/github-cli-telemetry).

## Bug reports and suggestions

**Help → Report a Bug** sends nothing until you choose to send it. The form's preview shows the whole report. A report can contain:

- the title and answers you typed
- your contact details, if you enter them
- system information, unless you leave it out: the GHManage version and how it was installed, your operating system version, processor type, language, `gh` version, and which screen reader is running
- after an error or crash, the error's details or the last lines of the log, unless you leave them out

GHManage replaces the path of your home folder in error details and log lines with `~`. Other text in them can still identify you or a repository, so check the preview before you send.

**A report is public.** It becomes an issue in [GHManage's GitHub repository](https://github.com/TheIdeaPlace/GHManage/issues), where anyone can read it, including any contact details in it. It is used to fix problems and improve GHManage.

Reports go through a small service the developer runs on Cloudflare, which creates the issue. The service uses your IP address to limit how many reports can be sent in a minute. It does not keep its own copy of the report. Its request logs can include your IP address and are kept for up to 7 days. Cloudflare handles the connection under the [Cloudflare Privacy Policy](https://www.cloudflare.com/privacypolicy/).

If the service can't be reached, GHManage copies the report to the clipboard and can open GitHub's new issue page with the report filled in. Nothing is posted there until you submit it, and it is then posted from your own GitHub account.

## Keeping and deleting your information

- **On your computer:** the files above stay until you delete them. You can remove favorites, repositories and saved searches in GHManage. To delete everything, close GHManage and delete the folders named above. Uninstalling GHManage does not delete your settings and logs.
- **On GitHub:** your content stays under your GitHub account's control. Delete it in GHManage where that is offered, or on GitHub.
- **GitHub access:** to end GHManage's access, run `gh auth logout`, or remove GitHub CLI under **Applications** in your GitHub settings. This also signs out other programs that use `gh` on that computer.
- **Bug reports:** an issue stays in the public repository until it is deleted. To have a report or your contact details removed, write to the address below with the issue number. Copies made by other people or services can't be recalled.

## Changes to this policy

If what GHManage does with information changes, this page and its effective date will change too. Earlier versions are in the [history of this page](https://github.com/TheIdeaPlace/GHManage/commits/main/docs/PRIVACY.md).

## Contact

GHManage is published by Kelly Ford. For questions about privacy, or to ask for a report to be removed, write to [support@theideaplace.net](mailto:support@theideaplace.net).
