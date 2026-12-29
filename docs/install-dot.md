# Portable skill and installation

The runtime bundle is independent of the engineering checkout. It contains the
ordinary DOCX/TeX packet workflow, selected synthetic checks, scripts,
schemas, filters and static resources. The standalone artifact validator
uses the exact reader `redteam/extract_docx.py`. Other files from that
directory are excluded. Included checks build temporary anonymous inputs.
User inputs, generated runs, credentials, historical case data and
development-only benchmark builders remain outside the runtime package.

## Check a relocated copy

The optional test pins in `requirements-test.txt` and the bundled
`pytest.ini` support checking the included synthetic cases from the package
root. Use a separate test environment. Run the discovery check and the included
tests on a scratch copy.

```sh
python -B -m pytest -q -p no:cacheprovider --collect-only tests
python -B -m pytest -q -p no:cacheprovider tests
```

The packaged checks cover a subset of the engineering suite. They do
not authorize installation, native acceptance or a release.

## Prepare the runtime

The [layout review tools](layout-review.md) use the runtime dependencies.
Only the PDF engine hit test needs the optional `pypdfium2` version pinned in
`requirements-test.txt`. Without it the report still shows annotation geometry
and marks engine hits untested. The Windows export uses an existing Parallels
installation and Windows Word. It never installs editors or starts a VM.

This release is validated with Python 3.12 on Linux. Other Python/platform
combinations are not certified by this check. Create a project-local virtual
environment outside the installed skill directory and install the exact pins:

```sh
python3.12 -m venv /absolute/thesis-runtime-venv
/absolute/thesis-runtime-venv/bin/python -m pip install -r /absolute/skill/requirements-runtime.txt
/absolute/thesis-runtime-venv/bin/python /absolute/skill/scripts/skill_runtime.py --request docx
```

The probe runs only executable version queries, never a model, conversion or
render. Missing Pandoc blocks TEX but not ordinary DOCX packets. LibreOffice
and Poppler are optional native rendering capabilities. The package does not
install OS applications or supply fonts. WPS, image viewing and independent
internal tasks require actual tools exposed by the current host. A tool path
is not proof that a document has passed visual acceptance.

For the optional 2025 journal-identifier workflow, use `--request tex`
for external CSL JSON. Use `--request article_bibtex` for BibTeX databases
and `--request article_xdata` for the bounded BibLaTeX inheritance case.
The latter two requests check native BibTeX. The inheritance request also
checks the actual resolution flags with `--version` and requires a matching
stable Biber banner (2.23 or later). A successful plain version query on
2.20 cannot establish support for `--dieonwarning`. The tested diagnostic
used BibTeX 0.99d and Biber 2.24. Only the actual conversion validates the
database, inherited values and warnings. Other conversions do not depend on
these optional executables. Keep the school edition unchanged.

## Recover an existing startup checkpoint

If the original mount is gone, [restore the latest protected same-campaign checkpoint](durable-checkpoint.md) first. A hash alone cannot reconstruct missing bytes.

Before reopening or re-running an existing project, run the read-only guard
from the complete selected skill using its pinned Python environment:

```sh
/absolute/thesis-runtime-venv/bin/python /absolute/skill/scripts/startup_readiness.py \
  --manifest-sha256 APPROVED_BUNDLE_MANIFEST_SHA256 \
  --campaign /absolute/existing-campaign --campaign-id EXISTING_CAMPAIGN_UUID \
  --ledger-sha256 CURRENT_AUTHORITATIVE_LEDGER_SHA256 --phase prepare
```

Use `--installation-platform chatgpt` only for the observed installation
normalization documented below. For `--phase resume`, also supply the retained
`--work-dir` and its `--run-id`; for `--phase generate`, include both and the
stable `--operation-id`. Obtain the expected identifiers and digests from the
approved deployment/checkpoint records, not from the files being checked.
Do not substitute a repaired draft, archived ledger, source checkout, or a
new campaign. Exit 2 and a named blocker identify what must be restored.

This check does not create or reserve anything and never authorizes execution.
Use the authoritative session `status` / `next` followed by the usual bound
candidate reservation only when permitted. Ledger incompatibility must be
resolved by recovering a reviewed compatible runtime, not by editing ledger
JSON, resetting limits or replacing already charged operations. This released
budget authority understands v1 only; a separately reviewed v2 or v3 campaign
requires its own compatible authority even if the bundle label matches.
The guard does not weaken independent review, WPS, or Word release gates.

## Build and verify

```sh
python scripts/skill_bundle.py build --output /absolute/thesis-skill.zip
python /absolute/unpacked-skill/scripts/skill_bundle.py verify
```

The explicit file list in `skill-package.json` is authoritative. Archives are
reproducible and include per-file SHA256. This detects drift, not publisher
authenticity: compare the archive hash with the approved source delivery.
Runtime outputs and the virtual environment must live outside the bundle.

## Load in dot

Use the host's supported personal-skill installation flow. On a host exposing
personal-skills management, save the complete verified skill in its managed
personal-skills checkout and verify synchronization through that flow. Do not
copy files to a guessed global skills path or treat a source push as a skill
installation. When the host does not expose an installation interface, report
installation as pending, while separately stating whether the current
conversation can explicitly read `SKILL.md` and execute the local scripts.

After a supported ChatGPT installation, the service may normalize
`agents/openai.yaml` and add its default `assets/icon.svg`. Use
`python /absolute/installed-skill/scripts/skill_bundle.py verify
--installation-platform chatgpt` only for this installation check. This explicit
adapter recognizes one exact observed pair: the original descriptor hash/size,
the complete normalized descriptor hash, and the complete default icon hash.
It records both accepted differences. Unknown UI fields, a changed icon,
additional files, missing resources and any code difference remain blocked.
The default `verify` mode remains byte-exact and will report these differences.

A successful adapted check means exact declared payload plus that explicitly
recorded UI pair; it does not mean every installed byte equals the archive.
Nor do recognized bytes authenticate platform origin or prove registration.
Verify the supported installation's actual registered entry separately, then
freeze the installed runtime fingerprint before starting a business run.
A changed platform normalization requires fresh inspection, not a broader
ignore rule or a silently regenerated baseline.

The assistant should use the current conversation for semantics and its
supported internal tasks for independent review. It must not start another
engineering conversation or model CLI as an implicit execution backend.

Record three separate outcomes: source delivery, installed/loaded skill, and
an actual current-conversation run. None implies the other two. WPS scoped
acceptance is distinct from the unchanged formal Word release gate.


### Manual Google Drive handoff (opt-in)

Use [manual Drive recovery](manual-drive-checkpoint.md) when the owner has
approved a private Drive folder and a single independently retained steward
journal instead of running an online persistent vault. The workflow does not
grant authorization to take another attempt or write back a formal thesis.
