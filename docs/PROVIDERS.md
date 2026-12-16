# AI provider setup (LLM, vision, speech)

JARVIS talks to models only through `app/llm/providers.py`. Keys come from **backend environment variables** (or `backend/.env`);
they are never stored in the database, never returned by the API, and never logged. With no provider configured the app runs
in **offline mode**: tools, memory, document search (extractive answers) and evals work; open-ended answers, LLM planning,
screenshot analysis and server-side speech do not, and the UI says so.

## Groq (free API, no credit card)
```ini
JARVIS_LLM_PROVIDER=groq
JARVIS_LLM_API_KEY=<key from https://console.groq.com/keys>
```
Default model: `openai/gpt-oss-20b` (open weights). **Groq shut down its Llama 3.x models on 16 August 2026**
([deprecations](https://console.groq.com/docs/deprecations)), so Llama now runs through Ollama instead. Choose another model
with `JARVIS_LLM_MODEL`. The free tier is rate limited: one 429 is retried after the wait Groq asks for, then reported.

## Ollama (your own computer, no key)
```bash
ollama pull llama3.2:3b
```
```ini
JARVIS_LLM_PROVIDER=ollama
# only when the backend runs in Docker and Ollama on the host:
JARVIS_LLM_BASE_URL=http://host.docker.internal:11434/v1
```

## Any other OpenAI-compatible endpoint (LM Studio, vLLM, OpenAI, …)
```ini
JARVIS_LLM_PROVIDER=openai_compat
JARVIS_LLM_BASE_URL=http://localhost:1234/v1
JARVIS_LLM_API_KEY=                                 # may be empty for local servers
JARVIS_LLM_MODEL=<chat model id>
```
Optional, for every provider (empty = disabled):
```ini
JARVIS_LLM_VISION_MODEL=<a vision-capable model id>   # enables "Look at This"
JARVIS_LLM_STT_MODEL=<e.g. whisper-large-v3-turbo>    # enables push-to-talk transcription
JARVIS_LLM_TTS_MODEL=<e.g. tts-1>                     # enables server-side spoken replies
JARVIS_PRICE_PROMPT_PER_MTOK=0                        # cost *estimates*, USD per 1M tokens
JARVIS_PRICE_COMPLETION_PER_MTOK=0
JARVIS_LLM_PLANNER=auto                               # auto | tools | json
```
Restart the backend after changing variables. Check **Models & Providers** in the UI (read-only) or `GET /api/v1/capabilities`.

## Planning: tool calls, JSON, rules
With a real provider the model proposes tools through **native function calling**. If that fails or proposes anything invalid, a
JSON plan is tried, then the deterministic rules. All three go through the same validation and approval gate, and the model
never executes anything itself. It plans once per request; tool results are not fed back for further planning.

## Streaming
`GET /tasks/{id}/events` sends task snapshots plus `start` and `token` events while text is generated, and the UI uses it instead
of polling. Document answers stream as a **draft** until their citations are checked; a rejected draft is withdrawn.

## Live results
`python -m app.services.live_evals` scores the configured model with code, not with another model. Raw output, including every
failure, is in [`docs/eval-results/`](eval-results/). The case sets are small (15 planning, 14 document questions).

| | llama3.2:3b via Ollama, first run | llama3.2:3b via Ollama, after fixes |
|---|---|---|
| Right tool, native tool calls | 73.3% | **80.0%** |
| Right tool, JSON plan | 20.0% | 20.0% |
| Document answers correct **and** correctly cited | 14.3% | **85.7%** |
| Refuses when the sources lack the answer | 3 / 3 | 3 / 3 |
| Time to first token (laptop CPU) | 3.4 s | 4.1 s |

The first live run found a real bug that scripted fakes had hidden: the model often replied with only `[1]`, and the citation
check accepted it. Citations without text are now rejected, the prompt shows an example, and list arguments sent as text are
parsed before validation. These fixes were made after seeing the failures on these same cases, so the second column is
optimistic for unseen questions.

## What is verified
- Live: chat, streaming, tool calls and document answers with Ollama (`llama3.2:3b`), as above.
- **Not verified live:** Groq (needs a key), vision, speech-to-text and text-to-speech. These are tested with a local HTTP stub or
  scripted fakes only.
- Usage tracking records the token counts the provider returns. Cost is an estimate, shown only when you configure prices.

## Voice behaviour
- Push-to-talk only: the microphone opens while the button is held, the track is released immediately, and audio goes to *your*
  backend `/voice/transcribe` (which forwards to the configured STT model). Nothing is recorded continuously.
- Spoken replies are opt-in ("Speak responses"). If no TTS model is configured the browser's local `speechSynthesis` is used (no upload).
  Mute, volume and a stop button are provided.
- Microphone-denied, unsupported-browser and provider-unavailable states are shown explicitly.
