"""Pure-Python core of Author Devkit (standard library only, no binaryninja imports).

Modules: ``linter`` (plugin.json rules), ``licenses`` (license names) and ``spdx``
(the form of SPDX license expressions),
``requirements`` (requirements.txt), ``readme_checker``, ``release_checker``,
``scaffold`` (new plugin generator), ``repo`` (reading a plugin folder),
``gitrefs`` (git refs, including reftable, without a git executable),
``gitobjects`` (loose and packed git objects), ``markdown``, ``report`` (Markdown,
text, GitHub annotations and SARIF), ``rules`` (the rule catalogue) and ``cli``
(``python -m plugin_devkit.core.cli``).
"""
