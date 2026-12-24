# Contributing to RattleStack Tools

If a command left you wondering what to do next, show us the command
and the message you wish you had seen. A clearer error, a shorter
example or one extra test makes a good first patch.

[Browse the roadmap](https://github.com/rattle-stack/core/issues/9) and tell us what you want to try. The bundled [Mothlight Vault example](init/examples/reward_game/) is a small place to start. An additional failing trace or a hand-checked counterexample is useful. Never include private application code in a public report.

## Try a tool from the checkout

Use Python 3.11 or newer from the repository root. These examples read
local files and work without an installation or a Rattle compiler.

```sh
python3 -B init/rattle_pack.py init/examples/sample_data/rattle-package.json --list
python3 -B contracts/rattle_contracts.py list --whole-file --public contracts/examples/before.rt
python3 -B goals/rattle_goals.py goals/fixtures/distance.log
```

The first command lists the files in a sample package. The second shows
the public contracts for `reserve` and `capacity`. The third points to a
failed clause in a saved build log.

## Pick a test

| Change | Run from the root |
| --- | --- |
| [Project creation, packages or locks](init/README.md) | `python3 -B -m unittest discover -s init` |
| [Contract inspection](contracts/README.md) | `python3 -B -m unittest discover -s contracts` |
| [Build diagnostics](goals/README.md) | `python3 -B -m unittest discover -s goals` |

For [VS Code](vscode/README.md), use Node.js 22 or newer and npm.
In a fresh checkout run `npm --prefix vscode ci --ignore-scripts`,
then `npm --prefix vscode test`.

For package changes, try the [sample manifest](init/examples/sample_data/rattle-package.json).
Check which files a preview leaves unchanged and what repeating the command
does. For a parser change, add a short, sanitized input next to an existing
example. Check both human-readable and JSON output where the tool supports them.

## Share your change

[Report a problem](https://github.com/rattle-stack/tools/issues/new/choose)
or open a pull request. Include the command, expected output and what you
actually saw. Mention any checks you skipped. A build preview shows the
planned command. For a proof result, include the actual build status.

To list a library you maintain, start with the [package guide](init/PACKAGES.md).
