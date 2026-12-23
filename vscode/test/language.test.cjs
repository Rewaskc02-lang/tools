'use strict'
const assert = require('node:assert/strict')
const { test } = require('node:test')
const { existsSync, readFileSync } = require('node:fs')
const { resolve } = require('node:path')
const { analyze, completions, identify, indentation } = require('../src/language')
const { scan, MAX_LENGTH } = require('../src/scan')

function at(source) {
  const offset = source.indexOf('¦')
  assert.notEqual(offset, -1)
  const model = analyze(source.replace('¦', ''))
  return {
    model, offset,
    labels: completions(model, offset).map(item => item.label),
    info: identify(model, offset),
  }
}

function format(text, options = { insertSpaces: true, tabSize: 4 }) {
  const edits = indentation(analyze(text), options)
  let result = text
  for (const { start, end, replacement } of edits.reverse()) {
    assert.match(result.slice(start, end), /^[ \t]*$/)
    assert.match(replacement, /^[ \t]*$/)
    result = result.slice(0, start) + replacement + result.slice(end)
  }
  assert.equal(indentation(analyze(result), options).length, 0, 'formatter must be idempotent')
  return result
}

test('delimiter checks use the opening and closing source offsets', () => {
  for (const [a, b] of [['(', ')'], ['[', ']'], ['{', '}'], ['⦃', '⦄'], ['⟦', '⟧']]) {
    assert.deepEqual(scan(a + b).problems, [])
    assert.equal(scan(a).problems[0].code, 'unclosed-delimiter')
    assert.equal(scan(b).problems[0].code, 'unexpected-close')
  }
  const sample = '/* 🐍 */ fn test() { let a = [1, 2); }'
  const [problem] = scan(sample).problems
  assert.equal(problem.code, 'mismatched-close')
  assert.equal(problem.start, sample.indexOf(');'))
  assert.equal(sample.slice(problem.start, problem.end), ')')
  assert.ok(problem.message.includes(']'))
})

test('nested comments, escaped quotes, lifetimes, bytes and raw strings stay opaque', () => {
  const source = [
    '/* outer } /* requires {} */ fn hidden() { */',
    "fn read<'a>(p: &'a str) {",
    "    let ch = '}'; let a = b'('; let b = b'\\'';",
    '    let s = "esc \\" ] // }";',
    '    let raw = br##" quote "# /* } ',
    '     fn hidden() { // ensures {}"##;',
    "    'outer: loop { break 'outer; }",
    '    // let invalid = {',
    '}',
  ].join('\n')
  const model = analyze(source)
  assert.deepEqual(model.problems, [])
  assert.deepEqual(model.symbols.map(s => s.name), ['read'])
  assert.equal(format(source), source)
})

test('reports unfinished literals and block comments at their openers', () => {
  for (const [text, kind] of [['/* a /* b */', 'unclosed-comment'], ['"unfinished', 'unclosed-literal'],
    ['br##"abc"#', 'unclosed-literal'], ["b'c", 'unclosed-literal'], ['"tail\\', 'unclosed-literal']]) {
    assert.equal(scan(text).problems[0].code, kind)
    assert.equal(scan(text).problems[0].start, 0)
  }
})

test('only a structurally empty contract warns, including named clauses', () => {
  const source = 'fn test() requires {} ensures hold { /* reason */ } { true }'
  assert.deepEqual(analyze(source).problems.map(d => [d.code, source.slice(d.start, d.end)]),
    [['empty-clause', 'requires'], ['empty-clause', 'ensures']])
  for (const text of [
    'fn test() ensures { false } { true }',
    'fn test() ensures { result ≡ "}" } {}',
    'if requires {}', 'ghost { from native.List use get_or };', 'example! { ensures {} }',
  ]) assert.deepEqual(analyze(text).problems, [], text)
})

test('completion omits code in comments, literals and macro input', () => {
  for (const text of ['// pub ¦', '/* outer /* inner */ en¦ */', 'b"ensu¦res"', "b'¦x'",
    'r#"requires ¦"#', 'fn f() { format!(foo ¦); }', 'ghost { fn ¦ }', '"open ¦']) {
    assert.deepEqual(at(text).labels, [], text)
  }
  assert.ok(at('/* ok */ en¦').labels.includes('ensures'))
  assert.ok(at('"ok" pub fn f() { ret¦ }').labels.includes('return'))
})

test('suggests attributes, types, declarations, imports, and integer limits in context', () => {
  assert.deepEqual(at('#![to¦]').labels, ['total'])
  assert.deepEqual(at('#[ne¦]').labels, ['never_panics'])
  assert.deepEqual(at('u32::¦').labels, ['MIN', 'MAX'])
  assert.deepEqual(at('foo::¦').labels, [])
  assert.deepEqual(at('let x: u1¦').labels, ['u16', 'u128'])
  assert.deepEqual(at('struct Packet {} fn parse() -> Pac¦').labels, ['Packet'])
  const source = 'use stack_binary::{read_u16_be, read_u16_le}; use crate::other as aux;\n' +
    'fn read_more() {} fn f() { ¦ }'
  const { labels } = at(source)
  for (const name of ['read_u16_be', 'read_u16_le', 'read_more', 'aux']) assert.ok(labels.includes(name))
  assert.ok(!labels.includes('other'))
})

test('contract suggestions include the right parameters, logical operators and return fields', () => {
  const sample = 'fn f(a: u8, b: (u32, u32)) -> (u8, Result<X,Y>, (u8,u8))\n'
  const values = at(sample + 'requires { ¦ } {}').labels
  for (const name of ['a', 'b', '≡', '→', '≤', '×']) assert.ok(values.includes(name))
  for (const name of ['result', 'let', 'impl']) assert.ok(!values.includes(name))
  assert.deepEqual(at(sample + 'ensures ok { res¦ } {}').labels, ['result'])
  assert.deepEqual(at(sample + 'ensures ok { result.¦ } {}').labels, ['0', '1', '2'])
  assert.deepEqual(at(sample + 'ensures { result eq¦ } {}').labels, ['≡'])
  assert.deepEqual(at('fn f() -> (u8,) ensures { result.¦ } {}').labels, ['0'])
  assert.deepEqual(at('fn f() -> u8 ensures { result.¦ } {}').labels, [])
})

test('contract fields follow the declared reference and which side of the call is visible', () => {
  const signature = "fn fill<'a>(source: &'a [u8], out: &mut [u8]) -> bool "
  assert.deepEqual(at(signature + 'requires { source.¦ } {}').labels, ['now'])
  assert.deepEqual(at(signature + 'requires { out.¦ } {}').labels, ['old'])
  assert.deepEqual(at(signature + 'ensures { out.¦ } {}').labels, ['old', 'new'])
  assert.deepEqual(at(signature + '{ out.¦ }').labels, [])
  assert.deepEqual(at('fn swap(&mut self) ensures { self.n¦ } {}').labels, ['new'])
})

test('local names respect function and block boundaries, declaration order and shadowing', () => {
  const start = 'fn first(a: u8) { let stray = a; } fn f(packet: &[u8]) {\n' +
    '    let mut offset = 1; let (end, word, _) = read(packet, offset);'
  const doc = start + '\n    { let inner = 9; } ¦ let after = 4; }'
  const { labels } = at(doc)
  for (const name of ['offset', 'packet', 'end', 'word', 'first']) assert.ok(labels.includes(name))
  for (const name of ['a', 'stray', 'inner', 'after', '_']) assert.ok(!labels.includes(name))
  const scope = 'fn f(x: u8) { let x = x; { let x = 9; x } x }'
  const m = analyze(scope)
  const xs = Array.from(scope.matchAll(/\bx\b/g), hit => hit.index)
  for (const [usage, binding] of [[2, 0], [4, 3], [5, 1]]) {
    assert.equal(identify(m, xs[usage]).definition.start, xs[binding])
  }
})

test('navigation stays in this document and declines ambiguous, qualified and hidden names', () => {
  const text = 'fn actual(a: u16) -> u16 { a } fn caller() { act¦ual(7) }'
  assert.equal(at(text).info.definition.start, 3)
  assert.equal(at(text).info.detail, 'fn actual(a: u16) -> u16')
  assert.equal(at('fn x() {} fn x() {} fn f() { ¦x() }').info, undefined)
  assert.equal(at('fn x() {} fn f() { y.¦x() }').info, undefined)
  assert.equal(at('fn x() {} // ¦x()').info, undefined)
  assert.equal(at('fn x() {} "x¦"').info, undefined)
  assert.ok(at('fn x() ensu¦res { true } {}').info.detail.includes('postcondition'))
})

test('formatting changes leading indentation only, preserving contract and body alignment', () => {
  const source = 'pub fn read(\na: u32,\n) -> u32\nrequires { true }\nensures kept {\nresult ≡ a\n}\n{\nif a > 1 {\na\n} else {\n1\n}\n}'
  const expected = ['pub fn read(', '    a: u32,', ') -> u32', '    requires { true }', '    ensures kept {',
    '        result ≡ a', '    }', '{', '    if a > 1 {', '        a', '    } else {', '        1', '    }', '}'].join('\n')
  assert.equal(format(source), expected)
  assert.equal(format(source.replaceAll('\n', '\r\n'), { tabSize: 4, insertSpaces: false }),
    expected.replaceAll('    ', '\t').replaceAll('\n', '\r\n'))
  assert.equal(format(source, { tabSize: 2, insertSpaces: true }), expected.replaceAll('    ', '  '))
})

test('formatter skips broken structure, multiline contents, blank lines, macros and wrapped operators', () => {
  const nested = 'fn f()\n    ensures data {\n        result ≡ (set (set data a b)\n                (a + 1) c)\n    }\n{}'
  assert.equal(format(nested), nested)
  for (const source of ['   fn incom(', '  fn bad() {]', '  fn foo() ensures {} {}', '    /* unfinished']) {
    assert.equal(format(source), source)
  }
  const source = [
    'fn f() {', 'let x = r##"', ' {', ' }"##;   ', ' // keep', '    ', 'log!(',
    '  a,', '  b,', ');', '/* open', '    keep', '*/', 'a', '        & b', '}',
  ].join('\n')
  assert.equal(format(source), source.replace('let x =', '    let x =').replace('log!(', '    log!(')
    .replace('\na\n', '\n    a\n'))
})

test('oversized, deeply nested and punctuation-heavy input has bounded work and diagnostics', () => {
  for (const text of [' '.repeat(MAX_LENGTH + 1), '('.repeat(130), ';'.repeat(65000)]) {
    const m = analyze(text)
    assert.equal(m, null)
    assert.deepEqual(completions(m, 1), [])
    assert.deepEqual(indentation(m, {}), [])
  }
  assert.equal(analyze('}'.repeat(500)).problems.length, 50)
})

const sample = resolve(__dirname, '../../init/examples/sample_data/codec')
test('package examples have no structural diagnostics or unexpected indentation edits', {
  skip: existsSync(sample) ? false : 'requires the sibling init/examples in Tools',
}, () => {
  for (const crate of ['text', 'wire']) {
    const text = readFileSync(resolve(sample, crate, 'src/lib.rt'), 'utf8')
    const model = analyze(text)
    assert.deepEqual(model.problems, [])
    assert.equal(format(text), text)
    assert.equal(model.symbols.length, 1)
  }
})
