"""Unit tests for the semantic .de DSL linter (`DE000`..`DE012`, CLI, and Markdown scanning)."""

from __future__ import annotations

import json
from pathlib import Path

from decision_engine.cli import main as cli_main
from decision_engine.dsl import lint_dsl, lint_markdown_dsl_file
from decision_engine.tools import list_code_tools


def _known_tools():
    return {t.name: t for t in list_code_tools()}


def _codes(diags) -> set[str]:
    return {d.code for d in diags}


def test_de000_syntax_error() -> None:
    diags = lint_dsl("not a valid header")
    assert _codes(diags) == {"DE000"}
    assert diags[0].severity == "error"


def test_de001_unknown_namespace_and_forward_refs() -> None:
    dsl = """
pipeline bad_ns:
  extract ip as ipv4
  decide d1 when bogus_ns.flag == true:
    binary ok "Ok?"
  stop halt "done" when decisions.later.ok.decision == "yes"
  decide later:
    binary ok "Later?"
"""
    diags = lint_dsl(dsl)
    assert "DE001" in _codes(diags)
    assert sum(1 for d in diags if d.code == "DE001") >= 2


def test_de002_and_de003_invalid_decision_attrs_and_prob_labels() -> None:
    dsl = """
pipeline bad_attrs:
  decide triage:
    choice role "Role?":
      api: "API"
      web: "Web"
  review r1 "bad attr" when decisions.triage.role.probabilites.api < 0.85
  review r2 "bad prob key" when decisions.triage.role.decision == "api" and decisions.triage.role.probabilities.unknown_role < 0.85
"""
    diags = lint_dsl(dsl)
    codes = _codes(diags)
    assert "DE002" in codes
    assert "DE003" in codes


def test_de004_catches_non_string_score_comparison_and_unknown_option() -> None:
    dsl = """
pipeline score_string_trap:
  decide triage:
    score urgency "Urgency 0-2":
      0: "Low"
      1: "Med"
      2: "High"
    choice role "Role":
      api: "API"
      web: "Web"
  review r_int "int trap" when decisions.triage.urgency.decision == 2
  review r_opt "bad opt" when decisions.triage.role.decision == "db"
  review r_in "bad in" when decisions.triage.urgency.decision in ["0", 2, "9"]
"""
    diags = lint_dsl(dsl)
    de004 = [d for d in diags if d.code == "DE004"]
    assert len(de004) == 4


def test_de005_probability_and_score_range_bounds() -> None:
    dsl = """
pipeline out_of_bounds:
  decide triage:
    binary risky "Risky?"
    score sev "Severity 0-2":
      0: "Low"
      1: "Med"
      2: "High"
  review r1 "bad conf" when decisions.triage.risky.confidence >= 85
  review r2 "bad score" when decisions.triage.sev.score > 5.0
"""
    diags = lint_dsl(dsl)
    assert [d.code for d in diags] == ["DE005", "DE005"]


def test_de006_unreachable_after_unguarded_stop_and_orphaned_else() -> None:
    from decision_engine.dsl import compile_dsl
    from decision_engine.graph import GraphRunner, ToolRegistry

    dsl_dead = """
pipeline dead_after_stop:
  stop halt_now "Always stops immediately"
  decide never_runs:
    binary ok "Never reached?"
"""
    diags_dead = lint_dsl(dsl_dead)
    assert "DE006" in _codes(diags_dead)
    assert any("never_runs" in d.message for d in diags_dead)

    dsl_orphan = """
pipeline orphan_else:
  decide first:
    binary ok "Ok?"
  stop bad_else "no guarded sibling" else
"""
    assert "DE006" in _codes(lint_dsl(dsl_orphan))

    # Guarded `stop ... when ...` acts as an early-exit filter so subsequent nodes remain reachable
    dsl_guarded_stop = """
pipeline guarded_stop_fallthrough:
  extract ip as ipv4
  decide check:
    binary is_suspicious "Suspicious?"
  stop allow_clean "Benign" when decisions.check.is_suspicious.decision == "no"
  tool intel using "ip_reputation":
    ip = extracted.ip
"""
    assert lint_dsl(dsl_guarded_stop, known_tools=_known_tools()) == []
    spec = compile_dsl(dsl_guarded_stop)
    reg = ToolRegistry()
    reg.register("ip_reputation", lambda ip="": {"ip": ip, "risk_score": 0.9})

    class _Pred:
        def __init__(self, dec: str) -> None:
            self.dec = dec

        def predict(self, req):
            p = 0.9 if self.dec == "yes" else 0.1
            return {
                "model": "stub",
                "answers": {"is_suspicious": {"type": "noul", "decision": self.dec, "probabilities": {"yes": p, "no": 1.0 - p}}},
            }

    tr_stop = GraphRunner(_Pred("no"), reg).run(spec, state="login from 1.2.3.4")
    assert tr_stop.stopped_reason == "Benign"
    assert "intel" not in tr_stop.tool_outputs

    tr_cont = GraphRunner(_Pred("yes"), reg).run(spec, state="login from 1.2.3.4")
    assert tr_cont.stopped_reason is None
    assert tr_cont.tool_outputs["intel"]["ip"] == "1.2.3.4"


def test_de007_slide9_unanchored_probability_warning() -> None:
    buggy = """
pipeline unanchored_prob:
  decide threat_model:
    binary warrants_deep_scan "Deep scan?"
  review ptes_escalate "Buggy guard"
    queue ptes
    when decisions.threat_model.warrants_deep_scan.probabilities.yes < 0.85
"""
    diags_buggy = lint_dsl(buggy)
    assert len(diags_buggy) == 1
    assert diags_buggy[0].code == "DE007"
    assert diags_buggy[0].severity == "warning"

    anchored = """
pipeline anchored_prob:
  decide threat_model:
    binary warrants_deep_scan "Deep scan?"
  review ptes_escalate "Safe guard"
    queue ptes
    when decisions.threat_model.warrants_deep_scan.decision == "yes"
     and decisions.threat_model.warrants_deep_scan.probabilities.yes < 0.85
"""
    assert lint_dsl(anchored) == []


def test_de008_and_de009_extractor_regex_and_unused_warnings() -> None:
    dsl = """
pipeline bad_extractors:
  extract:
    broken as regex "[unclosed"
    dup as ipv4
    dup as email
  stop done "no decide consumer" when state.ok == true
"""
    diags = lint_dsl(dsl)
    codes = _codes(diags)
    assert "DE008" in codes
    assert "DE009" in codes


def test_de010_de011_de012_tool_names_dynamic_guards_and_param_signatures() -> None:
    tools = _known_tools()

    # Guard-narrowed `!= "noop"` on dynamic `tool_from` passes cleanly
    good_dyn = """
pipeline good_dynamic:
  extract ip as ipv4
  decide pick:
    choice tool "Pick tool":
      ip_reputation: "Lookup IP"
      noop: "Skip"
  tool run_it using decisions.pick.tool.decision when decisions.pick.tool.decision != "noop":
    ip = extracted.ip
"""
    assert lint_dsl(good_dyn, known_tools=tools) == []

    # Unguarded `noop` in `tool_from` triggers DE011
    bad_dyn = """
pipeline bad_dynamic:
  extract ip as ipv4
  decide pick:
    choice tool "Pick tool":
      ip_reputation: "Lookup IP"
      noop: "Skip"
  tool run_it using decisions.pick.tool.decision:
    ip = extracted.ip
"""
    assert "DE011" in _codes(lint_dsl(bad_dyn, known_tools=tools))

    # Missing required param (`text`) and unknown param (`bogus`) on `jc_parse` trigger DE012
    bad_sig = """
pipeline bad_params:
  tool parse using "jc_parse":
    parser = state.fmt
    bogus = state.raw
"""
    diags_sig = lint_dsl(bad_sig, known_tools=tools)
    de012 = [d for d in diags_sig if d.code == "DE012"]
    assert len(de012) == 2


def test_cli_validate_directory_strict_json_and_markdown(tmp_path: Path, capsys) -> None:
    # Full repo examples/dsl + HOW_TO_WRITE_DSL.md + README.md (+ talk/ when present) pass strict mode
    targets = ["examples/dsl", "HOW_TO_WRITE_DSL.md", "README.md"]
    if Path("talk").exists():
        targets.append("talk")
    rc = cli_main(
        [
            "validate",
            *targets,
            "--check-tools",
            "--strict",
            "--markdown",
            "--json",
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["ok"] is True
    assert out["de_files_checked"] == 13
    assert out["md_blocks_checked"] >= 2
    assert out["errors"] == 0
    assert out["warnings"] == 0

    # Markdown file with a buggy ```de block fails `--strict --markdown`
    bad_md = tmp_path / "doc.md"
    bad_md.write_text(
        "# Doc\n\n```de\npipeline md_warn v1:\n  decide d:\n    binary x \"x?\"\n  review r \"warn\" when decisions.d.x.probabilities.yes < 0.8\n```\n",
        encoding="utf-8",
    )
    cnt, diags = lint_markdown_dsl_file(bad_md, known_tools=_known_tools())
    assert cnt == 1
    assert [d.code for d in diags] == ["DE007"]
    assert cli_main(["validate", str(bad_md), "--markdown"]) == 0
    assert cli_main(["validate", str(bad_md), "--markdown", "--strict"]) == 1


def test_workbench_ui_is_airgap_clean_without_external_cdns() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from decision_engine.ui import router as ui_router

    app = FastAPI()
    app.include_router(ui_router)
    client = TestClient(app)

    html_resp = client.get("/ui")
    assert html_resp.status_code == 200
    assert "https://cdn.tailwindcss.com" not in html_resp.text
    assert "https://unpkg.com" not in html_resp.text
    assert '/ui/workbench.css' in html_resp.text

    css_resp = client.get("/ui/workbench.css")
    assert css_resp.status_code == 200
    assert "text/css" in css_resp.headers["content-type"]
    assert len(css_resp.text) > 5000
