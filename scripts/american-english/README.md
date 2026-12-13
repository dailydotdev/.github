# American English check

daily.dev writes all user-facing copy in American English. `check.py` fails a pull
request that adds a UK spelling (colour, behaviour, organisation, cancelled, centre,
catalogue, licence, ...) and names the American spelling to use instead.

## Add it to a repository

Create `.github/workflows/american-english.yml`:

```yaml
name: American English

on:
  pull_request:

permissions:
  contents: read

jobs:
  american-english:
    uses: dailydotdev/.github/.github/workflows/american-english.yml@master
```

It also runs on `pull_request_target`. On any other event, such as `merge_group`, the
job is skipped, which counts as passing.

The same file is offered as an organization workflow template under
**Actions → New workflow**. To enforce it everywhere at once, an organization owner
can require this workflow in an organization ruleset (**Settings → Rules → Rulesets
→ Require workflows to pass before merging**).

## What it checks

Only the lines a pull request adds. In code files it reads string literals and, in
JSX, TSX, Astro, Vue and Svelte files, the text between tags; comments, docstrings,
identifiers (`cancelled: Bool`, `organisation_id`, `theme.colour`), one-word enum
values (`'cancelled'`, `"CANCELLED"`), URLs and test files are skipped.

Other files are read in full, with these exceptions:

- YAML, TOML, SQL, `.env`, Dockerfiles and other config files skip comment lines.
- MDX skips `import` and `export` lines.
- HTML reads only the strings inside `<script>` and `<style>`.

Markdown, JSON, plain text and HTML comments are read in full.

Lines in another language are skipped. A line counts as another language when it
has two or more words with accented letters, such as é or ü, or a ¿ or ¡. English
loanwords such as résumé and café don't count toward that.

## When a British spelling is right

Keep it for brand and proper names, verbatim quotes, third-party content and legal
text:

- Add `american-english-ignore` anywhere on the line, usually in a comment.
- List path globs, one per line, in `.american-english-ignore` at the repository root.
  Paths are relative to the root, `*` also matches `/`, a line ending in `/` skips
  everything under that folder, and lines starting with `#` are comments.

## Run it locally

```bash
python3 path/to/check.py --base origin/main
```

```bash
python3 path/to/check.py --fix --base origin/main
```

`--all` checks every tracked file instead of the lines added since `--base`. The word
list is `uk-to-us.json`. `--fix` leaves files that aren't valid UTF-8 alone and names
them, so they can be fixed by hand.
