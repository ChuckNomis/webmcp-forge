# Phase 3: more model providers

**Goal:** a person runs the AI steps with the model they already pay for.

**Done:**

- `make_llm` (`packages/drafter/src/webmcp_forge_drafter/cli.py`) makes the model for `draft`, `explore` and
  `replay --repair`. Providers: `bedrock` (default), `openai`, `anthropic`, `openai-compatible` (`--base-url` or
  `WEBMCP_FORGE_BASE_URL`; key `WEBMCP_FORGE_API_KEY`, never `OPENAI_API_KEY`).
- The run UI offers the same names. Keys go to the client as `SecretStr`.
- Errors of every provider end the run with the conversation saved; a cut answer stops it at once.
- Prompt caching (`cachePoint`) is for Bedrock only, also in `replay --repair`.

**Not done:**

- Gemini. `langchain-google-genai` 4.5 tells Gemini that the free-form fields of the answer (`input_schema`,
  `annotations`, `action`, the `evidence` map) are strings, so a draft cannot validate. Needed: one conversion at the
  Gemini boundary (a wire schema that Gemini accepts, decoded before the normal validation) for the draft, unit and
  repair answers, and a run with a real key.
- A real run with Anthropic and with Ollama (no key or server on the build machine; the tests check the clients and
  a local OpenAI-style server).
- The explorer's saved run records the model but not the provider or the server, so `--resume` with the same model
  name on another server is not refused.
