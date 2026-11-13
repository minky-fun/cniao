const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')

const source = readFileSync(path.resolve(__dirname, '../work/hongguo-preview-build/views/SettingsView.js'), 'utf8')

/** Render the compiled settings tree with controlled prompt results and capture saves. */
function createSettings(promptValues) {
  const prompts = [], saves = [], alerts = []
  const scripting = {
    Button: 'Button', HStack: 'HStack', Image: 'Image', Menu: 'Menu', ScrollView: 'ScrollView',
    Spacer: 'Spacer', Text: 'Text', Toggle: 'Toggle', VStack: 'VStack',
    Script: { metadata: { version: '1.0.6', contributors: [] } },
    /** Initialize a component state value without a native renderer. */
    useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
  }
  const module = { exports: {} }
  vm.runInNewContext(source, {
    module, exports: module.exports,
    /** Retain element props so the setting's button action can be exercised. */
    createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }),
    Dialog: {
      /** Return the next simulated native prompt result. */
      prompt: async options => { prompts.push(options.title); return promptValues.shift() },
      /** Record any unexpected error alert. */
      alert: async options => { alerts.push(options) },
    },
    /** Substitute only local settings dependencies. */
    require(specifier) {
      if (specifier === 'scripting') return scripting
      if (specifier === './Common') return { FILL_LEADING: {}, PAGE_FRAME: {} }
      if (specifier === './DeviceGuideView') return { DeviceGuideView: 'DeviceGuideView' }
      if (specifier === '../core/customPlaybackDevice') return {
        getCustomPlaybackDevice: () => null,
        setCustomPlaybackDevice: (...values) => saves.push(values),
        clearCustomPlaybackDevice: () => {},
      }
      if (specifier === '../core/mediaCache') return {
        getAutoCacheEnabled: () => true,
        getAutoCacheEpisodeCount: () => 5,
      }
      throw new Error(`Unexpected module: ${specifier}`)
    },
  })
  const tree = module.exports.SettingsView({ theme: 'system', themeError: '',
    onThemeChange() {}, onOpenCache() {}, onOpenHistory() {}, onExit() {} })
  /** Find the phone device button in the returned virtual tree. */
  function findPhoneButton(node) {
    if (!node || typeof node !== 'object') return null
    if (node.type === 'Button' && node.children[0]?.props?.title === '自己手机的设备号') return node
    for (const child of node.children ?? []) {
      const match = findPhoneButton(child)
      if (match) return match
    }
    return null
  }
  return { action: findPhoneButton(tree).props.action, prompts, saves, alerts }
}

test('canceling any phone device prompt stops the sequence without saving or alerting', async () => {
  for (const results of [[undefined], ['123', undefined], ['123', '', undefined], [null]]) {
    const { action, prompts, saves, alerts } = createSettings([...results])
    await action()
    assert.equal(prompts.length, results.length)
    assert.equal(saves.length, 0)
    assert.equal(alerts.length, 0)
  }
})

test('completed phone device prompts save all three exact fields once', async () => {
  const { action, prompts, saves, alerts } = createSettings(['123', '456', '789'])
  await action()
  assert.equal(prompts.length, 3)
  assert.equal(saves.length, 1)
  assert.deepEqual(saves[0], ['123', '456', '789'])
  assert.equal(alerts.length, 0)
})
