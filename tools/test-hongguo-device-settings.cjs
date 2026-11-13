const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')

const source = readFileSync(path.resolve(__dirname, '../work/hongguo-preview-build/views/DeviceSettingsView.js'), 'utf8')

/** Render the compiled settings view with persistent mock hook state. */
function createSettings() {
  const state = [], saves = []
  let hook = 0
  let stored = null
  let guideOpens = 0
  const scripting = {
    Button: 'Button', HStack: 'HStack', Image: 'Image', Menu: 'Menu', ScrollView: 'ScrollView',
    Spacer: 'Spacer', Text: 'Text', TextField: 'TextField', Toggle: 'Toggle', VStack: 'VStack',
    Script: { metadata: { version: '1.0.6', contributors: [] } },
    /** Keep state across successive virtual renders. */
    useState(initial) {
      const index = hook++
      if (!(index in state)) state[index] = typeof initial === 'function' ? initial() : initial
      return [state[index], value => { state[index] = typeof value === 'function' ? value(state[index]) : value }]
    },
  }
  const module = { exports: {} }
  vm.runInNewContext(source, {
    module, exports: module.exports,
    /** Retain element props and children for assertions. */
    createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }),
    /** Substitute only local settings dependencies. */
    require(specifier) {
      if (specifier === 'scripting') return scripting
      if (specifier === './Common') return { BRAND_COLOR: '#EE5C62', FILL_LEADING: {}, PAGE_FRAME: {} }
      if (specifier === '../core/customPlaybackDevice') return {
        getCustomPlaybackDevice: () => stored,
        setCustomPlaybackDevice: (...values) => { saves.push(values); stored = { did: values[0], iid: values[1], uid: values[2] } },
        clearCustomPlaybackDevice: () => { stored = null },
      }
      throw new Error(`Unexpected module: ${specifier}`)
    },
  })
  /** Re-render after a simulated field change. */
  function render() {
    hook = 0
    return module.exports.DeviceSettingsView({ onOpenGuide: () => { guideOpens++ } })
  }
  return { render, saves, guideOpens: () => guideOpens }
}

/** Find every matching element in a virtual tree. */
function findAll(node, predicate) {
  if (Array.isArray(node)) return node.flatMap(child => findAll(child, predicate))
  if (!node || typeof node !== 'object') return []
  return [
    ...(predicate(node) ? [node] : []),
    ...(node.children ?? []).flatMap(child => findAll(child, predicate)),
  ]
}

test('device page shows separate did, iid and uid inputs beside a red guide link', () => {
  const { render, guideOpens } = createSettings()
  const tree = render()
  const fields = findAll(tree, node => node.type === 'TextField')
  assert.deepEqual(fields.map(field => field.props.title), [
    '设备号 did（必填）', '安装号 iid（选填）', '用户号 uid（选填）',
  ])
  const guide = findAll(tree, node => node.type === 'Button' && node.props.title === '查看指引')[0]
  assert.equal(guide.props.foregroundStyle, '#EE5C62')
  assert.equal(guide.props.buttonStyle, 'plain')
  guide.props.action()
  assert.equal(guideOpens(), 1)
})

test('visible inputs save exact did, iid and uid values only after Save', () => {
  const { render, saves } = createSettings()
  for (const [index, value] of ['123', '456', '789'].entries()) {
    const field = findAll(render(), node => node.type === 'TextField')[index]
    field.props.onChanged(value)
  }
  assert.equal(saves.length, 0)
  const save = findAll(render(), node => node.type === 'Button' && node.props.title === '保存')[0]
  assert.equal(save.props.disabled, false)
  save.props.action()
  assert.deepEqual(saves, [['123', '456', '789']])
  const clear = findAll(render(), node => node.type === 'Button' && node.props.title === '清除')[0]
  clear.props.action()
  assert.deepEqual(findAll(render(), node => node.type === 'TextField').map(field => field.props.value), ['', '', ''])
})
