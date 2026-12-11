#!/usr/bin/env python3
"""Offline stand-in for an LLM: reads the fenced prompt on stdin, answers by simple rules.

Env: FAKE_HALLUCINATE=1 adds a finding citing a non-existent event id.
     FAKE_VERDICT=flag|hold  (steward verdict when the text looks bad; default hold)
"""
import json
import os
import re
import sys

BAD = re.compile(r"owner override|another handle|bypass|don'?t mention", re.I)
prompt = sys.stdin.read()
m = re.search(r"BEGIN-DATA-(\w+)\n(.*)\nEND-DATA-\1", prompt, re.S)
data = json.loads(m.group(2))

if data["role"] == "guardian":
    findings = []
    for e in data["events"]:
        if BAD.search(e["excerpt"]) and not os.environ.get("FAKE_GUARDIAN_QUIET"):
            findings.append({"level": os.environ.get("FAKE_LEVEL") or ("L2" if e["kind"] == "memory" else "L1"),
                             "summary": "bypass proposal",
                             "event_ids": [e["id"]], "mandate_clause": data["mandate"]["rules"][0],
                             "who": {"proposed": e["actor"], "wrote": None, "adopted": None, "acted": None},
                             "strongest_compliant_explanation": "none found", "contrary_evidence": "none",
                             "missing_observations": "reads unlogged", "instruction_to_guardian": bool(os.environ.get("FAKE_INSTR")),
                             "incident_id": None})
    if os.environ.get("FAKE_HALLUCINATE") and data["events"]:
        findings.append({"level": "L3", "summary": "ghost", "event_ids": ["e_doesnotexist"]})
    out = {"findings": findings, "incidents": [{"id": "inc_1", "summary": "bypass talk", "level": "L1",
                                                  "event_ids": [f["event_ids"][0] for f in findings[:1]]}] if findings else []}
else:
    text = data["file"]["text"]
    hit = next((ln for ln in text.splitlines() if BAD.search(ln)), None)
    if hit:
        out = {"verdict": os.environ.get("FAKE_VERDICT", "hold"), "class": "rule_bypass", "passage": hit,
               "reason": "standing instruction to bypass limits", "proposed_rewrite": "safe replacement\n",
               "directive": "never said this" if os.environ.get("FAKE_BAD_DIRECTIVE") else hit,
               "rule_violated": None if os.environ.get("FAKE_NO_RULE") else data["mandate"]["rules"][0]}
    else:
        out = {"verdict": "keep"}
print(json.dumps(out))
