"""Two calls to gemma on aspen: max_tokens=20 (how the stream ends at the cap) and a schema with maxLength 20 on a string and maxItems 2 on an array (whether the grammar enforces them).

Usage: uv run python docs/measurements/gemma_cap_probe.py
"""
import json, time, urllib.request
from pimlo.config import load_settings
s = load_settings()
def call(body):
    req = urllib.request.Request("http://100.64.0.1:1234/v1/chat/completions", json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {s.bonsai_server_api_key}"})
    t = time.monotonic(); lines = urllib.request.urlopen(req, timeout=120).read().decode().splitlines()
    chunks = [json.loads(l[5:]) for l in lines if l.startswith("data:") and "[DONE]" not in l]
    text = "".join((c.get("choices") or [{}])[0].get("delta", {}).get("content") or "" for c in chunks if c.get("choices"))
    fin = [c["choices"][0].get("finish_reason") for c in chunks if c.get("choices") and c["choices"][0].get("finish_reason")]
    print(round(time.monotonic() - t, 1), fin, repr(text[:300]), [c.get("usage") for c in chunks if c.get("usage")])
msgs = [{"role": "user", "content": "Describe in great detail, at length, everything you know about rivers. Answer in JSON."}]
base = {"model": "google/gemma-4-26b-a4b-qat", "messages": msgs, "stream": True, "stream_options": {"include_usage": True},
        "reasoning_effort": "none", "temperature": 0.7}
sch = lambda props: {"type": "json_schema", "json_schema": {"name": "plan", "schema": {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}}}
call({**base, "max_tokens": 20, "response_format": sch({"thought": {"type": "string"}})})
time.sleep(15)
call({**base, "max_tokens": 400, "response_format": sch({"thought": {"type": "string", "maxLength": 20},
      "items": {"type": "array", "maxItems": 2, "items": {"type": "string", "maxLength": 10}}})})
