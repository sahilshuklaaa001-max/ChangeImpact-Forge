"""Streamlit application. All analyzed source is treated as data."""
from pathlib import Path
import sys
import json
import io
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st
import streamlit.components.v1 as components

from changeimpact_forge import analyze_repository
from changeimpact_forge.dashboard.helpers import prepare_graph, safe_export
from changeimpact_forge.graph.impact import impact_for
from changeimpact_forge.ingestion.repository import clone_github
from changeimpact_forge.intelligence import intelligence_result, scores
from changeimpact_forge.integration.adapter import prepare_request
from changeimpact_forge.integration.contracts import IntegrationResult
from changeimpact_forge.dashboard.live_drafts import generate_click_draft

st.set_page_config(page_title="ChangeImpact Forge", page_icon="◈", layout="wide", initial_sidebar_state="expanded")
st.markdown("""<style>
.stApp {background: #0b1421; color: #e8f0fa;}
[data-testid="stSidebar"] {background: #101e30; border-right: 1px solid #263b51;}
.block-container {padding-top: 2.5rem; max-width: 1500px;}
h1, h2, h3 {letter-spacing: -.025em;}
[data-testid="stMetric"] {background:#142438; border:1px solid #294057; border-radius:12px; padding: 15px 18px;}
[data-testid="stMetricLabel"] {color:#b5c8dc;}
div.stButton > button[kind="primary"] {background:#4ce0bb; color:#09231f; border:none; font-weight:700;}
.eyebrow {font-size:.74rem; letter-spacing:.15em; text-transform:uppercase; color:#52d9ba; font-weight:700;}
.muted {color:#9ab0c7; font-size:.96rem;}
</style>""", unsafe_allow_html=True)

with st.sidebar:
    st.markdown('<div class="eyebrow">ChangeImpact Forge</div>', unsafe_allow_html=True)
    st.header("Repository input")
    mode = st.radio("Source", ["Local directory", "Public GitHub URL"])
    location = st.text_input("Repository path" if mode == "Local directory" else "GitHub URL", placeholder="Enter a local path" if mode == "Local directory" else "https://github.com/owner/repository")
    submitted = st.button("Analyze Repository", type="primary", use_container_width=True)
    st.caption("Repository files are parsed as data. Analyzing a GitHub URL clones it only when you press the button.")
    st.divider()
    st.caption("STATIC INTELLIGENCE · PYTHON")

if submitted:
    st.session_state.pop("analysis", None)
    st.session_state.pop("integration_request", None)
    st.session_state.pop("integration_simulation", None)
    st.session_state.pop("live_click_draft", None)
    if not location.strip():
        st.error("Enter a repository path or GitHub URL to continue.")
    else:
        try:
            with st.spinner("Discovering modules and mapping dependencies…"):
                root = clone_github(location.strip()).root if mode == "Public GitHub URL" else Path(location.strip())
                st.session_state.analysis = analyze_repository(root)
        except Exception as exc:
            st.error("Analysis could not be completed. Check the input and access permissions.")
            st.code(f"{type(exc).__name__}: {exc}", language=None)

st.markdown('<div class="eyebrow">Repository intelligence / workspace</div>', unsafe_allow_html=True)
st.title("Understand change before it happens.")
st.markdown('<p class="muted">Explore dependencies, assess structural impact, and find connected change opportunities.</p>', unsafe_allow_html=True)

with st.expander("Validated Codex-assisted Click samples", expanded="analysis" not in st.session_state):
    st.caption("Reviewed sample results, not autonomous generation. Harbor outcomes apply to these fixtures and are not independent adversarial attestation.")
    samples = {
        "01 · Visible-width padding": ("codex-pad-lines", "codex-pad-lines"),
        "02 · Reject repeated options": ("codex-reject-repeated-option", "codex-reject-repeated-option-v2"),
        "03 · Context mapping lookup": ("codex-context-mapping", "codex-context-mapping"),
        "04 · Choice substring completion": ("codex-choice-substring", "codex-choice-substring-v2"),
        "05 · Aligned multiline errors": ("codex-aligned-errors", "codex-aligned-errors"),
    }
    chosen = st.selectbox("Sample task", list(samples))
    fixture_name, package_name = samples[chosen]
    project = Path(__file__).resolve().parents[3]
    fixture = project / "fixtures" / "harbor" / fixture_name
    try:
        evidence_bytes = (fixture / "validation-evidence.json").read_bytes()
        evidence = json.loads(evidence_bytes)
        col1, col2 = st.columns(2)
        col1.metric("Harbor nop reward", evidence["runs"]["nop"]["reward"])
        col2.metric("Harbor oracle reward", evidence["runs"]["oracle"]["reward"])
        with st.expander("Observed test outcomes"):
            st.json({agent: evidence["runs"][agent]["outcomes"] for agent in ("nop", "oracle")})
        for label, name, language in [("Specification", "instruction.md", "markdown"), ("Reference patch", "reference.patch", "diff"), ("Feature tests", "test_feature.py", "python"), ("Regression selectors", "pass_to_pass.json", "json")]:
            with st.expander(label):
                st.code((fixture / name).read_text(encoding="utf-8"), language=language)
        st.download_button("Download validation evidence", evidence_bytes, file_name=f"{fixture_name}-evidence.json", mime="application/json")
        package = project / "generated" / "harbor" / package_name
        if package.is_dir() and not package.is_symlink():
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(package.rglob("*")):
                    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(package.resolve()):
                        archive.write(path, path.relative_to(package).as_posix())
            st.download_button("Download Harbor task package", buffer.getvalue(), file_name=f"{fixture_name}.zip", mime="application/zip")
        else:
            st.caption("Package unavailable locally; regenerate it using the documented exporter.")
    except (OSError, ValueError, KeyError):
        st.warning("Sample artifacts or evidence are unavailable.")
    st.info("Experimental pinned Click draft generation uses an explicitly confirmed local service. A local-model trial produced an unvalidated draft that failed review. The shared backend and validation remain disabled. Simulated results are labelled when displayed.")

if "analysis" not in st.session_state:
    st.info("Choose a repository in the sidebar to begin. No repository code is executed.")
    st.stop()

result = st.session_state.analysis
data = intelligence_result(result)
summary = data["summary"]
metrics = scores(result.graph, result.modules)
st.success("Analysis complete · static Python inspection")
repo_col, sha_col = st.columns([2, 3])
repo_col.caption("REPOSITORY")
repo_col.text(result.repository.name)
sha_col.caption("COMMIT SHA")
sha_col.text(result.repository.commit_sha or "Unavailable · directory is not a committed Git repository")

overview, graph_tab, impact_tab, candidates_tab, integration_tab = st.tabs(["Overview", "Dependency graph", "Change impact", "Ranked candidates", "Integration"])
with overview:
    st.subheader("Repository overview")
    row = st.columns(6)
    for col, label, value in zip(row, ["Python files", "Source lines", "Functions & methods", "Classes", "Dependencies", "Cycles"], [summary["total_python_files"], summary["total_source_lines"], summary["total_functions_and_methods"], summary["total_classes"], summary["internal_dependencies"], len(summary["circular_dependency_groups"])]):
        col.metric(label, value)
    st.caption(f"{summary['parsed_modules']} modules parsed · {summary['external_or_unresolved_imports']} external or unresolved import records")
    st.info("Impact describes possible structural reachability, not observed runtime behavior. Dynamic and conditional imports may be incomplete; scores are heuristics, not task difficulty.")
    with st.expander(f"Analysis warnings ({len(result.warnings)}) and limitations", expanded=bool(result.warnings)):
        if result.warnings:
            for warning in result.warnings:
                st.text(warning)
        else:
            st.write("No parsing or discovery warnings were recorded.")
        st.caption("Source totals include only parsed, unambiguous modules. External and unresolved import records may include attributes; filesystem checks are not atomic against concurrent changes.")
        if result.unresolved_imports:
            st.caption("Import issues")
            st.dataframe(result.unresolved_imports, hide_index=True, use_container_width=True)

if result.modules:
    selected = st.selectbox("Inspect a module", sorted(result.modules), key="selected_module")
    impact = impact_for(result.graph, selected)
    with graph_tab:
        st.subheader("Dependency map")
        st.caption("Arrows point from the importing module to the imported module. Select a module above to highlight its dependents; drag nodes and zoom to explore.")
        scope = st.radio("Graph scope", ["Source only", "Full repository"], horizontal=True, key="graph_scope")
        focused = st.checkbox("Focus on selected module and its direct dependencies", key="graph_focused")
        if focused:
            st.caption("Focused view shows the selected module and modules it directly imports, within the chosen scope.")
        st.markdown("🟨 Selected　 🟩 Direct dependent　 🟪 Indirect dependent　 🔵 Low / medium impact　 🟠 High impact · node size increases with structural score")
        graph_view = prepare_graph(result, selected, include_all=scope == "Full repository", focused=focused)
        if not graph_view.nodes:
            st.info("No modules are visible in this view. Choose Full repository or another module.")
        else:
            components.html(graph_view.generate_html(), height=585, scrolling=False)
    with impact_tab:
        st.subheader("Change impact explorer")
        code, structural, direct, affected = st.columns(4)
        code.metric("Code complexity", f"{metrics[selected]['code_complexity']:.2f} / 100")
        structural.metric("Structural impact", f"{metrics[selected]['structural_impact']:.2f} / 100")
        direct.metric("Direct dependents", len(impact.direct_dependents))
        affected.metric("Potentially affected", len(impact.potentially_affected))
        st.caption("These are static indicators, not proof of runtime impact.")
        st.write("**Score measurements**")
        st.json(metrics[selected]["measurements"], expanded=True)
        st.caption("Code: lines 25% (cap 300), functions 20% (15), classes 15% (5), cyclomatic estimate 40% (30). Structural: incoming 30% (10), outgoing 15% (10), reachable dependents 40% (20), cycle 15% (yes/no). Each measure is capped and normalized before weighting.")
        st.write("**Dependency distances**")
        if impact.distances:
            st.dataframe([{"Module": n, "Distance": d, "Relationship": "Direct" if n in impact.direct_dependents else "Indirect"} for n, d in impact.distances.items()], hide_index=True, use_container_width=True)
        else:
            st.write("No downstream dependents were identified.")
        st.caption("Cycle involvement")
        st.text(", ".join(impact.circular_with) if impact.circular_with else "None detected")
else:
    with graph_tab:
        st.info("No parsable Python modules were found.")
    with impact_tab:
        st.info("No modules are available to inspect.")

with candidates_tab:
    st.subheader("Ranked change candidates")
    st.caption("Connected modules ranked by the engine's explainable structural and code heuristics.")
    if not result.candidates:
        st.info("No connected candidates met the ranking criteria.")
    for index, candidate in enumerate(result.candidates, 1):
        with st.container(border=True):
            a, b = st.columns([5, 1])
            a.text(f"{index:02d}  {candidate.module}")
            b.metric("Rank score", f"{candidate.ranking_score:.2f}")
            st.caption(f"Code {metrics[candidate.module]['code_complexity']:.2f} / 100 · Structural {metrics[candidate.module]['structural_impact']:.2f} / 100")
            for reason in candidate.explanation:
                st.text(reason)
            st.caption("Potentially affected modules")
            st.text(", ".join(candidate.potentially_affected) or "None")

with integration_tab:
    st.subheader("Integration readiness")
    st.write("Download a provisional, pseudonymized intelligence report. Module names, source content, paths, and diagnostic text are omitted; dependency structure and scores can still be sensitive.")
    st.download_button("Download intelligence JSON", safe_export(result), file_name="repository-intelligence.json", mime="application/json")
    st.divider()
    st.subheader("Task generation & validation")
    st.info("The shared backend and validation remain disabled pending contract approval and security review. The separate local Click draft workflow below does not execute or validate code.")
    if result.candidates:
        candidate_id = st.selectbox("Select a ranked impact candidate", [c.module for c in result.candidates], key="integration_candidate")
        if st.button("Prepare integration request"):
            try:
                st.session_state.integration_request = prepare_request(result, candidate_id)
                st.success("Provisional request prepared locally; no source was read or sent.")
            except ValueError:
                st.error("The selected candidate is not available in this analysis.")
        prepared = st.session_state.get("integration_request")
        if prepared is not None and prepared.selected_candidate != candidate_id:
            st.warning("The selection changed. Prepare a new request for this candidate.")
        st.button("Generate tasks", disabled=True, help="Real backend execution is disabled.")
        st.divider()
        st.subheader("Local Click draft generation")
        st.caption("The selected Click source and bounded test excerpts are sent to the configured local service. Loopback does not prove the service is offline or free. Drafts are unreviewed, unvalidated, and may contain unsafe or incorrect code. Do not execute them.")
        neighbors = sorted(set(result.graph.successors(candidate_id)) | set(result.graph.predecessors(candidate_id)))
        neighbors = [name for name in neighbors if name != candidate_id and name in result.modules]
        if not neighbors:
            st.info("The selected candidate has no directly connected modules.")
        else:
            with st.form("local_click_draft"):
                dependency = st.selectbox("Directly connected module", neighbors)
                title = st.text_input("Feature title", max_chars=150)
                description = st.text_area("Feature specification", max_chars=4000, help="Describe behavior, inputs, outputs and backward compatibility.")
                criteria_text = st.text_area("Acceptance criteria", help="Enter at least two concrete criteria, one per line.", max_chars=4000)
                endpoint = st.text_input("Local model endpoint", placeholder="http://127.0.0.1:PORT/v1")
                model = st.text_input("Local model name", max_chars=128)
                confirmed = st.checkbox("I confirm this endpoint runs a local model and does not forward requests to paid services.")
                request_draft = st.form_submit_button("Generate unvalidated draft")
            if request_draft:
                st.session_state.pop('live_click_draft', None)
                if not confirmed:
                    st.error("Confirm the local-only endpoint before generation.")
                else:
                    try:
                        with st.spinner("Generating a draft locally; no code is executed…"):
                            draft = generate_click_draft(result, candidate_id, dependency, title, description,
                                                         [s.strip() for s in criteria_text.splitlines() if s.strip()], endpoint, model)
                        st.session_state.live_click_draft = (candidate_id, draft.model_dump_json(indent=2))
                        st.success("Unvalidated draft generated. Review it before any further action.")
                    except Exception as exc:
                        st.error(f"Draft generation failed ({type(exc).__name__}). Check the pinned checkout, selected files, model and local endpoint.")
            saved_draft = st.session_state.get('live_click_draft')
            if saved_draft and saved_draft[0] == candidate_id:
                st.warning("LIVE DRAFT — not reviewed, executed, or validated. Do not execute until separately reviewed and approved.")
                st.code(saved_draft[1], language='json')
                st.download_button("Download unvalidated draft", saved_draft[1], file_name='unvalidated-click-draft.json', mime='application/json')
                st.caption("Validation and Harbor execution are unavailable here; existing review and isolation gates remain in force.")
    else:
        st.caption("No ranked candidates are available to select.")
    st.caption("Generation progress")
    simulation = st.session_state.get("integration_simulation")
    if isinstance(simulation, IntegrationResult) and simulation.simulated and all(event.simulated for event in simulation.events):
        st.warning("SIMULATED DATA — no generation or validation was performed.")
        stages = {"preparation", "generation", "baseline", "reference", "reverse", "repair", "export"}
        statuses = {"not_run", "running", "passed", "failed", "skipped"}
        for event in simulation.events:
            sequence = event.sequence if type(event.sequence) is int else "?"
            stage = event.stage if event.stage in stages else "unknown"
            status = event.status if event.status in statuses else "unknown"
            st.text(f"SIMULATED · {sequence} · {stage} · {status}")
        st.write("**Simulated validation stages**")
        for stage in ("baseline", "reference", "reverse"):
            status = simulation.validation.get(stage, "not_run")
            st.text(f"SIMULATED · {stage}: {status if status in statuses else 'unknown'}")
        attempts = simulation.repair_attempts if type(simulation.repair_attempts) is int and simulation.repair_attempts >= 0 else 0
        task_status = simulation.task_status if simulation.task_status in {"not_run", "pending", "validating", "accepted", "rejected", "failed", "simulated"} else "unknown"
        export_status = simulation.export_status if simulation.export_status in {"not_run", "completed", "failed", "skipped"} else "unknown"
        st.text(f"SIMULATED · repair attempts: {attempts}")
        st.text(f"SIMULATED · task: {task_status} · export: {export_status}")
        if simulation.error:
            st.text("SIMULATED · an error was reported")
    else:
        st.text("Not run · baseline: not run · reference: not run · reverse: not run")
        st.text("Repair attempts: 0 · task: not run · export: not run")
