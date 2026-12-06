# Click baseline for the hackathon

The starter repository is `pallets/click`, release 8.5.1, commit
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. The commit was checked against
the dereferenced release tag, and the repository was exported with `git archive`
to exclude Git metadata. The ignored checkout is `clones/click`.

The baseline image is defined by `docker/click-baseline.Dockerfile`. On the
tested Docker Desktop host, the built image ID was
`sha256:f0ac20bde62279a4c21c87bd8abcdea43374a94d9cd4616d9ad06cd99cb5dea7`.
It provisions `less`, pytest, flit-core and the build frontend. The base image
and dependency ranges are not locked; record a new image ID after rebuilding.

The container had no network, a read-only root and input mount, a non-root UID,
no Linux capabilities, and bounded CPU, memory and processes. In a writable
temporary filesystem it ran `python -m build --no-isolation`, installed the
resulting wheel without network or dependencies, and then ran
`PYTHONPATH=/tmp/site python -m pytest -q -p no:cacheprovider`. Pytest plugin
autoload was disabled. Click's own default configuration deselects stress tests.

The run built the source and wheel and reported **2434 passed, 24 skipped,
31000 deselected, 1 xfailed**. The earlier image lacked `less`; its run
reported 24 pager failures. Both unedited logs are retained locally at
`outputs/click-baseline/baseline.log` and
`outputs/click-baseline/baseline-with-less.log`. These ignored files must be
retained with submission evidence if required. This is not a Harbor validation.

Harbor 0.25.0 was installed in the ignored `tmp/harbor-venv` environment, and
`pip check` reported no broken requirements. The pinned top-level requirement
is in `requirements-harbor.txt`; transitive dependencies are not locked.

The static repository intelligence engine analyzed the checkout without
importing its code: 91 Python files, 91 modules, 167 internal dependency
edges, 17 ranked candidates and no analysis warnings. These are structural
results, not runtime-impact or task-validity claims.
