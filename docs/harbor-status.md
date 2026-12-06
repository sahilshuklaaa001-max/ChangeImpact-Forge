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

There is no Harbor task exporter or nop/oracle evidence yet. The live dashboard
backend and the existing independent report-integrity gate remain disabled.
