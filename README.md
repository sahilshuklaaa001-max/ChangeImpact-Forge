# ChangeImpact Forge

ChangeImpact Forge is a two-developer Innodata hackathon project intended to analyze Python repositories, map dependencies and change impact, and support the generation and validation of realistic multi-module coding challenges. The static repository intelligence engine is the current milestone; generation and validation belong to the teammate.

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

This layout was approved; visualization, dashboard, integration, and docs directories are not yet implemented. The teammate's implementation may live separately. The intended stack is Python, AST, NetworkX, GitPython, Pydantic, Streamlit, Pyvis and Pytest.

## Repository intelligence engine

`changeimpact_forge.analyze_repository(path)` returns internal typed models for repository metadata, parsed modules, a NetworkX graph, ranked structural impact candidates, import issues and warnings. Add `src` to `PYTHONPATH` before importing the package. `ingestion.repository.clone_github(url)` accepts HTTPS GitHub repository URLs and clones into `data/clones`; `open_local` accepts an existing directory. `read_source(root, relative_path, max_bytes)` provides bounded source access. Files and directory symlinks are skipped during discovery; source reads reject symlink path components and traversal. Do not analyze actively changing or adversarially modified directories: filesystem checks are not atomic against races.

Modules use dotted paths, with a leading `src/` removed and `__init__.py` mapped to its package. Colliding module IDs are omitted and reported. Imports are resolved conservatively against discovered modules; issues include external-or-unresolved imports and possible symbols or submodules. Each graph edge points from importer to imported module and carries source-line evidence. Candidate rankings count reachable dependents, then direct dependents, with stable name ordering. Impact is potential structural reachability, not proof of runtime behavior. Dynamic imports, installed package configuration, namespace or nonstandard layouts, import shadowing, and conditional imports cannot be fully resolved statically. Source files over 1 MB and parsing errors produce warnings. Git commit SHA is null when unavailable, including uncommitted/non-Git directories. A live GitHub clone has not yet been verified.

To keep test temporary files within the project, create the ignored `tmp` directory if needed and run `& 'E:\Projects\ChangeImpact-Forge\.venv\Scripts\python.exe' -m pytest -q --basetemp tmp/milestone2-tests` in PowerShell. Pytest clears the selected base directory, so use a dedicated path containing no files you need. Analysis does not import or execute repository code.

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


## AI Engine Setup & Usage (`feature/ai-engine`)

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
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
