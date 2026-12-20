# Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

## What is signed

Only the Windows installer `YouTube-na-MP3-Instalator.exe` published in this repository's
[Releases](https://github.com/eduardo1345978/Youtube-to-MP3-lite/releases), built by GitHub Actions
([`build.yml`](.github/workflows/build.yml)) from the source code in this repository.
Nothing built outside this workflow, and no third-party binaries on their own, are signed.

## Team roles

| Role | Members |
|---|---|
| Committers and reviewers | [eduardo1345978](https://github.com/eduardo1345978) |
| Approvers (approve every signing request) | [eduardo1345978](https://github.com/eduardo1345978) |

All team members use multi-factor authentication on GitHub and SignPath.
Contributions from people outside the team are reviewed by a committer before they are merged.
Every signed release is approved manually.

## Privacy policy

This program will not transfer any information to other networked systems unless specifically
requested by the user or the person installing or operating it, with these exceptions:

- **YouTube** (`youtube.com`, `googlevideo.com`, `i.ytimg.com`) – searches, previews, downloads and
  thumbnails the user asks for. YouTube's own privacy policy applies to these requests.
- **GitHub** (`api.github.com`, `github.com`) – at start-up the program checks whether a newer release exists
  in this repository. This can be turned off in the advanced settings (`Ctrl+Shift+R`).

The program does not collect, store or send any personal data or usage statistics.
Settings, search history and the error log are kept only on the user's computer
(`%APPDATA%\YouTubeNaMP3`).

## Uninstallation

The program can be removed in Windows *Settings → Apps*.
