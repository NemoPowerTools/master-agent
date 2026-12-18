<p align="center"><img src="docs/logo.svg" width="96" height="96" alt="Master Agent logo"></p>

<h1 align="center">Master Agent</h1>

<p align="center">Ask all your AI agents at once, and watch them answer.</p>

<p align="center"><img src="docs/team.gif" width="904" alt="Your agents: each one catches the task, works at its laptop and says what it found"></p>

Master Agent sends your message to every chat agent you use (ChatGPT, Claude, Gemini, Grok,
Perplexity, Le Chat, Duck.ai, or any chat web page) in parallel, shows each one's answer as it
streams in, and writes one combined answer as they finish. Each agent runs in its own browser,
signed in to your own account, so it keeps its memory, tools and connectors.

It also includes a small **advisor**: a shared memory (notes, memories, contacts, links, logins)
your agents can search and add to themselves, over MCP or plain web pages.

## See it run

One question goes to seven agents. The answer so far updates as they write, and the final answer
says who said what:

<p align="center"><img src="docs/run.gif" width="960" alt="A question going out to seven agents, their answers streaming in and the combined answer"></p>

Each agent on the page shows what it is doing:

| | |
|---|---|
| **Ready** | It sways gently, waiting for a task. |
| **Getting it** | An envelope drops in and it perks up. |
| **Thinking, Writing** | It moves to its laptop, a ring spins and dots type. A bubble shows its first words. |
| **Answered** | It jumps, and its bubble keeps the first line of its answer. |
| **Needs you** | It waves: the site is asking for a click (a consent screen, a choice). Open its window. |
| **Sign in** | It slumps, grey, until you sign in to it in its window. |

Each face is the agent's own site icon, fetched once a week. Motion stops for people who ask their
system for reduced motion, and pauses while the tab is hidden.

<table>
<tr>
<td width="68%"><img src="docs/desktop.png" alt="The finished answer, with every agent's own answer below it"></td>
<td width="32%"><img src="docs/phone.png" alt="The same task on a phone"></td>
</tr>
</table>

## How it works

1. You write a message. It goes out, as written, to every ready agent at the same moment. Start a
   message with `@claude @gemini` to ask only those.
2. Each agent gets a new chat for the task. Every agent is read about once a second on its own, so
   a slow one never holds up the rest, and what it writes appears on the page as it writes it.
3. A fast model keeps an **answer so far** current from everything the agents have said, and writes
   the final answer when every agent has finished (or the rest have gone quiet for 4 minutes after
   one answered). Where agents disagree, it says who said what.
4. A note you add while the task runs goes straight to the same agents, in the same chats.

The orchestrator only carries messages. Research, browsing and memory are each agent's own job.

## Quick start

You need Python 3.10+ and Google Chrome (or Chromium).

```bash
pip install "master-agent[anthropic,gemini] @ git+https://github.com/NemoPowerTools/master-agent.git"
export GEMINI_API_KEY=...        # or ANTHROPIC_API_KEY, or OPENAI_API_KEY (see "The answer model")
masteragent serve
```

Open http://127.0.0.1:8080 and sign in with the password printed at start (set your own with
`MASTERAGENT_PASSWORD`). Then:

1. **Agents > Add**, pick ChatGPT, Claude, Gemini or another preset, or paste any chat page's address.
2. The agent's window opens on the page. Sign in there once, as you normally would: click and type
   in the picture. The sign-in stays in that agent's browser profile. Agents whose site lets you
   chat signed out (Duck.ai, and Gemini or Perplexity on many networks) are ready right away.
3. Write your first message.

Each agent's browser keeps running when the app stops, so a restart picks up answers in progress.

### With Docker

```bash
git clone https://github.com/NemoPowerTools/master-agent.git && cd master-agent
cp .env.example .env              # set MASTERAGENT_PASSWORD and a model key
docker compose up -d --build
```

The page is on http://127.0.0.1:8080. Chrome runs inside the container on a virtual screen;
agent profiles and the database live in the `masteragent-data` volume.

## The answer model

The combined answer is written by a small, fast model with little or no reasoning time, streamed
as it is written. The first key found is used:

| Provider | Key | Default model |
|---|---|---|
| Anthropic | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` (low effort) |
| Google | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` (minimal thinking) |
| OpenAI or compatible | `OPENAI_API_KEY`, `OPENAI_BASE_URL` | `gpt-5-mini` |

`MASTERAGENT_LLM` picks a provider (`anthropic`, `gemini`, `openai`, `none`) and
`MASTERAGENT_MODEL` a model. `OPENAI_BASE_URL` works with any OpenAI-compatible server, such as a
local Ollama (`http://localhost:11434/v1`). With no key, the agents' answers are shown side by side.

## The advisor

The **Advisor** tab holds what your agents should know: notes, memories, contacts, links and logins.
A login's password is encrypted on disk.

Agents use it themselves with a token from **Advisor > New token**. Each token can be read-only or
read-and-save, and may or may not see secrets.

- **As an MCP server**: the token's address, `https://<your host>/mcp/<token>`, is a remote MCP
  server (streamable HTTP) with three tools: `search`, `get` and `save`. Add it as a custom connector
  in the agents that support one (ChatGPT developer mode, Claude custom connectors, and others).
  Standard MCP clients can also send the token as `Authorization: Bearer <token>` to `/mcp`.
- **As web pages**: agents that can only browse can open
  `https://<your host>/advisor/<token>/search?q=<words>` and `/advisor/<token>/entry/<id>`.

Agents that work from the provider's cloud reach the advisor only if your Master Agent has a public
HTTPS address (see below). Tell an agent once, in its own chat, to search the advisor before it
starts and to save what it learns; most agents remember that.

You can also make a token from the command line: `masteragent token "ChatGPT" --secrets`.

## Running on a server

Keep the app on `127.0.0.1` and put it behind an HTTPS reverse proxy (Caddy, nginx). Turn response
buffering off for the streams (`/api/tasks/*/live` and `/api/agents/*/live.mjpg`); the app also
sends `X-Accel-Buffering: no`. Example with Caddy:

```
agents.example.com {
    reverse_proxy 127.0.0.1:8080 {
        flush_interval -1
    }
}
```

If the proxy already makes people sign in (oauth2-proxy, Cloudflare Access, a company login), set
`MASTERAGENT_AUTH=proxy` so the page does not ask for its own password as well. It is accepted
only while the app listens on `127.0.0.1`, so nothing reaches it except through the proxy.

On a server without a display, each agent's Chrome gets its own virtual screen when `Xvfb` is
installed. If Chrome will not start because of its sandbox (Docker, recent Ubuntu), set
`MASTERAGENT_NO_SANDBOX=1`. Each agent's Chrome log is in `<data>/logs/`.

## Settings

| Variable | Default | |
|---|---|---|
| `MASTERAGENT_PASSWORD` | made on first start | The page's sign-in password |
| `MASTERAGENT_AUTH` | `password` | `proxy` when a signing-in reverse proxy guards the page |
| `MASTERAGENT_HOME` | `~/.masteragent` | Database, agent browser profiles, keys, logs |
| `MASTERAGENT_HOST`, `MASTERAGENT_PORT` | `127.0.0.1`, `8080` | Where the page listens |
| `MASTERAGENT_OWNER` | `the user` | How the answer refers to you |
| `CHROME_PATH` | found on its own | Chrome or Chromium |
| `MASTERAGENT_HEADLESS` | off | Run agent browsers headless (some chat sites refuse them) |
| `MASTERAGENT_NO_SANDBOX` | off | Start Chrome without its sandbox |
| `MASTERAGENT_CDP_PORT` | `9300` | First DevTools port for the agents' browsers |
| `MASTERAGENT_TASK_MINUTES` | `20` | Longest wait for slow agents after the last message |

Settings can also go in `<MASTERAGENT_HOME>/.env`.

## Adding a chat that is not a preset

Any chat page works: the driver finds the message box (the lowest text box on the page), sends,
and reads the text that appears after your message. Pages it knows (ChatGPT, Claude, Gemini,
Duck.ai) are read from their answer markup, which is exact. To add exact reading for another site,
add its answer selector to `MARKUP` in `masteragent/adapter.py`.

If an agent shows a button it needs you to press (a consent dialog, an approval), its card on the
task says **Needs you**; open its window and press it, and its answer carries on.

## HTTP API

Everything the page does is plain HTTP with the session cookie (`POST /login` with `password`):

| | |
|---|---|
| `POST /api/tasks` `{"text": "..."}` | Start a task; returns its id |
| `GET /api/tasks/{id}/live` | Server-sent events: the answer so far and each agent's text |
| `POST /api/tasks/{id}/reply` `{"text": "..."}` | Add a note, or follow up on a finished task |
| `POST /api/tasks/{id}/stop` | Stop it |
| `GET /api/agents`, `POST /api/agents` `{"preset": "claude"}` | List and add agents |

## Development

```bash
pip install -e ".[dev,anthropic,gemini]"
pytest
```

The tests use fake agents and a fake model, plus one real-browser test against a local chat page
(skipped when no Chrome is found).

## License

MIT
