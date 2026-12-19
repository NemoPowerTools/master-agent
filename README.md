<p align="center"><img src="docs/logo.svg" width="96" height="96" alt="Master Agent logo"></p>

<h1 align="center">Master Agent</h1>

<p align="center">Give one task to all your AI agents at once, and watch them work.</p>

<p align="center"><img src="docs/team.gif" width="904" alt="Your agents: each one catches the task, works at its laptop and says what it found"></p>

Master Agent hands your task to every personal AI agent you use, all at once: Meta's **Muse**,
OpenAI's **Dots**, xAI's **Grok Bot**, Google's **Gemini Spark**, **Instinct**, **Poke** and
Manus's **Cue**. It shows each agent's progress as it streams in, and writes one combined answer
as they finish. Each agent runs on your own account, in its own browser, desktop app or message
thread, so it keeps its own tools, connected apps, payment methods and memory.

It also includes a small **advisor**: a shared memory (notes, memories, contacts, links, logins)
your agents can search and add to themselves, over MCP or plain web pages.

## See it run

One task goes to seven agents. The answer so far updates as they work, and the final answer says
who found what:

<p align="center"><img src="docs/run.gif" width="960" alt="A task going out to seven agents, their answers streaming in and the combined answer"></p>

Each agent on the page shows what it is doing:

| | |
|---|---|
| **Ready** | It sways gently, waiting for a task. |
| **Getting it** | An envelope drops in and it perks up. |
| **Working** | It moves to its laptop, a ring spins and dots type. A bubble shows its first words. |
| **Answered** | It jumps, and its bubble keeps the first line of its answer. |
| **Needs you** | It waves: the agent is asking for an approval or a choice. Open its window. |
| **Sign in, Link, Set up** | It slumps, grey, until you connect it (see below). |

<table>
<tr>
<td width="68%"><img src="docs/desktop.png" alt="The finished answer, with every agent's own answer below it"></td>
<td width="32%"><img src="docs/phone.png" alt="The same task on a phone"></td>
</tr>
</table>

## The agents

| Agent | Maker | How Master Agent reaches it | You need |
|---|---|---|---|
| Muse | Meta | muse.ai, in its own Chrome; a new side chat per task | A Meta account with Muse |
| Dots | OpenAI | ChatGPT's dot page, in its own Chrome | A ChatGPT account with dots |
| Gemini Spark | Google | Gemini in Task mode, in its own Chrome; a new task per task | A Google account |
| Grok Bot | xAI | The Grok Bot desktop app for Linux | A Grok account with a plan or trial |
| Instinct | Spear Street | WhatsApp, from your own WhatsApp | An Instinct account and WhatsApp |
| Poke | The Interaction Company | Telegram or WhatsApp, from your own account | A Poke account and Telegram or WhatsApp |
| Cue | Manus | WhatsApp, from your own WhatsApp | A Cue account and WhatsApp |

Any other agent with a web app can be added by its address (see the end of this page).

## How it works

1. You write a task. It goes out, as written, to every ready agent at the same moment. Start it
   with `@muse @poke` to give it only to those.
2. Every agent is read on its own, about once a second, so a slow one never holds up the rest, and
   what it writes appears on the page as it writes it.
3. A fast model keeps an **answer so far** current from everything the agents have said, and writes
   the final answer when every agent has finished (or the rest have gone quiet for 4 minutes after
   one answered). Where agents disagree, it says who said what.
4. A note you add while the task runs goes straight to the same agents, in the same conversations.

The orchestrator only carries messages. Research, browsing, bookings and memory are each agent's
own job.

## Quick start

You need Python 3.10+, Google Chrome (or Chromium) and, on a server, `Xvfb`.

```bash
pip install "master-agent[anthropic,gemini] @ git+https://github.com/NemoPowerTools/master-agent.git"
export GEMINI_API_KEY=...        # or ANTHROPIC_API_KEY, or OPENAI_API_KEY (see "The answer model")
masteragent serve
```

Open http://127.0.0.1:8080 and sign in with the password printed at start (set your own with
`MASTERAGENT_PASSWORD`). Then choose **Agents > Add** and add your agents. Each agent's window
opens with its steps on the left and the agent itself on the right: click and type in the picture
to use it, as you would on your own computer. Sign-ins and links stay in that agent's profile.

Each agent's browser keeps running when the app stops, so a restart picks up answers in progress.

### With Docker

```bash
git clone https://github.com/NemoPowerTools/master-agent.git && cd master-agent
cp .env.example .env              # set MASTERAGENT_PASSWORD and a model key
docker compose up -d --build
```

The page is on http://127.0.0.1:8080. Chrome runs inside the container on a virtual screen; agent
profiles and the database live in the `masteragent-data` volume.

<p align="center"><img src="docs/connect.png" width="960" alt="Poke's window: the steps to connect it, its settings, and Telegram's link code"></p>

## Connect your agents

### Muse (Meta)

1. In Master Agent, choose **Agents > Add > Muse**. Its window opens on muse.ai.
2. Enter the mobile number or email of your Meta account and choose **Continue**.
3. Enter the code Meta sends you.
4. In Muse's own settings, connect the apps you want it to use (Gmail, Calendar, Drive).
5. Muse turns **Ready** once its message box shows. Each task gets a side chat of its own.

### Dots (OpenAI)

1. Choose **Agents > Add > Dots**. Its window opens on ChatGPT's dot page.
2. Sign in to ChatGPT with the account that has dots, and confirm the code ChatGPT sends you.
3. In ChatGPT's settings, connect the apps you want your dot to use.
4. Dots turns **Ready** once the dot's message box shows. Your dot has one running conversation, so
   it works on one task at a time.

### Gemini Spark (Google)

1. Choose **Agents > Add > Gemini Spark**. Its window opens on Gemini.
2. Choose **Sign in** and sign in with your Google account. Approve the sign-in on your phone if
   Google asks.
3. Gemini Spark turns **Ready** once its message box shows. Each task starts a new conversation in
   Gemini's Task mode, where Gemini plans the job and carries it out. On an account without Task
   mode, tasks go to the ordinary Gemini chat.

### Grok Bot (xAI)

Grok Bot is a desktop app. Master Agent runs it on the same machine, on its own screen.

1. Download Grok Bot for Linux from https://grok.com/product/download: the `.deb` for Debian and
   Ubuntu, or the AppImage for other systems.
2. Install it:
   ```bash
   sudo apt install ./grok-bot_*_amd64.deb        # the app is then at /opt/Grok Bot/grok-bot
   # or, with the AppImage:
   chmod +x Grok-Bot*.AppImage
   ```
3. Choose **Agents > Add > Grok Bot**. In its window, enter `/opt/Grok Bot/grok-bot` (or the
   AppImage's path) under **Grok Bot app** and choose **Save**. The app starts in the window.
4. Choose **Sign in**. Grok Bot's sign-in page opens in the same window: log in with Google, X,
   Apple, GitHub, email or phone.
5. Grok Bot needs a Grok plan or its trial. Start it in the app if it asks.
6. Grok Bot turns **Ready** once its message box shows. It has one running conversation.

Pages the app opens (its sign-in, links in its answers) open in a Chrome of its own on the same
screen, shown in its window.

### Instinct

Instinct is an assistant you text. Master Agent texts it from your own WhatsApp, through WhatsApp
Web in Instinct's window.

1. Sign up for Instinct at https://instinct.com with your phone number.
2. In the Instinct app, find the WhatsApp number Instinct gives you for messaging it.
3. Choose **Agents > Add > Instinct**. In its window, enter that number under **Instinct's WhatsApp
   number** and choose **Save**.
4. On your phone, open WhatsApp, tap **Settings > Linked devices > Link a device**, and scan the
   code in Instinct's window.
5. Instinct turns **Ready** once your chats show. Tasks go to it as WhatsApp messages from you, and
   its replies come back the same way.

### Poke

Poke is an assistant you text. Master Agent texts it from your own Telegram (or WhatsApp, where Poke
offers it).

1. Sign up for Poke at https://poke.com with your phone number.
2. On poke.com, choose **Telegram** and start the chat with Poke from your phone.
3. Choose **Agents > Add > Poke**. In its window, pick **Telegram** under **Reach Poke on**, enter
   Poke's Telegram username (it starts with `@`), and choose **Save**. For WhatsApp, pick
   **WhatsApp** and enter Poke's WhatsApp number instead.
4. Scan the code in Poke's window with your phone. Telegram: **Settings > Devices > Add Device**.
   WhatsApp: **Settings > Linked devices > Link a device**.
5. Poke turns **Ready** once your chats show.

### Cue (Manus)

Cue is reached on WhatsApp, from your own account.

1. Get Cue at https://cue.im and sign in with your invite code.
2. In the Cue app or on cue.im, choose **WhatsApp** and start the chat with Cue from your phone.
3. Choose **Agents > Add > Cue**. In its window, enter the WhatsApp number of that chat under
   **Cue's WhatsApp number** and choose **Save**.
4. On your phone, open WhatsApp, tap **Settings > Linked devices > Link a device**, and scan the
   code in Cue's window.
5. Cue turns **Ready** once your chats show.

Instinct, Poke and Cue each link as a device of your WhatsApp (or Telegram) account. WhatsApp allows
four linked devices.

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
  in the agents that support one.
  Standard MCP clients can also send the token as `Authorization: Bearer <token>` to `/mcp`.
- **As web pages**: agents that can only browse can open
  `https://<your host>/advisor/<token>/search?q=<words>` and `/advisor/<token>/entry/<id>`.

Agents that work from the provider's cloud reach the advisor only if your Master Agent has a public
HTTPS address (see below). Tell an agent once, in its own conversation, to search the advisor before it
starts and to save what it learns; most agents remember that.

You can also make a token from the command line: `masteragent token "Muse" --secrets`.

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
`MASTERAGENT_NO_SANDBOX=1`. Each agent's log is in `<data>/logs/`.

## Settings

| Variable | Default | |
|---|---|---|
| `MASTERAGENT_PASSWORD` | made on first start | The page's sign-in password |
| `MASTERAGENT_AUTH` | `password` | `proxy` when a signing-in reverse proxy guards the page |
| `MASTERAGENT_HOME` | `~/.masteragent` | Database, agent browser profiles, keys, logs |
| `MASTERAGENT_HOST`, `MASTERAGENT_PORT` | `127.0.0.1`, `8080` | Where the page listens |
| `MASTERAGENT_OWNER` | `the user` | How the answer refers to you |
| `CHROME_PATH` | found on its own | Chrome or Chromium |
| `MASTERAGENT_HEADLESS` | off | Run agent browsers headless (many sites refuse them) |
| `MASTERAGENT_NO_SANDBOX` | off | Start Chrome without its sandbox |
| `MASTERAGENT_CDP_PORT` | `9300` | First DevTools port for the agents' browsers |
| `MASTERAGENT_TASK_MINUTES` | `20` | Longest wait for slow agents after the last message |

Settings can also go in `<MASTERAGENT_HOME>/.env`.

## Adding another agent

**Agents > Add** also takes any agent's web address. Master Agent gives it its own Chrome, finds its
message box (the lowest text box on the page), sends, and reads the text that appears after your
message. To drive a site exactly, write a driver for it in `masteragent/drivers/` (see `muse.py`)
and add it to `masteragent/catalog.py`.

If an agent shows a button it needs you to press (an approval, a choice), its card on the task says
**Needs you**; open its window and press it, and its work carries on.

## HTTP API

Everything the page does is plain HTTP with the session cookie (`POST /login` with `password`):

| | |
|---|---|
| `POST /api/tasks` `{"text": "..."}` | Start a task; returns its id |
| `GET /api/tasks/{id}/live` | Server-sent events: the answer so far and each agent's text |
| `POST /api/tasks/{id}/reply` `{"text": "..."}` | Add a note, or follow up on a finished task |
| `POST /api/tasks/{id}/stop` | Stop it |
| `GET /api/agents`, `POST /api/agents` `{"preset": "muse"}` | List and add agents |
| `POST /api/agents/{key}/settings` `{"contact": "+1..."}` | Save an agent's settings |

## Development

```bash
pip install -e ".[dev,anthropic,gemini]"
pytest
```

The tests use fake agents and a fake model, plus real-browser tests against local pages built like
an agent's chat, WhatsApp Web and Telegram Web (skipped when no Chrome is found).

## License

MIT
