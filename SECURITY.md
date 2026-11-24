# Security

## Reporting a problem

Please report security problems privately: open the repository's **Security** tab and choose **Report a
vulnerability**. Don't open a public issue for them. You'll get a reply, and a fix or a plan, as soon as it's been
looked at.

## What's in scope

- **The Studio's local web server** (`acs`): it listens on your Mac only, checks the Host header, requires a per-run
  key, keeps every file path inside the project, and only reveals files in Finder (it never opens or runs them).
  Anything that gets around one of these is in scope.
- **The installer** (`scripts/install.sh`) and the **setup downloaders** (`acs setup ...`).
- Anything that lets a project, script or downloaded file write outside the folders ACS says it uses.

## Out of scope

The third-party apps and models ACS drives (ComfyUI, Comfy Desktop, Claude Code, the models listed in
[THIRD_PARTY.md](THIRD_PARTY.md)). Report those to their own projects.
