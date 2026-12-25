# github2codeberg

A guided command-line assistant that migrates your GitHub repositories to
[Codeberg](https://codeberg.org). It is a single Python file with no
third-party Python dependencies.

> The prompts are currently in Spanish. Yes/no questions accept `s`/`y` and `n`.

> **Status:** early version. The migration step has been tested against a
> simulated Codeberg server, not yet against the real one. Start with one small
> repository.

## Features

- Pick all your repositories or select them by hand (with `fzf` if installed).
- Copies branches, tags, wiki and Git LFS objects, and optionally issues, pull
  requests, labels, milestones and releases.
- Keeps visibility, description, topics, website and archived state.
- Warns about missing licenses, storage and repository limits before starting.
- Compares branches and tags on both sides after each migration.
- Never overwrites a repository that already exists on Codeberg, so it is safe
  to run again after an interruption.
- Never deletes anything on GitHub. It can archive the originals at the end,
  only if you type a confirmation. Archiving is reversible.

## Requirements

- Python 3.9+
- Git
- Optional: [GitHub CLI](https://cli.github.com) (`gh`) to reuse your login
- Optional: [`fzf`](https://github.com/junegunn/fzf) for interactive selection

## Usage

```sh
git clone https://github.com/nightwolf2908/github2codeberg.git
cd github2codeberg

./github2codeberg.py --dry-run   # show the plan, change nothing
./github2codeberg.py             # run the full assistant
```

## Tokens

| Token | Where it comes from | Permissions |
| --- | --- | --- |
| GitHub | `GITHUB_TOKEN`, then `gh auth token`, then a prompt | `repo` (classic token) |
| Codeberg | `CODEBERG_TOKEN`, then a prompt | `repository`: read and write; `user`: read |
| Temporary GitHub token | A prompt, only when needed | Read-only: Contents, Issues, Pull requests, Metadata |

Create the Codeberg token at <https://codeberg.org/user/settings/applications>.

The script does not save tokens to disk. **To copy private repositories or
issues, pull requests and releases, Codeberg itself needs a GitHub token, so one
is sent to it.** Use a temporary
[read-only token](https://github.com/settings/personal-access-tokens/new) and
delete it afterwards. Your main GitHub token is only sent if you explicitly
agree.

## How it works

1. Signs in to GitHub and lists the repositories you own.
2. Lets you filter and select repositories, then shows the plan and warnings.
3. Signs in to Codeberg and asks for a final confirmation.
4. Calls Codeberg's migration API for each repository. Codeberg downloads the
   data directly from GitHub, so nothing is cloned to your computer.
5. Compares branches and tags using `git ls-remote`, then prints a summary.
6. Offers to archive the GitHub originals.

| Result | Meaning |
| --- | --- |
| `migrado` | Migrated; branches and tags match |
| `ya estaba` | Already on Codeberg; branches and tags match |
| `revisar` | Needs a manual check |
| `falló` | Failed; the reason is shown |

## Limitations

- Only repositories owned by your user are listed, not those of organizations.
- Issues, pull requests, releases, wikis and LFS files are not verified. Check
  them yourself before archiving the originals.
- Stars, watchers, secrets, webhooks and branch protection are not copied.
- This is a one-time copy, not a continuous mirror.

## Codeberg rules

Codeberg is a non-profit for free and open source software. Read its
[Terms of Use](https://codeberg.org/Codeberg/org/src/branch/main/TermsOfUse.md)
before migrating. Among other things, public repositories need a free license,
private ones are restricted, and cryptocurrency projects and projects mostly
written by generative AI are not allowed.

This project is not affiliated with GitHub or Codeberg.

## License

[MIT](LICENSE)
