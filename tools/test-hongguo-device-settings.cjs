const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')

const source = readFileSync(path.resolve(__dirname, '../work/hongguo-preview-build/views/DeviceSettingsView.js'), 'utf8')

/** Render the compiled device page while recording prompts, saved values, and hook state. */
function createSettings() {
  const state = [], saves = [], prompts = [], answers = []
  let hook = 0
  let stored = null
  let guideOpens = 0
  const scripting = {
    Button: 'Button', HStack: 'HStack', Image: 'Image', ScrollView: 'ScrollView',
    Spacer: 'Spacer', Text: 'Text', VStack: 'VStack',
    /** Keep hook state across successive virtual renders. */
    useState(initial) {
      const index = hook++
      if (!(index in state)) state[index] = typeof initial === 'function' ? initial() : initial
      return [state[index], value => { state[index] = typeof value === 'function' ? value(state[index]) : value }]
    },
  }
  const module = { exports: {} }
  vm.runInNewContext(source, {
    module, exports: module.exports,
    Dialog: {
      /** Return one queued answer for the one field that was tapped. */
      async prompt(options) { prompts.push(options); return answers.shift() },
    },
    /** Retain element props and children for assertions. */
    createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }),
    /** Substitute only device page dependencies. */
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
  /** Re-render after a simulated dialog action. */
  function render() {
    hook = 0
    return module.exports.DeviceSettingsView({ onOpenGuide: () => { guideOpens++ } })
  }
  return { render, saves, prompts, answers, guideOpens: () => guideOpens }
}

/** Find matching virtual elements in the rendered page. */
function findAll(node, predicate) {
  if (Array.isArray(node)) return node.flatMap(child => findAll(child, predicate))
  if (!node || typeof node !== 'object') return []
  return [
    ...(predicate(node) ? [node] : []),
    ...(node.children ?? []).flatMap(child => findAll(child, predicate)),
  ]
}

/** Return the field row whose label matches the requested identifier. */
function fieldButton(tree, field) {
  return findAll(tree, node => node.type === 'Button'
    && node.children.some(child => findAll(child, item => item.type === 'Text'
      && String(item.children[0]).includes(field)).length > 0))[0]
}

test('each field opens its own descriptive prompt; cancel leaves values unchanged', async () => {
  const { render, answers, prompts, guideOpens } = createSettings()
  const guide = findAll(render(), node => node.type === 'Button' && node.props.title === '查看指引')[0]
  assert.equal(guide.props.foregroundStyle, '#EE5C62')
  guide.props.action()
  assert.equal(guideOpens(), 1)

  answers.push(null)
  await fieldButton(render(), 'did').props.action()
  assert.equal(prompts.length, 1)
  assert.equal(prompts[0].title, '设备号 did')
  assert.match(prompts[0].message, /device_id/)
  assert.equal(fieldButton(render(), 'did').children[0].children[2].children[0], '未填写')
  assert.equal(fieldButton(render(), 'iid').props.disabled, true)
  assert.equal(findAll(render(), node => node.type === 'Button' && node.props.title === '保存').length, 0)
  assert.equal(findAll(render(), node => node.type === 'Text' && node.children[0] === '未配置').length, 0)
})

test('each confirmed dialog saves immediately and Clear resets rows', async () => {
  const { render, saves, answers, prompts } = createSettings()
  for (const [field, value] of [['did', '123'], ['iid', '456'], ['uid', '789']]) {
    answers.push(value)
    await fieldButton(render(), field).props.action()
  }
  assert.deepEqual(prompts.map(prompt => prompt.title), ['设备号 did', '安装号 iid', '用户号 uid'])
  assert.match(prompts[1].message, /留空/)
  assert.deepEqual(saves, [['123', '', ''], ['123', '456', ''], ['123', '456', '789']])
  findAll(render(), node => node.type === 'Button' && node.props.title === '清除设备号')[0].props.action()
  assert.equal(fieldButton(render(), 'did').children[0].children[2].children[0], '未填写')
})
