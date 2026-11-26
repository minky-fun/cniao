// SPDX-License-Identifier: GPL-3.0-only
// SDI wire adaptation informed by jackotom/hongguo-drama; see licenses/session-NOTICE.txt.
import { Script } from 'scripting';
import { Buffer } from 'node:buffer';
import { createHash, createCipheriv, createDecipheriv, randomBytes } from 'node:crypto';
import { deflateSync, inflateSync } from 'node:zlib';
import { sm3 } from './sm3';
import { f13Digest } from './f13vm';
import { join, imageAndSymbols, transform, diffuse, little, helios, signGorgon, SIGN_KEY, MAGIC } from './medusaV5';
type Field = [
    number,
    number | bigint | string | Uint8Array | Buffer
];
/** Encode the protocol's already wire-encoded numeric fields and explicit byte fields. */
export function proto(fields: Field[]): Buffer {
    const bytes: number[] = [];
    /** Append an unsigned integer without losing 64-bit identity precision. */
    const varint = (input: bigint) => { let n = BigInt.asUintN(64, input); do {
        const b = Number(n & 127n);
        n >>= 7n;
        bytes.push(b | (n ? 128 : 0));
    } while (n); };
    for (const [field, value] of fields) {
        const numeric = typeof value === 'number' || typeof value === 'bigint';
        varint(BigInt(field * 8 + (numeric ? 0 : 2)));
        if (numeric)
            varint(BigInt(value));
        else {
            const data = Buffer.from(value);
            varint(BigInt(data.length));
            for (const byte of data)
                bytes.push(byte);
        }
    }
    return Buffer.from(bytes);
}
/** Read the bounded integer and byte fields returned by the SDK service. */
export function fields(data: Buffer): Map<number, number | Buffer> {
    if (data.length > 131072)
        throw Error('SDI 响应过大');
    let at = 0;
    /** Decode one bounded unsigned wire integer. */
    const integer = () => { let n = 0n; for (let i = 0; i < 10; i++) {
        if (at >= data.length)
            throw Error('truncated protobuf');
        const b = data[at++];
        n |= BigInt(b & 127) << BigInt(i * 7);
        if (b < 128)
            return Number(n);
    } throw Error('invalid varint'); };
    const result = new Map<number, number | Buffer>();
    while (at < data.length) {
        const tag = integer(), kind = tag & 7;
        if (kind === 0)
            result.set(tag >>> 3, integer());
        else if (kind === 2) {
            const len = integer();
            if (len > data.length - at)
                throw Error('invalid length');
            result.set(tag >>> 3, data.subarray(at, at += len));
        }
        else
            throw Error('unsupported wire kind');
    }
    return result;
}
/** Apply the SDI nonce-dependent XTEA CBC transform. */
function xtea(data: Buffer, key: Buffer, nonce: Buffer, decrypt = false): Buffer {
    const result = Buffer.alloc(data.length), keys = [0, 4, 8, 12].map(at => key.readUInt32BE(at));
    const cycles = 32 + 8 * (nonce.readUInt32LE(0) % 5);
    let previous = join([nonce, little(0x20200427)]);
    for (let at = 0; at < data.length; at += 8) {
        const block = Buffer.from(data.subarray(at, at + 8));
        if (!decrypt)
            for (let i = 0; i < 8; i++)
                block[i] ^= previous[i];
        const words = [block.readUInt32BE(0), block.readUInt32BE(4)];
        for (let i = 0; i < cycles * 2; i++) {
            const step = decrypt ? cycles * 2 - 1 - i : i, target = step & 1;
            const sum = Math.imul(Math.floor((step + 1) / 2), 0x9e3779b9) >>> 0, other = words[1 - target];
            const mix = ((((other << 4) ^ (other >>> 5)) + other) >>> 0) ^ ((sum + keys[(sum >>> (11 * target)) & 3]) >>> 0);
            words[target] = (words[target] + (decrypt ? -mix : mix)) >>> 0;
        }
        const encrypted = Buffer.alloc(8);
        new DataView(encrypted.buffer, encrypted.byteOffset, encrypted.byteLength).setUint32(0, words[0]);
        new DataView(encrypted.buffer, encrypted.byteOffset, encrypted.byteLength).setUint32(4, words[1]);
        for (let i = 0; i < 8; i++)
            result[at + i] = encrypted[i] ^ (decrypt ? previous[i] : 0);
        previous = decrypt ? data.subarray(at, at + 8) : encrypted;
    }
    return result;
}
/** Frame, compress and encrypt one SDI exchange request. */
export function exchangeBody(payload: Buffer, stamp: number, common: Buffer): Buffer {
    const { image } = imageAndSymbols(), source = Buffer.from(image);
    const inner = join([source.subarray(0x66690, 0x66698), Buffer.from(source.subarray(0x9d08c, 0x9d094)).map((b, i) => b ^ source[0x9d118 + i])]);
    // Native zlib requires Buffer; the local declarations differ from its Uint8Array base type.
    const compressed = deflateSync(payload as unknown as Uint8Array);
    compressed[1] = 1;
    const container = join([little(payload.length), compressed]), extra = (8 - container.length % 8) % 8;
    const position = 1 + ((extra + 3) % 4), frame = Buffer.alloc(container.length + 8 + extra);
    frame[0] = (randomBytes(1)[0] & 248) | extra;
    frame.set(container, position);
    let crc = 0;
    for (const b of container) {
        crc ^= b << 8;
        for (let i = 0; i < 8; i++)
            crc = ((crc << 1) ^ (crc & 32768 ? 0x1021 : 0)) & 65535;
    }
    new DataView(frame.buffer, frame.byteOffset, frame.byteLength).setUint16(position >= 3 ? 1 : position + container.length, crc);
    const nonce = randomBytes(4), encrypted = xtea(frame, inner, nonce);
    const cipher = createCipheriv('aes-128-cbc', Uint8Array.from(common.subarray(0, 16)), Uint8Array.from(common.subarray(16)));
    const wrapped = join([Buffer.from([encrypted[0] ^ 3]), encrypted, nonce]);
    return proto([[1, 0x20200422 * 2], [2, 2], [3, 2], [4, join([cipher.update(Uint8Array.from(wrapped)), cipher.final()])], [5, stamp * 2]]);
}
/** Validate and decrypt one SDI response without retaining its token on disk. */
export function exchangeResult(packet: Buffer, common: Buffer): {
    token: string;
    status: number;
} {
    const outer = fields(packet);
    if (outer.get(1) !== 0x20120312 * 2 || outer.get(2) !== 2 || !Buffer.isBuffer(outer.get(6)))
        throw Error('invalid SDI response');
    const cipher = createDecipheriv('aes-128-cbc', Uint8Array.from(common.subarray(0, 16)), Uint8Array.from(common.subarray(16)));
    const wrapped = join([cipher.update(Uint8Array.from(outer.get(6) as Buffer)), cipher.final()]);
    if ((wrapped[0] ^ wrapped[1]) !== 3)
        throw Error('invalid SDI frame');
    const source = Buffer.from(imageAndSymbols().image);
    const inner = join([source.subarray(0x66690, 0x66698), Buffer.from(source.subarray(0x9d08c, 0x9d094)).map((b, i) => b ^ source[0x9d118 + i])]);
    const frame = xtea(wrapped.subarray(1, -4), inner, wrapped.subarray(-4), true);
    const extra = frame[0] & 7, length = frame.length - 8 - extra, position = 1 + ((extra + 3) % 4);
    const container = frame.subarray(position, position + length);
    if (container.length < 4 || container.readUInt32LE(0) > 65536)
        throw Error('SDI 响应长度无效');
    const plain = inflateSync(container.subarray(4) as unknown as Uint8Array);
    if (plain.length !== container.readUInt32LE(0))
        throw Error('invalid SDI size');
    const values = fields(plain), raw = values.get(2) as number, status = (raw >>> 1) ^ -(raw & 1), token = values.get(1);
    if (![200, 202].includes(status) || !Buffer.isBuffer(token) || !token.length || token.length > 256 || !/^[\x21-\x7e]+$/.test(token.toString('utf8')))
        throw Error('invalid SDI session');
    return { token: token.toString('utf8'), status };
}
/** Serialize the Android device fields required by SDI using explicit unavailable sentinels. */
export function devicePayload(p: Record<string, string>, token: string): Buffer {
    const strings = [1, 19, 20, 23, 28, 31, 32, 38, 39, 50, 53, 93, 94, 95, 96, 109, 110, 111, 115, 135, 2000, 2001];
    const numbers = [13, 29, 30, 36, 37, 41, 42, 43, 49, 51, 52, 56, 57, 58, 59, 60, 61, 62, 63, 64, 66, 67, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 97, 98, 99, 100, 101, 102, 103, 104, 105, 106, 113, 114, 116, 117, 118];
    const marker = Buffer.from(imageAndSymbols().image.subarray(0x66c44, 0x66c4c)).toString();
    const values = new Map<number, Field[1]>(strings.map(i => [i, marker]));
    for (const i of numbers)
        values.set(i, 1999997);
    for (const [i, key] of [[2, 'device_brand'], [3, 'device_type'], [6, 'os_version'], [7, 'resolution'], [9, 'rom_version']] as const)
        values.set(i, p[key] || marker);
    values.set(5, 'Android');
    values.set(12, 'Asia/Shanghai,8');
    values.set(8, Number(p.dpi) * 2);
    values.set(48, Number(p.os_api) * 2);
    const root: Field[] = [[1, proto([...values].sort((a, b) => a[0] - b[0]))], [3, 'android'], [4, 'v04.10.03-ml-android'], [5, 0x040a0300 * 2], [6, p.aid], [7, p.version_name], [8, p.device_id], [11, 1999997], [16, 1999997], [17, marker]];
    if (token)
        root.splice(1, 0, [2, token]);
    return proto(root);
}
/** Bind the existing Android proof schema to this registered device. */
function deviceProof(p: Record<string, string>): Buffer {
    const data: Field[] = [[1, 2], [2, 4], [3, p.aid], [4, p.device_id], [5, p.cdid], [6, '!noperm!'], [7, 1777775], [8, 1777775], [9, 6], [10, 1777775], [11, '!notset!'], [12, 'Asia/Shanghai,8'], [13, 'zh_CN'], [14, 8], [22, p.os_version], [23, 82], [24, 72], [25, 3456776033270], [26, 3456776033270], [27, 3456776033270], [28, 3456776033274], [29, 1], [38, 62]];
    for (const [i, key] of [[30, 'device_type'], [31, 'device_brand'], [32, 'device_type'], [33, 'device_type'], [34, 'device_brand'], [35, 'device_brand'], [36, 'device_brand']] as const)
        data.push([i, p[key]]);
    const floats = [255.24993896484375, 35.58599090576172, 3.467449188232422, 3.467449188232422, 255.1754913330078, 42.17544174194336];
    // Fixed-width fields are inserted in their protocol order.
    const first = proto(data.filter(([i]) => i < 16)), last = proto(data.filter(([i]) => i > 21));
    const chunks = floats.map((value, i) => { const b = Buffer.alloc(6); b[0] = ((16 + i) * 8 + 5) & 127 | 128; b[1] = 1; b.writeFloatLE(value, 2); return b; });
    return join([first, ...chunks, last]);
}
/** Sign the transmitted bytes with the ready token and a request-specific Medusa envelope. */
export function signSession(p: Record<string, string>, query: string, body: Buffer, stamp: number, token: string, bootstrap: boolean): Record<string, string> | null {
    const sec = Math.floor(stamp / 1000), hash = sm3(Buffer.from(query)), { image, symbols } = imageAndSymbols();
    const proof = f13Digest(image, symbols, hash, createHash('md5').update(Uint8Array.from(body)).digest(), sec);
    if (!proof)
        return null;
    const prefix = Buffer.alloc(8);
    prefix.writeUInt32LE(bootstrap ? 2 : 0x0504, 0);
    const env = proto([[1, 2], [6, 'v04.10.03.04-bugfix'], [7, 2], [8, p.channel], [12, deviceProof(p)], [14, p.version_name], [15, 4228], [19, stamp * 2]]);
    const nonce = randomBytes(12), keyNonce = nonce.readUInt32LE(4);
    const message = proto([[1, MAGIC], [2, 10], [3, nonce.readUInt32LE(0) * 2], [4, '8662'], [5, p.device_id], [6, '646637794'], [7, p.version_name], [8, 'v04.10.03-ml-android'], [9, 0x040a0300 * 2], [10, prefix], [12, sec * 2], [13, proof], [14, hash.subarray(0, 6)], [15, proto([[1, 2], [2, 1388734], [3, 1388734], [5, 1388734]])], [16, token], [17, sec * 2], [20, 'none'], [21, 738], [23, env], [24, JSON.stringify({ cmr: 16777216, cmr2: 16777216, vpn: 0, kd: 0, dyn: '', do: 0, tk: !!token })]]);
    const key = sm3(join([SIGN_KEY, little(keyNonce), SIGN_KEY]));
    const mixed = join([prefix, diffuse(message, key)]).reverse();
    const byte = (keyNonce >>> 16) & 255, seed = little(~(((byte << 11) | (keyNonce >>> 24)) ^ (byte >>> 5) ^ byte));
    for (let i = 0; i < mixed.length; i++)
        mixed[i] ^= seed[(~i) & 3];
    const flags = 0x18000001 | ((hash[0] & 63) << 14) | ((proof[0] & 63) << 8);
    const raw = join([Buffer.from([0xca]), little(nonce.readUInt32LE(8)), little(flags), mixed, Buffer.from([keyNonce >>> 16, keyNonce >>> 24])]);
    const header = join([little(5), MAGIC]);
    for (let at = 0; at < header.length; at += 4)
        header.writeUInt32LE((header.readUInt32LE(at) ^ sec) >>> 0, at);
    const medusa = join([header, Buffer.from([keyNonce & 255, (keyNonce >>> 8) & 255, 0, 1]), transform(raw, sec)]).toString('base64');
    const gorgon = Buffer.from(signGorgon(query, body, sec, [prefix[0], prefix[1]]), 'hex');
    return { 'X-Khronos': String(sec), 'X-Argus': little(sec).toString('base64'), 'X-Ladon': Buffer.alloc(4).toString('base64'), 'X-Helios': helios(sec), 'X-Gorgon': gorgon.toString('hex'), 'X-Medusa': medusa, 'X-SS-STUB': createHash('md5').update(Uint8Array.from(body)).digest('hex').toUpperCase() };
}
/** Decode the bundled immutable Android SDK configuration, never a user credential. */
export function sdkExchangeKey(): Buffer {
    const encoded = Buffer.from(FileManager.readAsBytesSync(`${Script.directory}/assets/sdk-app-config.encoded`));
    if (createHash('sha256').update(Uint8Array.from(encoded)).digest('hex') !== '584a01183f1e6783326bff49d4f1319f33fcce678afb93ca0dc8b60a56b65855')
        throw Error('SDK 配置校验失败');
    const raw = Buffer.from(encoded.toString(), 'base64'), nonce = raw.subarray(0, 4);
    const wrapping = createHash('md5').update(Uint8Array.from(join([Buffer.from('8662'), nonce, Buffer.from('8662')]))).digest();
    const aes = createDecipheriv('aes-128-ecb', Uint8Array.from(wrapping), new Uint8Array(0));
    const plain = join([aes.update(Uint8Array.from(raw.subarray(4))), aes.final()]);
    const head = plain.subarray(0, 4), tail = plain.subarray(-4);
    const key = createHash('sha1').update(Uint8Array.from(join([head, Buffer.from('8662'), nonce]))).digest();
    let mask = 0;
    for (const b of join([nonce, head, tail]))
        mask ^= b;
    const state = Uint8Array.from({ length: 256 }, (_, i) => i);
    let j = 0;
    for (let i = 0; i < 256; i++) {
        j = (j + state[i] + key[i % key.length]) & 255;
        const v = state[i];
        state[i] = state[j];
        state[j] = v;
    }
    const payload = Buffer.from(plain.subarray(4, -4));
    j = 0;
    for (let at = 0; at < payload.length; at++) {
        const i = (at + 1) & 255;
        j = (j + state[i]) & 255;
        const v = state[i];
        state[i] = state[j];
        state[j] = v;
        payload[at] ^= state[(state[i] + state[j]) & 255];
    }
    payload.reverse();
    for (let at = 0; at < payload.length; at++)
        payload[at] ^= mask;
    // Entries repeat field 8, so iterate each encoded entry without collapsing it into a Map.
    let at = 0;
    /** Read a bounded metadata varint. */
    const number = () => { let value = 0, shift = 0; do {
        if (at >= payload.length || shift > 28)
            throw Error('SDK 配置格式无效');
        const b = payload[at++];
        value |= (b & 127) << shift;
        if (b < 128)
            return value >>> 0;
        shift += 7;
    } while (true); };
    while (at < payload.length) {
        const tag = number();
        if ((tag & 7) === 0) {
            number();
            continue;
        }
        if ((tag & 7) !== 2)
            throw Error('SDK 配置字段无效');
        const n = number();
        if (n > payload.length - at)
            throw Error('SDK 配置长度无效');
        const item = payload.subarray(at, at += n);
        if ((tag >>> 3) === 8) {
            const entry = fields(item);
            const name = entry.get(1), value = entry.get(2);
            if (Buffer.isBuffer(name) && name.toString() === 'common_key' && Buffer.isBuffer(value)) {
                const decoded = Buffer.from(value.toString(), 'base64');
                if (decoded.length !== 32)
                    throw Error('SDK 密钥长度无效');
                return decoded;
            }
        }
    }
    throw Error('SDK 配置缺少交换参数');
}
