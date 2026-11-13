const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')

const build = path.resolve(__dirname, '../work/hongguo-preview-build')
const vector = require('./fixtures/hongguo-single-registered-vector.json')

/** Load the compiled production modules with a queued Scripting network adapter. */
function createHost(replies) {
  const modules = new Map(), requests = []
  /** Resolve local modules and replace only the Scripting fetch API. */
  function load(name) {
    if (modules.has(name)) return modules.get(name)
    const module = { exports: {} }
    modules.set(name, module.exports)
    vm.runInNewContext(readFileSync(path.join(build, `${name}.js`), 'utf8'), {
      module, exports: module.exports, Buffer, Uint8Array, DataView, ArrayBuffer, BigInt,
      URLSearchParams, atob, btoa, console,
      /** Route imports through the test loader without changing production code. */
      require(specifier) {
        if (specifier === 'scripting') return {
          /** Consume one prepared reply per network request. */
          async fetch(url, options) {
            requests.push({ url, options })
            assert.ok(replies.length > 0, 'unexpected network request')
            const reply = replies.shift()
            if (reply instanceof Error) throw reply
            return reply
          },
        }
        if (specifier.startsWith('.')) return load(path.posix.join(path.posix.dirname(name), specifier))
        return require(specifier)
      },
    }, { filename: name })
    return module.exports
  }
  return { load, requests }
}

/** Return an anonymous registration response with integer IDs beyond Number.MAX_SAFE_INTEGER. */
function registrationReply(deviceId) {
  return { ok: true, status: 200, text: async () =>
    `{"device_id":${deviceId},"install_id_str":"7000000000000000002"}` }
}

/** Return a model response without exposing signed headers or media locations. */
function modelReply() {
  return { ok: true, status: 200, text: async () => JSON.stringify({
    code: 0, data: { video_model: { video_list: [{ codec_type: 'bytevc1' }] } },
  }) }
}

test('single-episode Argus, Gorgon and Ladon match the independent fixed vector', () => {
  const { load } = createHost([])
  const signer = load('core/singlePlayback')
  assert.equal(signer.singleArgus(vector.query, vector.body, vector.ts, vector.nonce), vector.argus)
  assert.equal(signer.singleGorgon(vector.query, vector.body, vector.ts), vector.gorgon)
  assert.equal(signer.singleLadon(vector.ts, 0x04030201), vector.ladon)
})

test('registered single request keeps exact large IDs and excludes obsolete Medusa headers', async () => {
  const { load, requests } = createHost([registrationReply('7000000000000000001'), modelReply()])
  const model = await load('core/singlePlayback').fetchSingleVideoModel('7703473857562151961')
  assert.equal(JSON.parse(model).video_list.length, 1)
  assert.equal(requests.length, 2)
  const registration = new URL(requests[0].url)
  const playback = new URL(requests[1].url)
  assert.equal(registration.pathname, '/service/2/device_register/')
  assert.equal(playback.pathname, '/novel/player/video_model/v1/')
  assert.equal(playback.searchParams.get('device_id'), '7000000000000000001')
  assert.equal(playback.searchParams.get('iid'), '7000000000000000002')
  assert.equal(playback.searchParams.has('ts'), false)
  assert.equal(requests[1].options.headers['X-Medusa'], undefined)
  assert.equal(requests[1].options.headers.Cookie, undefined)
  assert.deepEqual(Buffer.from(requests[1].options.headers['X-Argus'], 'base64').subarray(0, 2), Buffer.from([0x3c, 0xcc]))
  assert.equal(requests[1].options.headers['X-Khronos'], String(Math.floor(Number(playback.searchParams.get('_rticket')) / 1000)))
})

test('confirmed empty model refreshes identity once and stops after a second empty body', async () => {
  const { load, requests } = createHost([
    registrationReply('7000000000000000001'),
    { ok: true, status: 200, text: async () => '' },
    registrationReply('7000000000000000003'),
    { ok: true, status: 200, text: async () => '' },
  ])
  await assert.rejects(load('core/singlePlayback').fetchSingleVideoModel('7703473857562151961'), /空响应/)
  assert.equal(requests.length, 4)
  assert.equal(new URL(requests[1].url).searchParams.get('device_id'), '7000000000000000001')
  assert.equal(new URL(requests[3].url).searchParams.get('device_id'), '7000000000000000003')
})
