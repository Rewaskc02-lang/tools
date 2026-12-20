const assert = require('node:assert/strict')
const { readFileSync, existsSync } = require('node:fs')
const { resolve } = require('node:path')
const { test, before } = require('node:test')
const tm = require('vscode-textmate')
const onig = require('vscode-oniguruma')
const manifest = require('../package.json')
const { languages, grammars, snippets, problemMatchers } = manifest.contributes
const read = path => readFileSync(resolve(__dirname, '..', path), 'utf8')
const json = path => JSON.parse(read(path))
const config = id => json(languages.find(l => l.id === id).configuration)
const snippetSet = id => Object.values(json(snippets.find(s => s.language === id).path))
const syntax = new Map()

before(async () => {
  await onig.loadWASM(readFileSync(require.resolve('vscode-oniguruma/release/onig.wasm')))
  const registry = new tm.Registry({
    onigLib: Promise.resolve(onig),
    async loadGrammar(scope) {
      const grammar = grammars.find(g => g.scopeName === scope)
      assert.ok(grammar, 'unresolved grammar ' + scope)
      return tm.parseRawGrammar(read(grammar.path), grammar.path)
    }
  })
  for (const { language, scopeName } of grammars) {
    syntax.set(language, await registry.loadGrammar(scopeName))
  }
})

// Keep the rule stack across lines. A single-line regexp test would miss
// highlighting that leaks out of an unterminated comment or contract.
function tokenize(language, source) {
  let stack = tm.INITIAL
  const lines = source.split(/\r?\n/).map(line => {
    const result = syntax.get(language).tokenizeLine(line, stack)
    stack = result.ruleStack
    return result.tokens.map(({ startIndex, endIndex, scopes }) => ({
      text: line.slice(startIndex, endIndex),
      scope: scopes.at(-1)
    }))
  })
  assert.equal(stack.depth, 1, 'unexpected open scope at end of input')
  return lines
}

function scoped(line, text, scope) {
  assert.ok(line.some(t => t.text === text && t.scope === scope),
    'Missing ' + text + ' in ' + scope + ': ' + JSON.stringify(line))
}

test('both file types register a matching grammar and snippet set', () => {
  assert.deepEqual(languages.map(l => [l.id, l.extensions]), [
    ['rattle', ['.rt']], ['antt', ['.antt']]
  ])
  for (const { id } of languages) {
    assert.equal(grammars.find(g => g.language === id).scopeName, 'source.' + id)
    assert.ok(syntax.get(id))
    assert.ok(snippetSet(id).length)
  }
  assert.equal(manifest.main, undefined)
  assert.equal(manifest.dependencies, undefined)
  assert.ok(read('LICENSE').includes('Apache License'))
  assert.ok(read('NOTICE').includes('RattleStack'))
})

test('Rattle distinguishes code from logic, labels and tuple fields', () => {
  const lines = tokenize('rattle', [
    'use stack_bytes::read_be;',
    '#[total]',
    'pub fn parcel(lo: u8, hi: u8) -> (u16, u8)',
    '    requires { lo ≤ hi }',
    '    ensures wire { lo < hi → result.0 ≡ hi * 256 + lo }',
    '{',
    '    let result = read_be(0xFF, lo);',
    '    if lo <= hi { (result, 1) } else { (lo as u16, 0) }',
    '}'
  ].join('\n'))
  scoped(lines[0], 'stack_bytes', 'entity.name.namespace.rattle')
  scoped(lines[1], 'total', 'entity.other.attribute-name.rattle')
  scoped(lines[2], 'parcel', 'entity.name.function.rattle')
  scoped(lines[2], 'lo', 'variable.parameter.rattle')
  scoped(lines[2], 'u16', 'storage.type.primitive.rattle')
  scoped(lines[2], '->', 'keyword.operator.rattle')
  scoped(lines[3], 'requires', 'keyword.control.contract.rattle')
  scoped(lines[3], '≤', 'keyword.operator.logical.rattle')
  scoped(lines[4], 'wire', 'entity.name.label.rattle')
  scoped(lines[4], 'result', 'variable.language.result.rattle')
  scoped(lines[4], '0', 'variable.other.member.rattle')
  scoped(lines[4], '→', 'keyword.operator.logical.rattle')
  scoped(lines[4], '≡', 'keyword.operator.logical.rattle')
  scoped(lines[4], '256', 'constant.numeric.rattle')
  scoped(lines[6], 'read_be', 'support.function.rattle')
  scoped(lines[6], '0xFF', 'constant.numeric.rattle')
  assert.ok(!lines[6].some(t => t.scope.includes('language.result')))
  scoped(lines[7], '<=', 'keyword.operator.rattle')
  scoped(lines[7], 'as', 'keyword.operator.cast.rattle')
})

test('comments and strings suppress false keywords and braces', () => {
  const lines = tokenize('rattle', [
    '//! pub fn hidden()',
    '/// ensures { result ≡ 0 }',
    '/* outer /* inner */',
    'fn hidden() */ pub fn exposed()',
    'ensures valid { // }',
    '  result ≡ 1 }',
    '"// fn hidden()" // ensures'
  ].join('\n'))
  assert.equal(lines[0][0].scope, 'comment.line.documentation.rattle')
  assert.equal(lines[1][0].scope, 'comment.line.documentation.rattle')
  scoped(lines[3], 'exposed', 'entity.name.function.rattle')
  scoped(lines[5], 'result', 'variable.language.result.rattle')
  for (const line of lines) {
    assert.ok(!line.some(t => t.text === 'hidden' || t.text === 'ensures' && line !== lines[4]))
  }
  scoped(lines[6], '// fn hidden()', 'string.quoted.double.rattle')
})

test('AnTT preserves generated names and distinguishes tactics from holes', () => {
  const lines = tokenize('antt', [
    'mod proofs ⦃this_target : ThisTarget⦄ where',
    'pub choose-value {𝓁} : obligations.choose-value-needs {𝓁}',
    'choose-value = record {',
    '  returns = λ known. ?answer',
    '}',
    'elim known.if-a-b.branch [',
    '  inl smaller ↦ grind_qf',
    '| inr other ↦ refl -- grind_qf ?answer',
    ']',
    'abbrev pub amount : ℕ → ℕ',
    'pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic'
  ].join('\n'))
  scoped(lines[0], 'proofs', 'entity.name.namespace.antt')
  scoped(lines[0], '⦃', 'punctuation.section.implicit.antt')
  scoped(lines[0], 'ThisTarget', 'storage.type.antt')
  scoped(lines[1], 'choose-value', 'entity.name.function.antt')
  scoped(lines[1], '𝓁', 'variable.language.level.antt')
  scoped(lines[1], 'choose-value-needs', 'variable.other.antt')
  scoped(lines[2], 'record', 'keyword.control.antt')
  scoped(lines[3], 'λ', 'keyword.operator.lambda.antt')
  scoped(lines[3], '?answer', 'variable.language.hole.antt')
  scoped(lines[5], 'if-a-b', 'entity.name.namespace.antt')
  scoped(lines[6], '↦', 'keyword.operator.logical.antt')
  scoped(lines[6], 'grind_qf', 'support.function.tactic.antt')
  scoped(lines[7], 'refl', 'support.function.tactic.antt')
  scoped(lines[7], '-- grind_qf ?answer', 'comment.line.double-dash.antt')
  scoped(lines[9], 'ℕ', 'storage.type.antt')
  scoped(lines[10], 'from', 'keyword.control.import.antt')
  scoped(lines[10], 'default_tactic', 'support.function.tactic.antt')
})

test('line comments, indentation, pairs and AnTT word selection', () => {
  for (const [id, marker] of [['rattle', '//'], ['antt', '--']]) {
    const cfg = config(id)
    assert.equal(cfg.comments.lineComment, marker)
    const increase = new RegExp(cfg.indentationRules.increaseIndentPattern)
    const decrease = new RegExp(cfg.indentationRules.decreaseIndentPattern)
    for (const [open, close] of cfg.brackets) {
      assert.ok(cfg.autoClosingPairs.some(p => p.open === open && p.close === close))
      assert.ok(increase.test('  x ' + open + ' ' + marker + ' comment'))
      assert.ok(decrease.test('  ' + close))
      assert.ok(!increase.test(marker + ' x ' + open))
    }
  }
  const { pattern, flags } = config('antt').wordPattern
  assert.deepEqual('if-a-b.returns ?answer 𝓁 ≡ ℕ'.match(new RegExp(pattern, flags)),
    ['if-a-b', 'returns', '?answer', '𝓁', 'ℕ'])
  for (const { beforeText, action } of config('rattle').onEnterRules) {
    assert.ok(new RegExp(beforeText).test(action.appendText + 'description'))
    assert.ok(!new RegExp(beforeText).test(action.appendText))
  }
})

// Our snippets use only plain numbered stops and mirrors. Expand their
// defaults, rejecting unresolved mirrors and duplicate tab stops.
function expand(body) {
  const text = Array.isArray(body) ? body.join('\n') : body
  const stops = new Map([['0', '']])
  const expanded = text.replace(/\$\{(\d+):([^{}$]+)\}|\$(\d+)/g, (_, index, value, mirror) => {
    if (index) {
      assert.ok(!stops.has(index), 'duplicate stop ' + index)
      stops.set(index, value)
      return value
    }
    assert.ok(stops.has(mirror), 'missing tab stop ' + mirror)
    return stops.get(mirror)
  })
  assert.ok(!expanded.includes('$'), 'unexpanded snippet: ' + expanded)
  return expanded
}

test('snippet defaults tokenize and keep linked identifiers intact', () => {
  const defaults = new Map()
  for (const { id } of languages) {
    for (const { prefix, body, description } of snippetSet(id)) {
      assert.ok(description && prefix && !defaults.has(prefix))
      const text = expand(body)
      tokenize(id, text)
      defaults.set(prefix, text)
    }
  }
  assert.match(defaults.get('rtfn'), /identity\(value: u16\) -> u16\n\tensures preserved \{ result ≡ value \}\n\{\n\tvalue\n\}/)
  assert.equal(defaults.get('atgoal').match(/identity-returns-clause-preserved/g).length, 4)
  assert.ok(defaults.get('atproofs').includes('use auto as default_tactic'))
  assert.equal(defaults.get('atlevel'), '𝓁')
  assert.equal(defaults.get('rtimp'), '→')
})

function diagnostics(log) {
  const [matcher] = problemMatchers
  assert.equal(matcher.name, 'rattle')
  assert.equal(matcher.fileLocation, 'autoDetect')
  const [header, location] = matcher.pattern
  const lines = log.split(/\r?\n/)
  const output = []
  for (let i = 1; i < lines.length; i++) {
    const first = new RegExp(header.regexp).exec(lines[i - 1])
    const next = new RegExp(location.regexp).exec(lines[i])
    if (first && next) {
      output.push({
        severity: first[header.severity], message: first[header.message],
        file: next[location.file], line: Number(next[location.line]),
        column: Number(next[location.column])
      })
    }
  }
  return output
}

test('matches consecutive diagnostics and rejects unrelated or incomplete output', () => {
  const log = [
    'ERROR: Bazel command failed', ' --> unrelated.rt:10:24',
    'error: wrong file kind', ' --> other.py:4:1',
    'error: truncated', 'INFO: next', ' --> stale.rt:1:2',
    'warning: unused', ' --> path with spaces/lib.rt:7:11',
    'error: return type', '   --> C:\\code\\Lib.antt:2:4',
    'error: incomplete'
  ].join('\r\n')
  assert.deepEqual(diagnostics(log), [
    { severity: 'warning', message: 'unused', file: 'path with spaces/lib.rt', line: 7, column: 11 },
    { severity: 'error', message: 'return type', file: 'C:\\code\\Lib.antt', line: 2, column: 4 }
  ])
})

const fixtures = resolve(__dirname, '../../goals/fixtures')
test('matches the original Rattle and AnTT compiler logs', {
  skip: existsSync(fixtures) ? false : 'requires the sibling goals/fixtures in Tools'
}, () => {
  const [rt] = diagnostics(read('../goals/fixtures/distance.log'))
  assert.deepEqual([rt.file, rt.line, rt.column], ['distance-bad/src/lib.rt', 2, 1])
  assert.match(rt.message, /has goals/)
  const [proof] = diagnostics(read('../goals/fixtures/earliest.log'))
  assert.deepEqual([proof.file, proof.line, proof.column], ['broken/proofs/Lib.antt', 10, 24])
  assert.match(proof.message, /two types differ/)
})

test('documented task uses the registered matcher and all prefixes are discoverable', () => {
  const doc = read('README.md')
  const task = JSON.parse(doc.split('```json\n')[1].split('\n```')[0]).tasks[0]
  assert.equal(task.problemMatcher, '$' + problemMatchers[0].name)
  assert.equal(task.type, 'process')
  assert.ok(task.args.includes('--color=no'))
  for (const { id } of languages) {
    for (const { prefix } of snippetSet(id)) assert.ok(doc.includes('`' + prefix + '`'), prefix)
  }
})
