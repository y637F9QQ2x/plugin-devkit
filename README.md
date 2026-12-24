# Author Devkit

Author Devkit lints the `plugin.json` of a Binary Ninja plugin the way the Extension Manager and
the official release tools read it, checks a README and the release readiness of a plugin
repository, and generates new plugin repositories that come with a working test kit (a fake
`binaryninja` module and tests that run without Binary Ninja). The same checks run from a command
line, for example in CI.

## Features

All commands are under *Plugins > Author Devkit* and in the command palette. On Binary Ninja 6.0
and later they need no open file; on older versions they appear once a binary view is open (they
never use the view).

- **Lint Plugin Folder...** - asks for a plugin folder and lints its `plugin.json` together with
  `LICENSE`, `README.md` and `requirements.txt` (see [Rules](#rules)). The folder you chose last
  is offered again, and if the folder has no `plugin.json` but a subfolder does, the report says
  which one.
- **Check README...** - asks for a Markdown file and checks it the way the Extension Manager will
  show it: images and links must use absolute URLs (GIFs show only their first frame), the first
  heading must not contain "Binary Ninja", and there must be a usage section and a license
  section.
- **Check Release Readiness...** - asks for a repository folder and checks everything above plus:
  `__init__.py` (the entry point) exists, a release workflow exists (or releases are made by hand),
  and the `plugin.json` version fits the versions already released: it reads `plugin.json` and
  `README.md` at every git tag, as the release action and the Extension Manager do, and reports a
  version that was already released, one lower than a released one, or one the release action
  refuses.
- **Re-run Last Check** - runs the last check again on the same path, for the edit-and-recheck
  loop.
- **Lint Installed Plugins** - lints every plugin in the user plugin folder (manual installs) and
  in the Extension Manager's repositories, and shows one summary row per plugin, followed by the
  findings of each plugin that has any.
- **New Plugin Scaffold...** - opens one form for the display name, package name, author,
  description, plugin type, optional parts, Python dependencies, minimum Binary Ninja build and
  parent folder, then writes a new plugin repository (see [The scaffold](#the-scaffold)). Invalid
  input is listed and the form opens again with your values kept. It never overwrites files: it
  refuses a destination folder that already has content.
- **Show Rules** - lists every rule the checks apply.

Each check runs in a background task and shows a Markdown report with a PASS/FAIL verdict and one
row per finding (severity, location, message, rule code), errors first. Findings about a
`plugin.json` key give its line, for example `version (plugin.json:12)`. Without a UI the report
goes to the log. Text taken from the checked files is escaped in reports, so a hostile manifest
cannot inject markup or remote images.

Severities: an *error* fails the check, a *warning* fails it only with the setting *Treat Warnings
as Errors* (or `--strict`), and an *info* finding is reported but leaves the verdict unchanged.

## Installation

Install Author Devkit from the Extension Manager (*Plugins > Manage Extensions*), or clone this
repository into the user plugins folder and restart Binary Ninja. It needs no Python packages
besides the standard library.

## Usage

1. Choose *Plugins > Author Devkit > Lint Plugin Folder...* and select the folder that contains
   your `plugin.json`.
2. Fix the findings marked *error*; the report passes when there are none (or, with the setting
   *Treat Warnings as Errors*, when there are no warnings either).
3. Choose *Re-run Last Check* after each round of fixes.

To start a new plugin, choose *New Plugin Scaffold...*, enter a name such as `Function Stats` and a
one-line description, keep the suggested package name (`function_stats`) and pick a parent folder.
The completion report lists the files to edit first. Then run `python -m pytest` in the new folder.

### What the Extension Manager shows

When `longdescription` has 100 or more characters, the Extension Manager shows it; otherwise it
shows `README.md` (an empty `longdescription` is the usual choice). The checks lint the images and
links of whichever text is shown. The Extension Manager reads `plugin.json` and `README.md` from
the commit that the latest release tag points at, so changes appear only after the next release.

### Command line

The checks need nothing but Python 3.10 or newer. Run them from the Author Devkit folder: the
folder you cloned, or for an Extension Manager install
`<user folder>/repositories/<repository>/plugins/<plugin folder>` (the Binary Ninja Python console
prints the user folder with `import binaryninja; binaryninja.user_directory()`). From anywhere
else, put that folder on `PYTHONPATH` first.

```sh
python -m plugin_devkit.core.cli lint PATH [--format FORMAT] [--strict] [--build N]
python -m plugin_devkit.core.cli readme FILE [--format FORMAT] [--strict]
python -m plugin_devkit.core.cli release PATH [--format FORMAT] [--strict] [--build N]
python -m plugin_devkit.core.cli scaffold DEST --name NAME --author AUTHOR [--package PKG]
    [--features LIST] [--description TEXT] [--year YEAR] [--version VERSION]
    [--types LIST] [--minimum-build N] [--requirement SPEC ...]
python -m plugin_devkit.core.cli rules
```

`FORMAT` is `text` (the default), `markdown`, `json` (an array of
`{field, message, severity, code, line}` objects), `github` (GitHub Actions annotations that
point at the file and line) or `sarif` (SARIF 2.1.0, for code scanning). `--build` compares the
build numbers with a Binary Ninja build. `--features` takes a comma separated list, `all` (the
default) or `none`; `--types` takes plugin types such as `helper,ui`; `--requirement` adds a
`requirements.txt` line and can be repeated. The exit status is 0 when the check passes, 1 when it
fails (an error, or a warning with `--strict`) and 2 for usage errors or unreadable input.

Author Devkit is not a pip package, so a CI job in your plugin's repository fetches it with a
second checkout and puts that folder on `PYTHONPATH`. This GitHub Actions job lints the plugin and
turns the findings into pull request annotations (the `ci` part of [the scaffold](#the-scaffold)
writes the same job):

```yaml
plugin-lint:
  runs-on: ubuntu-latest
  steps:
    - uses: actions/checkout@v7
    - uses: actions/checkout@v7
      with:
        repository: y637F9QQ2x/plugin-devkit
        path: .devkit
    - uses: actions/setup-python@v7
      with:
        python-version: "3.12"
    - run: python -m plugin_devkit.core.cli lint . --format github
      env:
        PYTHONPATH: .devkit
```

Add `ref: <tag>` to the second checkout to pin a devkit version. To check release readiness too,
give the first checkout `fetch-depth: 0` and add a step that runs
`python -m plugin_devkit.core.cli release . --format github` with the same `env`. Without
`fetch-depth: 0`, actions/checkout makes a shallow clone without tags, and the release check
reports `release-tags-incomplete` instead of judging the version against tags it cannot see. Run
the release check where a release is about to be made: between releases, a plugin released by hand
fails it until the next version is tagged.

## Settings

Under *Settings > Author Devkit*:

| Setting | Key | Default | Effect |
| --- | --- | --- | --- |
| Treat Warnings as Errors | `plugin_devkit.warningsAsErrors` | off | Reports fail on warnings too. |
| Compare with the Running Build | `plugin_devkit.compareRunningBuild` | on | Warn when `minimumbinaryninjaversion` is newer, or `maximumbinaryninjaversion` older, than the running Binary Ninja. |
| Default Author | `plugin_devkit.defaultAuthor` | empty | Filled in as the author by *New Plugin Scaffold...*. |

## The scaffold

A generated repository follows this layout (`<pkg>` is the package name):

| Path | Contents |
| --- | --- |
| `__init__.py` | The entry point: `try: from .<pkg>.plugin import register as _r; _r()`, then `except ImportError as _exc:` re-raises the error unless the module that is missing is `binaryninja` itself (the folder imported outside Binary Ninja), so a real import bug in the plugin is not hidden |
| `<pkg>/core/` | Pure Python, no `binaryninja` imports: `ParseError`, a bounds-checked `ByteReader`, and a function-summary model |
| `<pkg>/bn_adapter.py` | Converts Binary Ninja functions into core models and writes results back (metadata, comments) |
| `<pkg>/plugin.py` | `register()`, idempotent through a `_REGISTERED` flag, adding a *Summarize Functions* command |
| `tests/` | `conftest.py`, the fake `binaryninja` module, and tests for the manifest, registration under a random package name, the adapter and the core (with seeded 2000-iteration fuzz runs) |
| `plugin.json`, `LICENSE`, `README.md`, `pyproject.toml`, `.gitignore`, `.gitattributes` | Metadata version 2, MIT license, pytest configuration, LF line endings on every platform |

Optional parts (in the form they are checkboxes, all ticked except `requirements`; on the command
line all are selected unless `--features` says otherwise):

| Feature | Adds |
| --- | --- |
| `settings` | A settings group with one boolean setting that the summary command reads |
| `background` | Runs the summary command in a `BackgroundTaskThread` |
| `address` | A *Hex Dump Here* address command and a hex dump renderer/parser with round-trip tests |
| `release` | `.github/workflows/release.yml`: a release workflow that runs the official `Vector35/plugin_actions` action (started by hand from the Actions tab; the action bumps the version, tags the bare version and publishes the release), after a job that runs the tests |
| `ci` | `.github/workflows/ci.yml`, which runs the tests on Python 3.10 to 3.13 and lints the plugin with Author Devkit (the job in [Command line](#command-line), pinned with `ref:` to the Author Devkit release that generated it) |
| `requirements` | `requirements.txt`, from which the Extension Manager installs Python dependencies (selected automatically when dependencies are given) |

The plugin type is written to `plugin.json`. A `ui` plugin also gets a *Copy Function Summary* UI
action (in the Plugins menu and the command palette) that imports `binaryninjaui` before
`PySide6`, and a fake `binaryninjaui` module for its tests. In the generated `plugin.json`,
`installinstructions` holds for each platform only the sentence that points to the Extension
Manager (the field is not shown since Binary Ninja 4.1), and `dependencies` is empty (Python
dependencies come from `requirements.txt`).

The fake `binaryninja` module that the scaffold writes is the same file this repository's own
tests run against. It models `PluginCommand` (every registration type, including
`register_global` and the IL-level ones, with an `invoke` helper that honors `is_valid`),
`Settings` (rejecting a default that does not fit the type, enum or range), logging,
`BackgroundTaskThread` (run synchronously), prompts and `get_form_input` with every field class and
scripted answers, reports, `Symbol`, `BinaryReader`/`BinaryWriter`, architectures and platforms,
enums with Binary Ninja's values, and a bytearray-backed `FakeBinaryView` with segments, sections,
functions, symbols, data variables, types, strings, code references, comments, metadata and undo
transactions. The fake `binaryninjaui` models `UIAction`, `UIActionHandler`, `UIActionContext`,
`Menu` and `UIContext`, and refuses to import headless like the real module.

The display name is checked with the same rules as `plugin.json` (and may not contain a
backslash, which Binary Ninja uses to separate menu levels); the package name must be a lowercase
identifier that is not a Python keyword or a standard library module.

## Rules

Every finding carries one of these codes; its severity is fixed. The limits follow
`generate_plugininfo.py` of Vector35/community-plugins and the `Vector35/plugin_actions` release
action: a value over its length limit makes the plugin fail to import instead of being shortened.

#### plugin.json (and the LICENSE, README.md and longdescription it is shown with)

| Rule | Severity | Meaning |
| --- | --- | --- |
| `manifest-not-object` | error | plugin.json is not a JSON object |
| `manifest-too-complex` | warning | the manifest exceeds the size or nesting caps |
| `legacy-plugin-nesting` | error | the metadata is nested in a top-level "plugin" object (version 1) |
| `invalid-key` | error | a manifest key is not a string |
| `missing-key` | error | a key the Extension Manager or the release action requires is missing |
| `metadata-version-missing` | warning | pluginmetadataversion is missing (2 is assumed) |
| `recommended-key-missing` | warning | type or platforms is missing (a default is assumed) |
| `deprecated-key-spelling` | warning | minimumBinaryNinjaVersion is spelled the old way |
| `unknown-key` | warning | a key that metadata version 2 does not define |
| `wrong-type` | error | a value has the wrong JSON type |
| `wrong-type-ignored` | warning | an ignored field (installinstructions, dependencies) has the wrong type |
| `list-too-long` | warning | a list, object or README link, image or definition set exceeds its item cap; the rest was not checked |
| `metadata-version` | error | pluginmetadataversion is not 2 |
| `name-empty` | error | name is empty |
| `name-too-long` | error | name is longer than 64 characters |
| `name-whitespace` | warning | name has leading or trailing whitespace |
| `name-control-chars` | error | name contains control or bidi characters |
| `name-forbidden-word` | warning | name uses the word "Binary Ninja", "Binja", "plugin" or "extension" |
| `type-empty` | warning | type lists no plugin type |
| `type-invalid` | warning | type has a value other than core, ui, architecture, binaryview, helper, sync |
| `type-duplicate` | warning | type repeats a value |
| `api-invalid` | error | api is not \["python3"\] |
| `api-python2` | error | api lists python2 |
| `api-duplicate` | warning | api repeats python3 |
| `description-empty` | error | description is empty |
| `description-too-long` | error | description is longer than 256 characters |
| `description-multiline` | warning | description contains line breaks |
| `description-control-chars` | warning | description contains control or bidi characters |
| `longdescription-displayed` | info | longdescription has 100 or more characters, so it is shown instead of README.md |
| `longdescription-short` | info | longdescription has 1 to 99 characters, so README.md is shown instead |
| `license-missing-key` | error | license lacks name or text |
| `license-unknown-key` | warning | license has a key other than name and text |
| `license-name-empty` | error | license.name is empty |
| `license-name-too-long` | error | license.name is longer than 128 characters |
| `license-text-empty` | error | license.text is empty |
| `platforms-empty` | warning | platforms lists no platform |
| `platforms-invalid` | warning | platforms has a value other than Darwin, Linux, Windows |
| `platforms-duplicate` | warning | platforms repeats a value |
| `installinstructions-invalid-key` | warning | installinstructions has a key that is not a platform |
| `installinstructions-unlisted-platform` | info | installinstructions names a platform that platforms lacks |
| `obsolete-installinstructions` | info | installinstructions has text other than the Extension Manager sentence, which is not shown since Binary Ninja 4.1 |
| `dependencies-invalid-key` | warning | dependencies has a key other than pip, apt, installers, other |
| `version-invalid` | error | version is not a version string |
| `version-too-long` | error | version is longer than 16 characters |
| `version-format` | warning | version is not in MAJOR.MINOR\[.PATCH\] form |
| `author-empty` | error | author is empty |
| `author-too-long` | error | author is longer than 128 characters |
| `author-control-chars` | warning | author contains control or bidi characters |
| `minimum-version-invalid` | error | minimumbinaryninjaversion is negative |
| `minimum-version-suspicious` | warning | minimumbinaryninjaversion is not a realistic build number |
| `maximum-version-invalid` | error | maximumbinaryninjaversion is negative |
| `maximum-version-suspicious` | warning | maximumbinaryninjaversion is not a realistic build number |
| `version-range-invalid` | error | maximumbinaryninjaversion is below minimumbinaryninjaversion |
| `minimum-version-newer` | warning | the running Binary Ninja is older than minimumbinaryninjaversion |
| `maximum-version-older` | warning | the running Binary Ninja is newer than maximumbinaryninjaversion |
| `invalid-unicode` | error | a string contains unpaired surrogates |
| `license-file-missing` | error | there is no LICENSE file |
| `license-file-empty` | error | the LICENSE file is empty |
| `license-mismatch` | error | license.text differs from the LICENSE file |
| `license-whitespace` | warning | license.text differs from LICENSE only in whitespace |
| `license-name-mismatch` | warning | license.name names a license or version whose text LICENSE lacks |
| `license-name-not-spdx` | info | license.name is not written as an SPDX license expression |
| `readme-missing` | warning | no README.md, and longdescription is too short to be shown |
| `image-empty-url` | error | an image has an empty URL |
| `image-relative` | error | an image uses a relative URL |
| `image-local-path` | error | an image points at a local file |
| `image-unsupported-scheme` | error | an image uses a scheme other than https, http or data |
| `image-insecure` | warning | an image uses http:// |
| `image-github-page` | warning | an image points at a GitHub blob or tree page instead of the file |
| `image-gif` | warning | an image is a GIF, of which only the first frame is shown |
| `image-lazy-only` | warning | an &lt;img&gt; has data-src but no src |
| `link-relative` | warning | a link uses a relative URL or a local file |
| `issues-truncated` | info | more findings than the report cap |

#### requirements.txt

| Rule | Severity | Meaning |
| --- | --- | --- |
| `requirements-invalid` | error | a line of requirements.txt is not a valid requirement |
| `requirements-unsupported-option` | warning | requirements.txt uses a pip option, local path or VCS URL |
| `requirements-binaryninja` | error | requirements.txt lists binaryninja or binaryninjaui |
| `requirements-encoding` | warning | requirements.txt is not plain UTF-8 |
| `dependencies-pip-mismatch` | warning | dependencies.pip and requirements.txt list different packages |

#### Reading the plugin folder

| Rule | Severity | Meaning |
| --- | --- | --- |
| `folder-missing` | error | the plugin folder does not exist |
| `manifest-missing` | error | plugin.json does not exist |
| `manifest-invalid-json` | error | plugin.json is not valid UTF-8 JSON |
| `manifest-bom` | warning | plugin.json starts with a byte order mark |
| `manifest-duplicate-key` | error | plugin.json repeats a key within one object |
| `file-too-large` | error | a file exceeds its size cap |
| `file-unreadable` | error | a file cannot be read |
| `file-encoding` | warning | a text file is not UTF-8 |
| `file-name-case` | warning | a file name differs from the expected one only by case |
| `license-file-name` | warning | the license file is not named LICENSE |

#### README.md

| Rule | Severity | Meaning |
| --- | --- | --- |
| `readme-invalid` | error | the README is not text |
| `readme-empty` | error | the README is empty |
| `readme-truncated` | warning | the README exceeds the size or heading cap; the rest was not checked |
| `readme-no-heading` | warning | the README has no heading |
| `readme-title-binary-ninja` | warning | the first heading contains "Binary Ninja" |
| `readme-no-usage` | warning | the README has no usage section |
| `readme-no-license` | warning | the README has no license section |

A usage section is a heading containing *usage*, *how to use*, *getting started*, *quick start*,
*quickstart*, *commands*, *example(s)*, *tutorial* or *walkthrough*; a license section is a
heading containing *license*, *licence*, *licensing* or *copyright*.

#### Release readiness

| Rule | Severity | Meaning |
| --- | --- | --- |
| `release-not-directory` | error | the repository path is not a directory |
| `release-no-readme` | error | README.md does not exist |
| `release-no-entry-point` | error | \_\_init\_\_.py does not exist |
| `release-no-workflow` | warning | no release workflow, so releases must be made by hand |
| `release-workflows-truncated` | warning | more workflow files than the scan cap; the rest was not read |
| `release-workflow-empty` | warning | release.yml (or release.yaml) is empty |
| `release-workflow-manifest-path` | info | the release workflow releases a plugin.json in another folder |
| `release-not-git` | error | the folder is not inside a git repository |
| `release-git-error` | error | the git repository files are malformed or unreadable |
| `release-git-ref-ignored` | warning | a broken tag ref was ignored |
| `release-tag-skipped` | info | no valid version, so no tag was checked |
| `release-version-refused` | error | the release action and server refuse the version form |
| `release-tag-missing` | error | no git tag releases the plugin.json version |
| `release-tag-misnamed` | warning | a version-named tag carries a plugin.json with another version |
| `release-tags-truncated` | info | more tags than the scan cap; only the newest version tags were checked |
| `release-tag-pending` | info | the release workflow will create the tag for the version |
| `release-tags-incomplete` | info | a shallow or tagless clone may lack the tags of earlier releases |
| `release-tag-unverified` | info | the version tag could not be compared with HEAD |
| `release-tag-unresolved` | warning | a tag's objects are malformed |
| `release-objects-truncated` | warning | packs or alternates past the read caps were not read |
| `release-tag-not-head` | warning | the version tag does not point at HEAD |
| `release-version-reused` | error | the version was already released, and HEAD has newer commits |
| `release-next-bump` | info | the release workflow will publish HEAD as the next version |
| `release-version-behind-tag` | error | a git tag has released a newer version than plugin.json |
| `release-readme-changed` | info | README.md differs from the one at the latest release tag |

## Limitations

- The README scanner implements the parts of CommonMark that matter here: fenced and indented code
  blocks, block quotes and list items as containers, HTML blocks, HTML comments and code spans are
  handled like a renderer does, and images, links and code spans may span the lines of a
  paragraph. Link labels and reference definitions are recognized within one line, and Markdown
  inside HTML blocks is scanned as well.
- Git data is read from the repository files; no git executable is run. Supported: loose and
  packed refs, the reftable ref format, worktrees (`gitdir:` files), loose objects, pack files
  (with deltas) and alternates, SHA-1 and SHA-256 repositories. `plugin.json` and `README.md` are
  read at tags from the checked folder's place in the repository (for a plugin in a subfolder,
  that subfolder), and workflows from the top of the repository; with a `plugin-json` input
  pointing elsewhere, the report says so. Only the tags in the clone are seen, so in a shallow
  clone, a clone whose remote has `tagOpt = --no-tags`, a clone that has a remote but holds zero
  tags, or a partial clone that lacks a tagged `plugin.json`, an untagged version is reported as
  `release-tags-incomplete` (info) instead of as unreleased.
- The release check recognizes workflows that use `Vector35/plugin_actions`, `gh release create`
  or a common release action; it does not run them.
- `license-name-mismatch` knows the MIT, Apache, GPL, LGPL, AGPL, BSD, ISC, MPL and Unlicense
  texts (including their versions) by a few identifying words of each, such as the title and
  version line; other license names are not compared with the LICENSE file.
- `license-name-not-spdx` checks only the form of an SPDX license expression (identifiers,
  `AND`, `OR`, `WITH`, parentheses and `LicenseRef-` references), as the SPDX specification
  defines it. The SPDX License List is not bundled: a well-formed name that is missing from the
  list (such as `GPLv3`) and a deprecated identifier both pass without a finding.
- Files have size caps (plugin.json 1 MiB, LICENSE 1 MiB, README 4 MiB of which the first
  1,000,000 characters are scanned, requirements.txt 1 MiB).

## Prior art

Author Devkit is a modest, independent helper. It re-checks on your own machine rules that other
projects define and document, and it would not exist without them. Their tools and documentation
remain the reference, and many thanks go to their authors for publishing them:

- [Vector35/sample_plugin](https://github.com/Vector35/sample_plugin) by Vector 35 (MIT license)
  is the official template for Python plugins and the starting point the Binary Ninja
  documentation recommends. The scaffold here is a separate, optional alternative to it. This
  repository's own `.github/workflows/release.yml` is the sample plugin's release workflow, copied
  unmodified as its README invites (see [License](#license)).
- [Vector35/community-plugins](https://github.com/Vector35/community-plugins) by Vector 35 (MIT
  license) publishes the community plugin index and `generate_plugininfo.py`, which creates and
  validates `plugin.json`. The manifest rules and length limits here follow the checks it applies.
- [Vector35/plugin_actions](https://github.com/Vector35/plugin_actions) by Vector 35 (MIT license)
  is the official release action. The release readiness checks follow the version handling it
  documents, and the scaffold's release workflow calls it.
- [Vector35/release_helper](https://github.com/Vector35/release_helper) by Vector 35 (MIT license)
  is an earlier script that bumps a plugin's version and creates its tag and GitHub release.

The checks also follow these public specifications, with thanks to their authors: the
[CommonMark Spec](https://spec.commonmark.org/) by John MacFarlane (CC BY-SA 4.0) for reading
READMEs; the [Git documentation](https://git-scm.com/docs) of the Git project (GPL-2.0) for refs,
reftables, objects and pack files; [PEP 508](https://peps.python.org/pep-0508/) and
[PEP 440](https://peps.python.org/pep-0440/) (public domain) for `requirements.txt`; and the
[SPDX Specification](https://spdx.org/specifications) of the SPDX project (Community
Specification License 1.0) for the form of license expressions.

No code from these projects is used; this implementation follows the public `plugin.json`, release
action, CommonMark, Git, PEP 508, PEP 440 and SPDX documentation. The single exception is the
release workflow file named above, which is part of this repository's tooling and not of the
plugin. Author Devkit is not affiliated with or endorsed by Vector 35 or by any of these projects
or their authors. Where a finding here disagrees with their tools, their tools are right.

## Development

The checks live in `plugin_devkit/core/` (standard library only, no `binaryninja` imports);
`plugin_devkit/bn_adapter.py` and `plugin_devkit/plugin.py` connect them to Binary Ninja. The
tests run against the fake modules in `tests/fake_binaryninja/`, so no Binary Ninja installation
is needed:

```sh
python -m pip install pytest "coverage[toml]"
python -m coverage run -m pytest tests/ -v
python -m coverage report
```

These are the commands CI runs; `coverage report` fails below 90% line and branch coverage of
`plugin_devkit/core/`. The test suite includes seeded fuzz runs of every parser, known-answer tests
written for it (the CommonMark image and block rules, git object ids, ref name rules and pack and
reftable formats; every fixture is generated by the tests), cross-checks
against the real `git` executable when `PLUGIN_DEVKIT_REAL_BINARIES=1`, and runs of the generated
scaffolds' own test suites.

Tests that depend on the machine are skipped unless their variable is set:

| Variable | Effect |
| --- | --- |
| `PLUGIN_DEVKIT_REAL_BINARIES=1` | Also run the cross-checks against the system `git` (packs, reftables, shallow clones) |
| `BN_PYTHON_API=<folder>` | The folder that contains `binaryninja/` of a Binary Ninja installation, for the checks of the fake API against the real one (otherwise the usual install folders are tried; skipped when none is found) |

## License

Third-party notice: `.github/workflows/release.yml` is the release workflow of
[Vector35/sample_plugin](https://github.com/Vector35/sample_plugin) by Vector 35, copied
unmodified as that repository's README invites; Vector35/sample_plugin is released under the MIT
license. No other file in this repository comes from another project.

MIT, see [LICENSE](LICENSE).
