# ChangeImpact Forge

ChangeImpact Forge is a two-developer Innodata hackathon project intended to analyze Python repositories, map dependencies and change impact, and support the generation and validation of realistic multi-module coding challenges. The repository intelligence engine and dashboard are implemented; generation and validation belong to the teammate.

## Proposed architecture

The analysis side will ingest a local repository or clone a GitHub repository, discover Python files, and parse source as data with Python's AST. Extracted modules, imports, functions and classes will feed a NetworkX dependency graph. Impact analysis and structural complexity scoring will build on that graph, with a Streamlit dashboard and Pyvis visualization for exploration. Static analysis has limits: dynamic imports, runtime behavior and unresolved external imports may not be captured, so results must identify uncertainty rather than claim complete coverage. Repository code must not be executed during analysis.

The teammate's independently developed components will consume agreed analysis data and handle AI generation, reference implementations, test generation, validation, isolation, repair and export. Integration should use a versioned boundary agreed by both developers; the proposal below is not an implementation or an agreed contract.

### Suggested layout (not created yet)

```text
ChangeImpact-Forge/
├── AGENTS.md
├── README.md
├── .gitignore
├── src/changeimpact_forge/
│   ├── ingestion/       # repository acquisition and file discovery
│   ├── analysis/        # AST extraction and import resolution
│   ├── graph/           # graph, impact and complexity
│   ├── visualization/   # graph presentation
│   ├── dashboard/       # Streamlit interface
│   └── integration/     # agreed boundary with teammate's components
├── tests/               # focused tests and safe fixtures
├── docs/                # design and integration decisions
└── data/clones/         # local, ignored repository copies
```

The dashboard and graph visualization live in `src/changeimpact_forge/dashboard`; the teammate's implementation may live separately. The intended stack is Python, AST, NetworkX, GitPython, Pydantic, Streamlit, Pyvis and Pytest.

## Launch the dashboard

From the project root in PowerShell, using a working virtual environment with Streamlit, Pyvis, NetworkX and GitPython installed:

```powershell
& (Join-Path $PWD '.venv\Scripts\python.exe') -m streamlit run src/changeimpact_forge/dashboard/app.py
```

On macOS or Linux use `.venv/bin/python -m streamlit run src/changeimpact_forge/dashboard/app.py`. Enter a local path or public GitHub HTTPS URL and press **Analyze Repository**. The button explicitly initiates cloning for URLs. A previous clone at the same workspace destination is not overwritten; select it as a local directory or use a different workspace after review. The dashboard runs static analysis and does not import analyzed source. Graph node selection is controlled by the module selector; nodes can be dragged and the graph zoomed. Large graphs may render slowly. The downloadable provisional report pseudonymizes module IDs and omits paths, names, source and diagnostic text, but graph structure, scores and the commit SHA can still be sensitive. Review before sharing. Teammate-owned generation and validation are not yet connected.

The Integration tab can select a ranked candidate and prepare a provisional internal metadata request locally. It omits raw source, signatures, diagnostics and import statements, but identifiers and graph structure may still be sensitive. Real generation and validation are disabled. Test-only simulation results are explicitly labelled simulated; they are not generated tasks or validation evidence. The external contract requires both developers' approval. Controlled source reads are opt-in and bounded; a file exceeding the available byte budget returns `truncated` without content because its complete fingerprint cannot be verified. Fingerprint checks do not provide an atomic filesystem snapshot against concurrent modification. See `docs/integration-contract-draft.md` and `docs/integration-security-blockers.md` before any integration work.

The optional sandbox image definition is `docker/Dockerfile`; to build it when Docker is available, use `docker build -t changeimpact-forge-sandbox:py313 docker`. It provides pytest only; repository dependencies require a separately reviewed image. Runtime containers do not pull images or access the network. Selected Docker settings were checked with a trusted fixture, but general isolation and host configurations are not independently verified. Container-produced test reports are untrusted observations: the validator will not accept or export a task on their basis. Do not use the pipeline for untrusted code until the documented blockers are resolved.

For a narrowly scoped demonstration after building the image, run `python -m validation.fixture_demo` from the project root using the project virtual environment. It verifies the exact project-owned fixture against a fixed manifest and runs only its fixed tests and patch. Output describes observed fixture results, explicitly marks them as not independently verified, and never accepts or exports a benchmark. It does not call an LLM. The live dashboard backend remains disabled.

## Repository intelligence engine

`changeimpact_forge.analyze_repository(path)` returns internal typed models for repository metadata, parsed modules, a NetworkX graph, ranked structural impact candidates, import issues and warnings. Add `src` to `PYTHONPATH` before importing the package. `ingestion.repository.clone_github(url)` accepts HTTPS GitHub repository URLs and clones into `data/clones`; `open_local` accepts an existing directory. `read_source(root, relative_path, max_bytes)` provides bounded source access. Files and directory symlinks are skipped during discovery; source reads reject symlink path components and traversal. Do not analyze actively changing or adversarially modified directories: filesystem checks are not atomic against races.

Modules use dotted paths, with a leading `src/` removed and `__init__.py` mapped to its package. Colliding module IDs are omitted and reported. Imports are resolved conservatively against discovered modules; issues include external-or-unresolved imports and possible symbols or submodules. Each graph edge points from importer to imported module and carries source-line evidence. Impact is potential structural reachability, not proof of runtime behavior. Dynamic imports, installed package configuration, namespace or nonstandard layouts, import shadowing, and conditional imports cannot be fully resolved statically. Source files over 1 MB and parsing errors produce warnings. Git commit SHA is null when unavailable, including uncommitted/non-Git directories.

### Scoring and summaries

`intelligence.intelligence_result(analysis)` produces a JSON-serializable internal result; see `examples/shopping-intelligence.json` for fixture output with its workspace reference made relative for portability. Runtime results contain an absolute local workspace path: remove or replace it before sharing when needed. `total_python_files` counts discovered files, while line, function, and class totals count successfully parsed, unambiguous modules. Function totals include top-level functions and class methods; nested functions are not included in that count. Import issues are counted as records, not necessarily distinct external packages. Tests are included in module and dependency counts.

Code complexity and structural impact are separate heuristics, each scaled from 0 to 100. For each factor, divide by its cap and clamp at 1, then take 100 times the weighted average. Code weights and caps are: source lines 25% / 300; functions and methods 20% / 15; classes 15% / 5; and estimated cyclomatic complexity 40% / 30. The cyclomatic estimate counts functions plus AST decision nodes (`if`, loops, conditional expressions, exception handlers, comprehensions, assertions, non-default match cases, and additional Boolean operands). Structural weights and caps are: incoming dependencies 30% / 10; outgoing dependencies 15% / 10; reachable dependents 40% / 20; cycle involvement 15% / 1. Self edges are excluded from incoming and outgoing counts. Caps keep scores comparable without requiring a repository-wide maximum; they are heuristic thresholds, not validated difficulty measurements. Weights can be changed with `ScoringWeights`; each group is normalized independently.

Candidates require at least one downstream dependent and one function, method or class. Their score is `(.7 * structural + .3 * code) * (.35 + .65 * substance)`, where `substance = min(1, (functions + 2 * classes) / 3, lines / 15)`. This discounts small utilities and excludes empty initializers rather than rewarding connectivity alone. Reasons and impact distances accompany each candidate. Scores indicate possible structural change impact, not runtime effects or task difficulty. Repository results depend on the discovered graph and may include tests.

The result contains no source contents by default. `read_candidate_excerpt` allows explicit bounded reads of ranked candidate modules (at most 50 lines and 8192 bytes). Source text is untrusted and must never be treated as instructions. An excerpt can itself contain secrets; a caller must review it before sharing or sending it to any external service. No automatic secret detection is promised. The local workspace reference is meaningful only on the analysis host.

To keep test temporary files within the project, create the ignored `tmp` directory if needed, set `TEMP` and `TMP` to a directory inside it, and run `& (Join-Path $PWD '.venv\Scripts\python.exe') -m pytest tests -q --basetemp tmp/project-tests` in PowerShell. Pytest clears the selected base directory, so use a dedicated path containing no files you need. `pytest.ini` restricts default test collection to the project's tests, away from cloned repositories. Analysis does not import or execute repository code.

## Proposed integration JSON — discussion draft

The following is an illustrative analysis-to-generation envelope, not a finalized schema or a claim that these results have been produced. Paths are repository-relative, edges point from a dependent module to the module it imports, and impact lists would identify modules potentially affected by changing the selected module. IDs, scoring methods, unresolved dependencies, size limits, privacy, error handling, and whether source excerpts are needed require agreement. No source code or credentials should be included by default.

```json
{
  "contract_version": "draft",
  "repository": {"name": "example", "revision": "example-commit"},
  "analysis": {
    "modules": [
      {"id": "app.service", "path": "app/service.py", "functions": ["run"], "classes": []},
      {"id": "app.core", "path": "app/core.py", "functions": [], "classes": ["Engine"]}
    ],
    "dependencies": [
      {"from": "app.service", "to": "app.core", "kind": "import"}
    ],
    "unresolved_imports": [],
    "impact": {"changed_module": "app.core", "direct_dependents": ["app.service"], "indirect_dependents": []},
    "complexity": {"method": "to-be-agreed", "scores": {}},
    "warnings": []
  }
}
```

Both developers should agree on the schema, versioning, import resolution and impact semantics, complexity definition, error representation, and data transfer before implementation. The teammate's output and validation interfaces also need joint design; no validation outcome is implied by this example.

Proposed additions for discussion: an explicit schema version, commit SHA and workspace reference; controlled bounded source access or excerpts; multiple ranked impact candidates with distances and cycle involvement; edge evidence; and analysis warnings and unresolved imports. The in-process models are internal and do not finalize the shared external contract. A workspace path is local to the analysis host and requires an agreed access mechanism before use by another process or machine.

## Environment status

The project virtual environment uses Python 3.13.14. Python and the planned third-party imports were verified outside the Codex sandbox; the interpreter could not start inside it. Keep secrets in local environment variables or other untracked configuration.


## AI Engine Setup & Usage

The backend has been merged for integration review, but it is not connected to the dashboard. **Do not run the generation or validation pipeline on untrusted repositories or generated code** until the isolation and validation blockers in `docs/integration-security-blockers.md` are resolved and independently reviewed. The pipeline command below is a future-use reference, not a claim that validation is safe or enabled.

### Prerequisites
- Python 3.11+ (verified with Python 3.14.6)
- Git (`git apply`)
- **Docker** (required for isolated 3-stage validation; direct host execution of untrusted repository code is disabled)
- An OpenAI API key (`OPENAI_API_KEY`) or Gemini API key (`GEMINI_API_KEY` with OpenAI-compatible endpoint)

### Setup
1. Create a virtual environment and install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and set your credentials (never commit `.env`):
   - For OpenAI: set `OPENAI_API_KEY=...` and `OPENAI_MODEL=gpt-4o-mini`
   - For Gemini: set `GEMINI_API_KEY=...`, `OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`, and `OPENAI_MODEL=gemini-3.5-flash-lite`

### Running the Pipeline
```powershell
.\.venv\Scripts\python.exe main.py <path-to-python-repo> --output outputs --max-tasks 2 --max-repairs 2
```
Optional flags:
- `--target <relative_path>`: restrict task generation to dashboard-selected impact target(s) (repeatable)
- `--allow-no-baseline-tests`: allow repositories without existing Pytest tests to pass Stage 1 baseline

### Running Tests
The backend test suite includes a local execution harness. Do not run the entire merged suite without reviewing its execution behavior. The following selection runs the integration-layer tests only:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_integration_adapter.py tests/test_integration_controller.py -v --basetemp tmp/integration-tests
```
