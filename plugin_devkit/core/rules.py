"""The catalogue of rule codes every checker can emit, with their fixed severity."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .issues import ERROR, INFO, WARNING

__all__ = ["CHECKERS", "RULES", "RULES_BY_CODE", "Rule"]

CHECKERS: tuple[str, ...] = ("manifest", "requirements", "files", "readme", "release")


@dataclass(frozen=True)
class Rule:
    code: str
    severity: str
    checker: str  # one of CHECKERS
    summary: str


RULES: tuple[Rule, ...] = (
    # plugin.json schema
    Rule("manifest-not-object", ERROR, "manifest", "plugin.json is not a JSON object"),
    Rule("manifest-too-complex", WARNING, "manifest", "the manifest exceeds the size or nesting caps"),
    Rule("legacy-plugin-nesting", ERROR, "manifest", 'the metadata is nested in a top-level "plugin" object (version 1)'),
    Rule("invalid-key", ERROR, "manifest", "a manifest key is not a string"),
    Rule("missing-key", ERROR, "manifest", "a key the Extension Manager or the release action requires is missing"),
    Rule("metadata-version-missing", WARNING, "manifest", "pluginmetadataversion is missing (2 is assumed)"),
    Rule("recommended-key-missing", WARNING, "manifest", "type or platforms is missing (a default is assumed)"),
    Rule("deprecated-key-spelling", WARNING, "manifest", "minimumBinaryNinjaVersion is spelled the old way"),
    Rule("unknown-key", WARNING, "manifest", "a key that metadata version 2 does not define"),
    Rule("wrong-type", ERROR, "manifest", "a value has the wrong JSON type"),
    Rule("wrong-type-ignored", WARNING, "manifest", "an ignored field (installinstructions, dependencies) has the wrong type"),
    Rule("list-too-long", WARNING, "manifest", "a list, object or README link, image or definition set exceeds its item cap; the rest was not checked"),
    Rule("metadata-version", ERROR, "manifest", "pluginmetadataversion is not 2"),
    Rule("name-empty", ERROR, "manifest", "name is empty"),
    Rule("name-too-long", ERROR, "manifest", "name is longer than 64 characters"),
    Rule("name-whitespace", WARNING, "manifest", "name has leading or trailing whitespace"),
    Rule("name-control-chars", ERROR, "manifest", "name contains control or bidi characters"),
    Rule("name-forbidden-word", WARNING, "manifest", 'name uses the word "Binary Ninja", "Binja", "plugin" or "extension"'),
    Rule("type-empty", WARNING, "manifest", "type lists no plugin type"),
    Rule("type-invalid", WARNING, "manifest", "type has a value other than core, ui, architecture, binaryview, helper, sync"),
    Rule("type-duplicate", WARNING, "manifest", "type repeats a value"),
    Rule("api-invalid", ERROR, "manifest", 'api is not ["python3"]'),
    Rule("api-python2", ERROR, "manifest", "api lists python2"),
    Rule("api-duplicate", WARNING, "manifest", "api repeats python3"),
    Rule("description-empty", ERROR, "manifest", "description is empty"),
    Rule("description-too-long", ERROR, "manifest", "description is longer than 256 characters"),
    Rule("description-multiline", WARNING, "manifest", "description contains line breaks"),
    Rule("description-control-chars", WARNING, "manifest", "description contains control or bidi characters"),
    Rule("longdescription-displayed", INFO, "manifest", "longdescription has 100 or more characters, so it is shown instead of README.md"),
    Rule("longdescription-short", INFO, "manifest", "longdescription has 1 to 99 characters, so README.md is shown instead"),
    Rule("license-missing-key", ERROR, "manifest", "license lacks name or text"),
    Rule("license-unknown-key", WARNING, "manifest", "license has a key other than name and text"),
    Rule("license-name-empty", ERROR, "manifest", "license.name is empty"),
    Rule("license-name-too-long", ERROR, "manifest", "license.name is longer than 128 characters"),
    Rule("license-text-empty", ERROR, "manifest", "license.text is empty"),
    Rule("platforms-empty", WARNING, "manifest", "platforms lists no platform"),
    Rule("platforms-invalid", WARNING, "manifest", "platforms has a value other than Darwin, Linux, Windows"),
    Rule("platforms-duplicate", WARNING, "manifest", "platforms repeats a value"),
    Rule("installinstructions-invalid-key", WARNING, "manifest", "installinstructions has a key that is not a platform"),
    Rule("installinstructions-unlisted-platform", INFO, "manifest", "installinstructions names a platform that platforms lacks"),
    Rule(
        "obsolete-installinstructions",
        INFO,
        "manifest",
        "installinstructions has text other than the Extension Manager sentence, which is not shown since Binary Ninja 4.1",
    ),
    Rule("dependencies-invalid-key", WARNING, "manifest", "dependencies has a key other than pip, apt, installers, other"),
    Rule("version-invalid", ERROR, "manifest", "version is not a version string"),
    Rule("version-too-long", ERROR, "manifest", "version is longer than 16 characters"),
    Rule("version-format", WARNING, "manifest", "version is not in MAJOR.MINOR[.PATCH] form"),
    Rule("author-empty", ERROR, "manifest", "author is empty"),
    Rule("author-too-long", ERROR, "manifest", "author is longer than 128 characters"),
    Rule("author-control-chars", WARNING, "manifest", "author contains control or bidi characters"),
    Rule("minimum-version-invalid", ERROR, "manifest", "minimumbinaryninjaversion is negative"),
    Rule("minimum-version-suspicious", WARNING, "manifest", "minimumbinaryninjaversion is not a realistic build number"),
    Rule("maximum-version-invalid", ERROR, "manifest", "maximumbinaryninjaversion is negative"),
    Rule("maximum-version-suspicious", WARNING, "manifest", "maximumbinaryninjaversion is not a realistic build number"),
    Rule("version-range-invalid", ERROR, "manifest", "maximumbinaryninjaversion is below minimumbinaryninjaversion"),
    Rule("minimum-version-newer", WARNING, "manifest", "the running Binary Ninja is older than minimumbinaryninjaversion"),
    Rule("maximum-version-older", WARNING, "manifest", "the running Binary Ninja is newer than maximumbinaryninjaversion"),
    Rule("invalid-unicode", ERROR, "manifest", "a string contains unpaired surrogates"),
    Rule("license-file-missing", ERROR, "manifest", "there is no LICENSE file"),
    Rule("license-file-empty", ERROR, "manifest", "the LICENSE file is empty"),
    Rule("license-mismatch", ERROR, "manifest", "license.text differs from the LICENSE file"),
    Rule("license-whitespace", WARNING, "manifest", "license.text differs from LICENSE only in whitespace"),
    Rule("license-name-mismatch", WARNING, "manifest", "license.name names a license or version whose text LICENSE lacks"),
    Rule("license-name-not-spdx", INFO, "manifest", "license.name is not written as an SPDX license expression"),
    Rule("readme-missing", WARNING, "manifest", "no README.md, and longdescription is too short to be shown"),
    Rule("image-empty-url", ERROR, "manifest", "an image has an empty URL"),
    Rule("image-relative", ERROR, "manifest", "an image uses a relative URL"),
    Rule("image-local-path", ERROR, "manifest", "an image points at a local file"),
    Rule("image-unsupported-scheme", ERROR, "manifest", "an image uses a scheme other than https, http or data"),
    Rule("image-insecure", WARNING, "manifest", "an image uses http://"),
    Rule("image-github-page", WARNING, "manifest", "an image points at a GitHub blob or tree page instead of the file"),
    Rule("image-gif", WARNING, "manifest", "an image is a GIF, of which only the first frame is shown"),
    Rule("image-lazy-only", WARNING, "manifest", "an <img> has data-src but no src"),
    Rule("link-relative", WARNING, "manifest", "a link uses a relative URL or a local file"),
    Rule("issues-truncated", INFO, "manifest", "more findings than the report cap"),
    # requirements.txt
    Rule("requirements-invalid", ERROR, "requirements", "a line of requirements.txt is not a valid requirement"),
    Rule("requirements-unsupported-option", WARNING, "requirements", "requirements.txt uses a pip option, local path or VCS URL"),
    Rule("requirements-binaryninja", ERROR, "requirements", "requirements.txt lists binaryninja or binaryninjaui"),
    Rule("requirements-encoding", WARNING, "requirements", "requirements.txt is not plain UTF-8"),
    Rule("dependencies-pip-mismatch", WARNING, "requirements", "dependencies.pip and requirements.txt list different packages"),
    # reading the plugin folder
    Rule("folder-missing", ERROR, "files", "the plugin folder does not exist"),
    Rule("manifest-missing", ERROR, "files", "plugin.json does not exist"),
    Rule("manifest-invalid-json", ERROR, "files", "plugin.json is not valid UTF-8 JSON"),
    Rule("manifest-bom", WARNING, "files", "plugin.json starts with a byte order mark"),
    Rule("manifest-duplicate-key", ERROR, "files", "plugin.json repeats a key within one object"),
    Rule("file-too-large", ERROR, "files", "a file exceeds its size cap"),
    Rule("file-unreadable", ERROR, "files", "a file cannot be read"),
    Rule("file-encoding", WARNING, "files", "a text file is not UTF-8"),
    Rule("file-name-case", WARNING, "files", "a file name differs from the expected one only by case"),
    Rule("license-file-name", WARNING, "files", "the license file is not named LICENSE"),
    # README.md
    Rule("readme-invalid", ERROR, "readme", "the README is not text"),
    Rule("readme-empty", ERROR, "readme", "the README is empty"),
    Rule("readme-truncated", WARNING, "readme", "the README exceeds the size or heading cap; the rest was not checked"),
    Rule("readme-no-heading", WARNING, "readme", "the README has no heading"),
    Rule("readme-title-binary-ninja", WARNING, "readme", 'the first heading contains "Binary Ninja"'),
    Rule("readme-no-usage", WARNING, "readme", "the README has no usage section"),
    Rule("readme-no-license", WARNING, "readme", "the README has no license section"),
    # release readiness
    Rule("release-not-directory", ERROR, "release", "the repository path is not a directory"),
    Rule("release-no-readme", ERROR, "release", "README.md does not exist"),
    Rule("release-no-entry-point", ERROR, "release", "__init__.py does not exist"),
    Rule("release-no-workflow", WARNING, "release", "no release workflow, so releases must be made by hand"),
    Rule("release-workflows-truncated", WARNING, "release", "more workflow files than the scan cap; the rest was not read"),
    Rule("release-workflow-empty", WARNING, "release", "release.yml (or release.yaml) is empty"),
    Rule("release-workflow-manifest-path", INFO, "release", "the release workflow releases a plugin.json in another folder"),
    Rule("release-not-git", ERROR, "release", "the folder is not inside a git repository"),
    Rule("release-git-error", ERROR, "release", "the git repository files are malformed or unreadable"),
    Rule("release-git-ref-ignored", WARNING, "release", "a broken tag ref was ignored"),
    Rule("release-tag-skipped", INFO, "release", "no valid version, so no tag was checked"),
    Rule("release-version-refused", ERROR, "release", "the release action and server refuse the version form"),
    Rule("release-tag-missing", ERROR, "release", "no git tag releases the plugin.json version"),
    Rule("release-tag-misnamed", WARNING, "release", "a version-named tag carries a plugin.json with another version"),
    Rule("release-tags-truncated", INFO, "release", "more tags than the scan cap; only the newest version tags were checked"),
    Rule("release-tag-pending", INFO, "release", "the release workflow will create the tag for the version"),
    Rule("release-tags-incomplete", INFO, "release", "a shallow or tagless clone may lack the tags of earlier releases"),
    Rule("release-tag-unverified", INFO, "release", "the version tag could not be compared with HEAD"),
    Rule("release-tag-unresolved", WARNING, "release", "a tag's objects are malformed"),
    Rule("release-objects-truncated", WARNING, "release", "packs or alternates past the read caps were not read"),
    Rule("release-tag-not-head", WARNING, "release", "the version tag does not point at HEAD"),
    Rule("release-version-reused", ERROR, "release", "the version was already released, and HEAD has newer commits"),
    Rule("release-next-bump", INFO, "release", "the release workflow will publish HEAD as the next version"),
    Rule("release-version-behind-tag", ERROR, "release", "a git tag has released a newer version than plugin.json"),
    Rule("release-readme-changed", INFO, "release", "README.md differs from the one at the latest release tag"),
)

RULES_BY_CODE: Mapping[str, Rule] = MappingProxyType({rule.code: rule for rule in RULES})
