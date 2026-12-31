# Shared CI policy

One place decides when a repository's tests run. Repositories call it and keep only
their own test commands.

| Change | Tests | Check reported |
| --- | --- | --- |
| Draft pull request | None | `Draft, not tested` |
| Pull request into a shared branch | None | `Not tested on its own` |
| Pull request that changes only documentation | None | `Gate` |
| Any other pull request into the default branch | All | `Gate` |
| Merge whose exact code passed in its pull request | None | `Gate` |
| Any other push to the default branch, or a manual run | All | `Gate` |

Make `Gate` the only required check. Drafts and pull requests into a shared branch
report under another name, so `Gate` stays missing and they can't merge untested.

For a stack of related changes, merge each piece into one shared branch, then open a
single pull request from it to the default branch. The tests run once, there.
If you change a pull request's base branch, put it back to draft and mark it ready
again, so that it gets tested.

If the selection itself fails, the tests run.

## Use it

[`check.yml`](../.github/workflows/check.yml) is a working example. Copy its events,
permissions, `concurrency`, and its `select` and `gate` jobs, and call the actions as
`core7io/.github/ci/select@v1` and `core7io/.github/ci/gate@v1`. Each test job needs
`select` and the same `if`, and `gate` needs every test job.

`select` treats READMEs, agent instructions, Markdown files in the root folder and
`docs/` as documentation ([the list](policy.py)). Adjust it with the `docs` input:

```yaml
with:
  docs: |
    development/**
    !docs/api/**
```

The last matching line decides. Use `!` for a file that a test reads.

## Change it

Callers follow the `v1` tag. After a change merges, try its commit in one repository,
then move the tag:

```sh
git tag -f v1 origin/main && git push -f origin v1
```

A change that needs callers to edit their workflows gets a new tag instead.
