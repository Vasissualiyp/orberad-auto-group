# orberad-auto-group

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

Orberad places agents in groups by rules, by their siblings and by their repository. For the
agents that no rule places, this plugin asks a model you name which group the work belongs to, or
what a new group should be called. A plugin for [Orberad](https://github.com/Vasissualiyp/orberad).

<img src="docs/screenshots/page.png" width="640" alt="The page Group suggestions: four agents, each with a proposed group, the confidence, the reason and the buttons Accept and Dismiss">

## What it does

- **`suggest` mode** (default) only shows the suggestion, on the page **Group suggestions** (More >
  Pages) and as a `→ group` badge on the card. **Accept** moves the agent as if you had dragged it.
  **Dismiss** hides the suggestion until the agent's text changes.
- **`auto` mode** also moves the agent itself when the model is sure enough
  (`auto_min_confidence`). It makes a new group only with `auto_new_groups = true`. Your grouping
  rules still rank above such a move. An agent it placed once and that was taken out again is only
  suggested from then on.
- It never overwrites an assignment (by hand, inherited or automatic) and never creates rules.

## What you need

- [Orberad](https://github.com/Vasissualiyp/orberad) with plugin interface 1.12 or newer (below 2).
- A model: an OpenAI- or Ollama-compatible HTTP server, or a program such as a coding harness in
  one-shot mode. Without one nothing is suggested.
- No third-party Python package and no other plugin.
- It works on the hub only (`[fleet] hub`, by default this machine): the passes run in its web
  server. The page opens on any server and says where suggestions are made.

## Install

1. [Install Orberad](https://github.com/Vasissualiyp/orberad#install).
2. Add the plugin:

   ```sh
   orberad plugin add https://github.com/Vasissualiyp/orberad-auto-group
   ```

3. It is off until you turn it on and name a model. With Ollama on the same computer, add to
   `config.toml`:

   ```toml
   [plugins.auto-group]
   enabled = true

   [plugins.auto-group.model]
   kind = "http"
   api = "ollama"
   url = "http://127.0.0.1:11434"
   model = "a-small-model"       # a model you have pulled
   ```

   Other servers and harnesses: [docs/model.md](docs/model.md).

4. Restart the server: `orberad web restart`.
5. See that it works: `orberad auto-group` prints the suggestions and, last, the mode, the model and
   the calls of the day. The page is under More > Pages.

### From a checkout

Name the folder in the config file in place of `orberad plugin add`, then restart the server:

```toml
[plugins]
paths = ["~/src/orberad-auto-group"]
```

### Update, switch off, remove

```sh
orberad plugin update auto-group      # for a plugin added from git
orberad plugin disable auto-group     # `orberad plugin enable auto-group` turns it on again
orberad plugin remove auto-group      # keeps your settings; --purge deletes its stored data too
orberad web restart                    # after any of these
```

A checkout named in `[plugins] paths` is updated with `git pull` and removed by taking it out of the
file. More: [plugins in Orberad](https://github.com/Vasissualiyp/orberad/blob/main/docs/plugins.md).

## Use it

1. Work as usual. Every minute the server asks about agents that no rule places.
2. A card with a suggestion carries a `→ group` badge:

   <img src="docs/screenshots/badge.png" width="700" alt="The list of agents with the badge → Sample app on three cards, and a chat beside it">

3. Open **Group suggestions** and press **Accept** or **Dismiss**. On a phone:

   <img src="docs/screenshots/page-phone.png" width="300" alt="Group suggestions on a phone">

From the command line (an agent may list, but not run, accept or dismiss):

```
$ orberad auto-group
d1b8c5  box1/fake-fx19  -> docs  [conf 0.86] release notes belong with the documentation
578175  box2/claude-fx05  -> new group Sample app  [conf 0.82] works in the sample-app project
mode: suggest, model: http openai a-small-model, calls today: 4/60
```

`orberad auto-group accept HOST/KEY` moves that agent into the suggested group, and
`orberad auto-group dismiss HOST/KEY` hides the suggestion. `orberad auto-group run` makes one pass now, also
while `enabled` is off; use it from your own scheduler if you want passes without a web server. `run --dry-run` asks the model but stores and
writes nothing (those calls are not counted). `run` marks each agent `suggested`, `written`,
`unsure: …`, `failed: …`, `dismissed`, `grouped` (placed meanwhile) or `deferred` (no call left).
Every command takes `--json`. `run` exits with 3 off the hub or inside an agent, and 2 without a
model.

The pictures and the output show made-up data; the answers come from the stand-in model of the
tests.

## Settings

In `[plugins.auto-group]`.

| Setting               | Default     | Meaning                                                                         |
| --------------------- | ----------- | ------------------------------------------------------------------------------- |
| `enabled`             | `false`     | ask in the background                                                           |
| `mode`                | `"suggest"` | `"suggest"` or `"auto"`                                                         |
| `min_confidence`      | `0.6`       | 0 to 1: below it an answer counts as unsure                                     |
| `auto_min_confidence` | `0.8`       | 0 to 1: auto mode moves only from here                                          |
| `auto_new_groups`     | `false`     | auto mode may create proposed groups                                            |
| `max_per_day`         | `60`        | model calls a day (UTC), 0 to 10000                                             |
| `max_per_pass`        | `4`         | 1 to 50                                                                         |
| `interval_s`          | `60`        | seconds between passes, 10 to 3600                                              |
| `max_groups`          | `30`        | groups shown to the model, 1 to 100                                             |
| `model` (table)       | none        | see [docs/model.md](docs/model.md); absent or `kind = ""`: nothing is suggested |

The Settings page (the "Settings" link of the plugin on the Plugins page) can change the settings
above except `[plugins.auto-group.model]`, of which it can change only the model name. A change needs a
restart of the server. A bad value gives the default, and `orberad auto-group` says so.

## Privacy and security

The only thing sent out is the question to the model you configured. It is asked only about an agent that no
rule places, and holds:

- the agent's host name, kind, directory, branch and project name, its first prompt (600
  characters) and last prompt (300);
- your groups' ids, names, descriptions, keywords, the last part of their rules' paths or project
  names, and up to three tasks of their agents (80 characters each).

It is redacted with core's secret patterns (and `ORBERAD_REDACT_EXTRA`), which is best effort, and
capped at 4096 bytes. The reply is not trusted: only a JSON object of the exact shape is used, group
ids are checked against your groups, new names are restricted, and the reason is shown as one line
of plain text.

A command runs in a new empty directory with a cleaned environment and bounded time and output. It
never shows up as an agent. A harness may still list such one-shot sessions in its own session list.

Answers are cached (an accepted one for 30 days, "unsure" for 24 hours, a failed call for 15
minutes) in `<state>/plugins/auto-group/state.json`.

Accepting needs a person: the page's buttons are for the owner and are audited, and an agent may
list the suggestions but may not run `run`, `accept` or `dismiss`.

The plugin cannot force a harness to run without tools: see [docs/model.md](docs/model.md).

## Limits / not verified yet

- On a card with a long title the badge can be cut off.
- The page counts model calls ("Calls today"), not agents.
- The tests use a stand-in model. No real model server or harness was tried.

## For other plugins

- stream event: `x.auto-group.changed {"count"}`;
- route: `GET /api/x/auto-group/suggestions`.

## Development

Python 3.11 or newer and a checkout of orberad. The plugin itself is not installed: the tests
load it from this directory.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e "path/to/orberad[dev]"   # pytest, Playwright, ruff
playwright install chromium                    # for the browser tests

python -m pytest -q                            # -m "not e2e" leaves the browser tests out
ruff format --check . && ruff check .
orberad plugin check .
```

## Licence

AGPL-3.0-or-later, see [LICENSE](LICENSE).
