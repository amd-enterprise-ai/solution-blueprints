# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Fake LLM and NLI used by the tests: no network, no model weights.

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ELEMENTS = {
    "population": "adults",
    "intervention": "drug X",
    "comparator": "placebo",
    "outcome": "relapse",
    "finding": "fewer",
}
FACTS = ["Adults were studied.", "Drug X was given."]


def make_chat(absent=(), missing_facts=(), elements=None):
    """One fake LLM for both stages: element prompts (`absent` names are not in the summary), fact extraction and review."""
    calls = {"n": 0}

    def chat(prompt, max_tokens=500):
        calls["n"] += 1
        element = re.search(r"ELEMENT \((\w+)\)", prompt)
        if element:
            return json.dumps({"present": element.group(1) not in absent})
        if "list only the essential facts" in prompt:
            return json.dumps(FACTS)
        if "FACT (an essential fact" in prompt:
            fact = re.search(r"FACT \(an essential fact from the source\): (.*)", prompt).group(1)
            return json.dumps({"missing": fact in missing_facts, "important": fact in missing_facts})
        return json.dumps(elements if elements is not None else ELEMENTS)

    chat.calls = calls
    return chat


def make_predict(unentailed=()):
    """NLI stub: texts in `unentailed` get entailment 0.0 (flagged), all others 0.9."""
    return lambda premise, hypothesis: {"entailment": 0.0 if hypothesis in unentailed else 0.9}


def start_llm_stub(reply=lambda prompt: "hello"):
    """Serve a stub OpenAI-compatible API; returns (base_url, requests_seen, stop). `reply(prompt)` is the answer."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append(("GET", self.path, self.headers.get("Authorization"), None))
            self._send({"data": [{"id": "stub-model"}]})

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.path, self.headers.get("Authorization"), payload))
            self._send({"choices": [{"message": {"content": reply(payload["messages"][0]["content"])}}]})

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/v1", seen, server.shutdown
