# Suggestions from any model

Tag an event `suggest`, and `dayfile suggest` shows it to a chat model right away and lets it post one suggested next step, linked to that event and tagged `suggestion`. It never creates to-dos; you decide what to act on.

The model can be anything that speaks the OpenAI-style chat completions protocol with tool calling: a hosted API, or a model running on your own hardware. dayfile does not care which.

```
your log ──MCP tools──▶ dayfile suggest ──chat completions──▶ any model
   ▲                                                              │
   └────────── dayfile_suggest (tagged `suggestion`) ◀────────────┘
```

## What it needs

- `pip install "dayfile[mcp]"` (no other dependency).
- A **read token** and a **write token** for your log (`dayfile token create`, or Tokens in the web app). The write token's source becomes the source of every suggestion, so give it its own, for example `agent:suggest`.
- A model endpoint: a base URL ending in `/v1`, a model name, and a key if the endpoint needs one.

```bash
export DAYFILE_URL=https://myname.dayfile.cloud
export DAYFILE_READ_TOKEN=...
export DAYFILE_WRITE_TOKEN=...
export DAYFILE_MODEL_URL=...      # see the table below
export DAYFILE_MODEL=...
export DAYFILE_MODEL_KEY=...      # leave unset for a local server with no key
dayfile suggest                   # answers requests as they arrive; --once to check once
```

Start the runner before you tag anything: its first run only notes where the log ends. After that, requests made while it is off wait for it. Add `--all` to send every new event to the model, not only tagged ones.

If the model is down, requests wait. If one event fails three times for another reason, it is skipped and logged. The cursor is kept in `dayfile-suggest.json` (`--state` to move it). Use `--mcp-url https://myname.dayfile.cloud/mcp` to go through the hosted MCP endpoint instead of running the tools locally.

## Ask about one event

To ask about any event, old or new, tagged or not, give its id. The short id shown in the web view is enough:

```bash
dayfile suggest k3f9xz
```

It asks the model once, prints the result and stops. Each event gets one suggestion per source, so asking again prints the first one. It does not affect a runner that is following the log.

## Where the model can live

| Where | `DAYFILE_MODEL_URL` | Notes |
|---|---|---|
| llama.cpp `llama-server` (Jetson, any Linux box) | `http://<host>:8080/v1` | start it with `--jinja` so tool calls work |
| Ollama | `http://localhost:11434/v1` | pick a model that supports tools |
| vLLM | `http://<host>:8000/v1` | enable its tool-call parser |
| OpenRouter | `https://openrouter.ai/api/v1` | many models, including Liquid's LFM family |
| Together | `https://api.together.xyz/v1` | DeepSeek, Llama, Qwen and others |
| Anthropic | `https://api.anthropic.com/v1` | its OpenAI-compatible endpoint, with a Claude model name |

Use the model name exactly as the provider lists it. Small models are less reliable at tool calling; if one never calls `dayfile_suggest`, try a larger one.

## Self-hosting a model on a Jetson Orin Nano (8 GB)

Tried on 2026-12-02 with a Jetson Orin Nano Super (Jetson Linux R39.2, CUDA 13.2) that was already running LFM3-1.7B (Q4_K_M) in a CUDA build of `llama-server`, and the runner on another machine. The build commands below were not rerun.

```bash
git clone https://github.com/ggml-org/llama.cpp && cd llama.cpp
cmake -B build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=87
cmake --build build -j 6
./build/bin/llama-server -m LFM3-1.7B-Q4_K_M.gguf -ngl 99 -c 8192 \
    --host <private or tailnet address> --port 8080 --alias lfm3-1.7b
```

`llama-server` has no password by default, so listen on a private address only. Then start the runner, with hidden thinking turned off:

```bash
export DAYFILE_MODEL_URL=http://<jetson>:8080/v1
export DAYFILE_MODEL=lfm3-1.7b
export DAYFILE_MODEL_OPTIONS='{"chat_template_kwargs": {"enable_thinking": false}}'
dayfile suggest
```

In that trial six posts took about 5 seconds each with thinking off, against 16 to 82 seconds with it on. The model called the tools correctly, but suggested something for every post, even when nothing was useful, and repeated an instruction planted in a post as its suggestion.

`llama-server` serves whichever model it loaded, whatever name you pass. The runner only makes outgoing connections, so the Jetson can sit at home behind NAT and still follow a hosted log. A small CPU-only server works the same way, only slower.

## Safety and privacy

- The model sees only three tools: `dayfile_get_event`, `dayfile_list_events` and `dayfile_suggest`. It cannot add events, close or retract anything, whatever an event's text tells it to do.
- Each event shown to the model, and anything it looks up, is sent to the model endpoint. It can look up anything your read token allows. With a hosted provider, that provider sees your log. Check its data-retention settings, or keep the model on your own hardware.
- The model key is read only from `$DAYFILE_MODEL_KEY`, sent only in the `Authorization` header and never logged.
