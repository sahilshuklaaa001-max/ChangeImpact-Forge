# Harbor integration status

Harbor's separate verifier mode is a useful boundary, but its verifier parses
reward files produced inside the verifier environment. Code under test may
still affect that process and its files. A reward alone is not independent
evidence of correct regression and feature outcomes. Until the environment,
artifact transfer and report-integrity boundaries have been reviewed and
verified, do not execute generated tasks or mark a Harbor benchmark accepted.

`compliance.generation` can request five candidates from an explicitly
injected existing generator. Invoking it may make an LLM request. Eligibility
screening rejects unsupported categories, exact textual duplicates, wrong base
commits and absent review records; semantic duplicates and features already
present upstream still require documented review. These checks do not generate
solutions, execute tests, establish Harbor compatibility, validate task
outcomes or prove that a review record is truthful.

`compliance.harbor_exporter.export_task` creates a Harbor package from a clean
checkout of the pinned commit and explicitly reviewed local task files. The
exporter is not connected to the live dashboard. A separate CLI can prepare
generated drafts and export them after documented review. It does not run
Harbor or establish benchmark acceptance. Generated packages go under the
ignored `generated/` directory.

### Generated candidate workflow

The project virtual environment needs the dependencies in `requirements.txt`.
The existing client accepts `OPENAI_API_KEY` or `GEMINI_API_KEY`, and optional
`OPENAI_MODEL` and `OPENAI_BASE_URL` settings in the environment or ignored
`.env`. A compatible endpoint must support the client's structured responses.
The following generation command makes model requests and may incur charges;
run it only after the project owner has explicitly approved those calls:

```powershell
.\.venv\Scripts\python.exe -m compliance.cli generate --batch click-run-1 --allow-model-calls --max-attempts 2
```

It verifies the Click checkout and source fingerprints, selects manageable
connected modules from the ranked dependency graph, and statically extracts
public function signatures, documentation, dependency call evidence and
matching test excerpts. Reusable rules identify possible API extension points;
they do not establish that a proposed feature is novel. The existing client
generates a short batch of parameter-extension proposals and rejects unsupported
IDs, existing parameters, duplicate ideas and non-concrete examples before
requesting any patches. A batch with fewer than five screened candidates fails
closed. It then requests focused exact-text edits,
checks Python syntax, new undefined names and some incorrect local calls, and
generates a separate test module. Obvious base-repository collection-time import
problems are rejected. Bounded retries include specific static-review feedback;
a failed batch is rejected. This is not automatic Harbor-driven repair. The
command saves unvalidated task content in the ignored
`generated/batches/click-run-1/` directory; review it before sharing.

Review each draft's requirements, patch and tests, compare it with the current
upstream code and the other drafts, and fill in `reviews.json` with the exact
upstream revision and a substantive rationale. Keep the generated draft hash
unchanged. Record reviewed existing-test selectors in `regression_nodes.json`.
Then assemble packages without running their contents:

```powershell
.\.venv\Scripts\python.exe -m compliance.cli export --batch click-run-1
```

The exporter rejects missing reviews, changed draft hashes, invalid categories,
exact or highly overlapping text, unsafe paths, and missing regression
selectors. Lexical checks cannot prove semantic diversity or upstream novelty;
those claims depend on human review and are not automatically verified.
Export does not execute Harbor, run tests or mark any candidate accepted.
Harbor execution of generated code and independent verifier integrity remain
blocked pending a separate safety review. Five accepted tasks have not yet been
generated or validated.

The static screens are conservative heuristics: they cannot resolve all
dynamic names or function calls, prove patch completeness, confirm that a test
will collect, or establish that a failure reflects the requested behavior.
Human review and isolated execution remain necessary. The local 7B model's
pilot proposals repeated existing wrapping behavior or invented nonexistent
interfaces; those proposals were rejected and no Harbor result is claimed for
them.

The repository-grounded 7B pilot found one bounded function/dependency lead and
generated three short proposals. Human review rejected them: a one-line limit
had a two-line expected output, a placeholder example exceeded its stated width,
and ANSI stripping was already available through Click's `unstyle` API. The
screen is not an automated proof of novelty or correctness; no proposed patch
was generated and no new Harbor trial was run. The local evidence is retained
in the ignored `outputs/ollama-grounded/` directory.

The widened, bounded static extractor finds 21 function and method dependency
leads in the pinned checkout across formatting, utilities, exceptions, and
decorators. These are structural leads, not verified novel features or tasks.
Proposal screening and human review remain mandatory; a matching test symbol
is context, not proof that it exercises the selected API. The 14B quantized
model is a local experiment; its model output and timing belong in ignored
experiment evidence, and no Harbor success is implied by discovery.

The dashboard draft-only workflow was tried once with the existing local
Qwen2.5-Coder 14B Q3 model and the pinned Click formatting/text-wrapper pair.
It returned an unvalidated draft in 255.2 seconds, but review rejected the
patch: it added an argument without passing or implementing the requested tab
expansion or validation. Generated tests also contained expected lines wider
than their stated wrap width. No generated code was executed and no Harbor
validation was run. Inputs and the draft are retained locally under ignored
`outputs/dashboard-live-attempt/`; they are not a validated task.

The five task fixtures under `fixtures/harbor/codex-*` were authored with Codex
assistance, not produced autonomously by the generation pipeline. Their
instructions, reference patches, feature tests and regression selectors are
the reproducible inputs; generated Harbor packages and raw trial logs remain
in ignored `generated/harbor/` and `outputs/harbor/` directories.

To generate unvalidated drafts from one to five user-supplied, repository-
grounded specifications, place a JSON list of `GeneratedTask` objects inside
the project, with `task_id`, `title`, `description`, `category` (feature_addition
or api_evolution), two connected `affected_files`, and at least two
`acceptance_criteria`. Leave patch, tests, validation and status at their
defaults. With an explicitly configured model, run:

```powershell
.\.venv\Scripts\python.exe -m compliance.cli generate --batch my-specs --specifications path/to/specifications.json --allow-model-calls
```

This can incur model charges and must only be used with authorization. It
checks the pinned checkout, source fingerprints and analyzed dependency edges,
then uses the existing focused solution and independent test generators. A
successful run saves the input, its digest, provenance, unvalidated drafts,
and review templates in the batch directory. Novelty, semantic correctness,
security review and real Harbor execution remain separate requirements. The
existing reviewed batch exporter requires exactly five drafts and reviewed
regression selectors. The focused generator currently requires each complete
target source file to fit within 24,000 characters; specs targeting larger
modules fail closed.

The local Qwen2.5-Coder 14B Q3 experiment produced 13 short proposals across
four calls (about 9 minutes 32 seconds of measured calls). All failed manual
review: examples contradicted width or line limits, described existing
behavior, or did not justify changes to the connected dependency. The final
automatic width screen was over-conservative for an intentionally unbroken
word; it was adjusted afterward, but that proposal still failed upstream and
dependency review. Raw model responses and review reasons are retained in
ignored `outputs/ollama-14b-grounded*` directories. No model-generated patch
or feature test was approved, and no new nop or oracle validation was run.

For the reviewed fixture, from the project root with the pinned Click checkout
at `clones/click`, create a new package with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; from compliance.harbor_exporter import export_task; export_task(Path('clones/click'), Path('generated/harbor/click-prefix'), Path('fixtures/harbor/click-prefix'), ['src/click/utils.py', 'src/click/termui.py'])"
```

The destination must not already exist. With the separate Harbor 0.25.0
environment installed and Docker available, the reviewed fixture can be run
with the following commands. Configure temporary directories inside the
project and remove credential variables from the process environment first.

```powershell
.\tmp\harbor-venv\Scripts\harbor.exe run -p generated/harbor/click-prefix -a nop -e docker --ek auto_mounting=true -o outputs/harbor --job-name click-prefix-nop
.\tmp\harbor-venv\Scripts\harbor.exe run -p generated/harbor/click-prefix -a oracle -e docker --ek auto_mounting=true -o outputs/harbor --job-name click-prefix-oracle
```

The reviewed engineering fixture in `fixtures/harbor/click-prefix` adds a
prefix to `echo` and `secho`. It is a packaging exercise, not an automatically
generated submission task. It has four feature tests and seven regression
selectors (eight cases). The original full default Click suite was separately
run for the baseline; each fixture trial runs only the selected regressions.
The fetched upstream signatures were checked for this prefix at source revision
`08b803cf32ceb2ae6a772c62d5da42757a897d44`; this is a limited novelty review,
not proof against every upstream feature or pending change.

The fixture uses separate Harbor agent and verifier containers, a read-only
root, explicitly writable workspace and temporary mounts, non-root agent and
test processes, restricted capabilities, resource limits, and Harbor's
no-network policy. Only the two declared source files are transferred to the
fresh verifier workspace. On Docker Desktop for Windows, Harbor's Docker copy
could not read the tmpfs logs. The documented `--ek auto_mounting=true` option
binds project-local output folders instead. Treat those mounts and any contents
returned by code under test as untrusted. The verifier drops test subprocesses
to UID 65534 and records outcomes separately; Python tests and their JUnit
reports still run in the same process as the code under test. Thus results are
appropriate for the reviewed fixture, not independent evidence against
adversarial generated code. The live backend and existing independent
report-integrity gate remain disabled.

Real Harbor logs are retained under the ignored `outputs/harbor/` directory,
including unsuccessful infrastructure and patch-application trials. Results
must be checked for exceptions, agent exit codes and individual outcomes;
Harbor can report a numeric reward even when the oracle script failed.

For the same `generated/harbor/click-prefix-6` package, the completed nop trial
`outputs/harbor/click-prefix-nop-6` had reward 0.0 with eight regression
passes and four feature failures; oracle trial
`outputs/harbor/click-prefix-oracle-6` had reward 1.0 with eight regression
and four feature passes. Neither trial reported a Harbor exception. The nop
feature failures explicitly reported that the required prefix was absent.
These results apply only to this reviewed fixture and its selected regressions.
