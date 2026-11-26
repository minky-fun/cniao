const assert = require('node:assert/strict')
const { test } = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const Module = require('node:module')
const crypto = require('node:crypto')
const zlib = require('node:zlib')
const https = require('node:https')
const build = path.resolve(__dirname, '../work/hongguo-preview-build/core')
const source = path.resolve(__dirname, '../scripts/HG 短剧')
let transport
const original = Module._load
/** Supply a controlled host while executing the actual compiled production modules. */
Module._load = function(name) {
  if (name === 'scripting') return { fetch: (...args) => transport(...args), Script: { directory: source } }
  return original.apply(this, arguments)
}
global.FileManager = { readAsBytesSync: file => fs.readFileSync(file) }
global.Storage = { get: () => undefined }
const codec = require(path.join(build, 'sessionCodec.js'))
const multi = require(path.join(build, 'multiPlayback.js'))

/** Build a synthetic encrypted response using no captured devices or credentials. */
function responsePacket(token, status) {
  const body = codec.exchangeBody(codec.proto([[1, token], [2, status * 2]]), 1700000000000, codec.sdkExchangeKey())
  const cipher = codec.fields(body).get(4)
  return codec.proto([[1, 0x20120312 * 2], [2, 2], [6, cipher]])
}
/** Adapt binary mock responses to the documented Scripting response methods. */
function reply(body) {
  const data = Buffer.isBuffer(body) ? body : Buffer.from(JSON.stringify(body))
  return { ok: true, status: 200, text: async () => data.toString(), arrayBuffer: async () => Uint8Array.from(data).buffer }
}

test('SDI validates binary framing, preserves its session token, and rejects malformed packets', () => {
  const key = codec.sdkExchangeKey()
  assert.equal(key.length, 32)
  const packet = responsePacket('synthetic-session-token', 200)
  assert.deepEqual(codec.exchangeResult(packet, key), { token: 'synthetic-session-token', status: 200 })
  assert.throws(() => codec.exchangeResult(packet.subarray(0, 7), key))
  assert.throws(() => codec.fields(Buffer.from([0x0a, 0xff, 0xff])))
})

test('parallel episodes share one registration and two SDI exchanges, then sign exact gzip bytes', async () => {
  if (process.env.HG_LIVE_TEST === '1') return
  let registrations = 0, exchanges = 0, plays = 0, did, iid, cdid, expire = false
  const videos = ['7704521280636079128', '7710060550142561305']
  /** Validate the outgoing production wire contract and return bounded synthetic responses. */
  transport = async (url, options) => {
    const parsed = new URL(url)
    if (parsed.pathname.includes('device_register')) {
      registrations++
      const payload = JSON.parse(options.body)
      cdid = payload.header.cdid
      did = '1234567890123456789'; iid = '2234567890123456789'
      return reply({ device_id_str: did, install_id_str: iid })
    }
    assert.equal(parsed.searchParams.get('device_id'), did)
    assert.equal(parsed.searchParams.get('iid'), iid)
    assert.equal(parsed.searchParams.get('cdid'), cdid)
    assert.equal(options.headers['X-SS-STUB'], crypto.createHash('md5').update(Buffer.from(options.body)).digest('hex').toUpperCase())
    assert.ok(Buffer.from(options.headers['X-Medusa'], 'base64').length > 250)
    if (parsed.hostname === 'mssdk.zijieapi.com') {
      exchanges++
      assert.equal(parsed.pathname, '/sdi/get_token')
      return reply(responsePacket('synthetic-session-token', exchanges % 2 === 1 ? 202 : 200))
    }
    plays++
    if (expire) { expire = false; return reply(Buffer.alloc(0)) }
    assert.equal(options.headers['Content-Encoding'], 'gzip')
    const payload = JSON.parse(zlib.gunzipSync(Buffer.from(options.body)))
    const video = payload.mixed_video_id_map['1004'][0]
    assert.ok(videos.includes(video))
    return reply({ code: 0, data: { [video]: { video_model: '{"video_list":{}}' } } })
  }
  await Promise.all(videos.map(video => multi.fetchMultiVideoModel(video)))
  assert.deepEqual({ registrations, exchanges, plays }, { registrations: 1, exchanges: 2, plays: 2 })
  expire = true
  await multi.fetchMultiVideoModel(videos[0])
  assert.deepEqual({ registrations, exchanges, plays }, { registrations: 2, exchanges: 4, plays: 4 })
})

test('live production path returns usable native stream metadata for two episodes', { skip: process.env.HG_LIVE_TEST !== '1' }, async () => {
  /** Send the production request without printing any device identifiers or media URLs. */
  transport = (url, options) => new Promise((resolve, reject) => {
    const req = https.request(url, { method: options.method, headers: options.headers, timeout: 15000 }, res => {
      const chunks = []
      res.on('data', chunk => chunks.push(chunk))
      res.on('end', () => {
        let bytes = Buffer.concat(chunks)
        if (res.headers['content-encoding'] === 'gzip') bytes = zlib.gunzipSync(bytes)
        const response = reply(bytes)
        response.ok = res.statusCode === 200
        response.status = res.statusCode
        resolve(response)
      })
      res.on('error', reject)
    })
    req.on('error', reject)
    req.on('timeout', () => req.destroy(new Error('timeout')))
    req.end(typeof options.body === 'string' ? options.body : Buffer.from(options.body))
  })
  const { fetchEncryptedStreams } = require(path.join(build, 'appApi.js'))
  for (const video of ['7704521280636079128', '7710060550142561305']) {
    const streams = await fetchEncryptedStreams(video)
    assert.ok(streams.length > 0)
    assert.ok(streams[0].width > 0 && streams[0].height > 0)
    assert.ok(streams[0].url.startsWith('https://') || streams[0].url.startsWith('http://'))
    assert.ok(streams[0].contentKey.length > 0)
    console.log(JSON.stringify({ live: true, streams: streams.length, width: streams[0].width, height: streams[0].height }))
  }
})
