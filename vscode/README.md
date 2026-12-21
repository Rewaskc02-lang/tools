# Rattle and AnTT for VS Code

Edit [Rattle](https://github.com/anthropics/rattle) programs in `.rt` files and AnTT proofs in `.antt` files. The extension highlights contracts, tuple fields, proof terms, holes and tactics. It adds comment commands, bracket pairing, snippets and the `$rattle` build problem matcher.

This is an independent RattleStack extension. It has no runtime dependencies or activation code. Opening a file never launches a compiler. Highlighting describes the syntax seen in RattleStack Core and RattleBench, and does not type-check code or verify proofs.

In [Core math](https://github.com/rattle-stack/core/tree/main/math), the grammar recognizes `f32` and `f64` in type arguments and paths such as `f32::from_bits`. It highlights each literal (`0.5`, `1.0f32`, `2.5e-4f64`) as one number and keeps tuple fields such as `result.0` separate. Both `#[total]` and the crate-level `#![total]` are recognized.

## Install locally

Use VS Code 1.85 or later. If you already have the VSIX, choose **Extensions → … → Install from VSIX…** and select it.

To build a local copy with Node.js 22+ and npm, run these commands from the `vscode` directory of the Tools checkout.

```sh
npx --yes --ignore-scripts --package=@vscode/vsce@4.1.1 vsce package --no-dependencies --out rattle-antt.vsix
code --install-extension ./rattle-antt.vsix
```

The first command fetches the VS Code packaging tool. It does not publish anything. If the `code` command is unavailable, use the Extensions menu to install the file.

## Try it in a new file

Save a blank file as `lib.rt`. Type `rtfn`, invoke **Trigger Suggest** and choose the total function snippet. Tab through the name, parameter and type. Editing the parameter updates its occurrences in the postcondition and body. If suggestions are disabled, use **Snippets: Insert Snippet** from the Command Palette.

```rattle
#[total]
pub fn identity(value: u16) -> u16
    ensures preserved { result ≡ value }
{
    value
}
```

In an empty `proofs/Lib.antt`, insert `atproofs` to set up the default automatic tactic. For an existing module, use the smaller proof snippets in place. Double-clicking a generated name such as `identity-returns-clause-preserved` selects the whole name.

| In Rattle | Inserts |
| --- | --- |
| `rtfn` | Total identity function with a named guarantee |
| `rtreq`, `rtens` | Precondition or postcondition |
| `rtcase` | Named guarantee with a conditional premise |
| `rtif` | Two-branch expression |
| `rteq`, `rtle`, `rtimp` | `≡`, `≤`, `→` |

| In AnTT | Inserts |
| --- | --- |
| `atproofs` | Proof module and automatic tactic declaration |
| `atgoal` | Import and definition for a generated goal |
| `atrecord`, `athole` | Return proof record or named hole |
| `atcases` | Case split on an `inl` or `inr` branch |
| `atlam`, `atmap`, `atarr` | `λ`, `↦`, `→` |
| `atnat`, `ateq`, `atlevel`, `atinst` | `ℕ`, `≡`, `𝓁`, `⦃ ⦄` |

For `atgoal`, use the crate name and generated goal identifier printed by the compiler. Omit the final `-goal` when filling the second tab stop. For `atcases`, import `inl` and `inr` from `std.Logic` and supply the branch path from the proof context. A placeholder or a suggested tactic may leave obligations open.

## Jump to errors from a build

In a trusted Bazel workspace with a working Rattle toolchain, add `"problemMatcher": "$rattle"` to your existing build task. For example, open the [Core](https://github.com/rattle-stack/core) checkout at its root and use the following `.vscode/tasks.json`. Set `RATTLE_HOME` in the environment VS Code inherits to the directory containing `rattle/MODULE.bazel`.

```json
{
  "version": "2.0.0",
  "tasks": [
    {
      "label": "Check Rattle bytes",
      "type": "process",
      "command": "bazel",
      "args": [
        "build",
        "--override_module=rattle=${env:RATTLE_HOME}/rattle",
        "--color=no",
        "--noshow_progress",
        "//bytes:stack_bytes"
      ],
      "group": "build",
      "problemMatcher": "$rattle"
    }
  ]
}
```

Run **Tasks: Run Build Task** and open **Problems**. Select a diagnostic to jump to its reported line and column. Use a target from your workspace if you are outside Core.

The matcher expects an unprefixed `error:` or `warning:` message immediately followed by `--> path:line:column` for a `.rt` or `.antt` file. Use uncolored output. Relative paths should resolve from the open workspace folder. Generated paths may point into a separate build directory. For unresolved goals the compiler location points to the **function declaration**. Read the terminal or use [Rattle Goals](https://github.com/rattle-stack/tools/tree/main/goals) for each individual goal line and its reported values. Always check the build exit status.

## Development

```sh
npm ci --ignore-scripts
npm test
```

The tests use the real TextMate and Oniguruma libraries, check snippet defaults and editing rules, and exercise the task matcher. In the full Tools checkout they also read the two compiler logs in `../goals/fixtures`. The VSIX excludes the tests and both development libraries.

## License

Apache License 2.0. See [LICENSE](https://github.com/rattle-stack/tools/blob/main/vscode/LICENSE) and [NOTICE](https://github.com/rattle-stack/tools/blob/main/vscode/NOTICE) for proof template attribution.
