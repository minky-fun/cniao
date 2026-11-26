import { fetch } from 'scripting';
import { Buffer } from 'node:buffer';
import { createHash, randomBytes } from 'node:crypto';
import { gzipSync } from 'node:zlib';
import { HttpError } from './http';
import { sm3 } from './sm3';
import { signatureBranch } from './medusaV5';
import { devicePayload, exchangeBody, exchangeResult, sdkExchangeKey, signSession } from './sessionCodec';
const PROFILE: Record<string, string> = {
    aid: '8662', app_name: 'novelread', version_code: '74332', version_name: '7.4.3.32',
    manifest_version_code: '74332', update_version_code: '74332', channel: 'update_64',
    device_platform: 'android', os: 'android', ssmix: 'a', device_type: '25053RT47C', device_brand: 'Redmi',
    language: 'zh', os_api: '36', os_version: '16', resolution: '1280*2772', dpi: '520', ac: 'wifi',
    rom_version: 'BP2A.250605.031.A3',
};
const AGENT = 'com.phoenix.read/74332 (Linux; U; Android 16; zh_CN; 25053RT47C; Cronet/TTNetVersion:8d40f833_2026-03-03)';
interface Session {
    params: Record<string, string>;
    token: string;
}
let session: Session | undefined;
let pendingSession: Promise<Session> | undefined;
let commonKey: Buffer | undefined;
/** Encode exactly the fields included in a signed request, preserving insertion order. */
function queryString(values: [
    string,
    string
][]): string {
    return values.map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(value)}`).join('&');
}
/** Generate one random UUID without reading an account or host device identifier. */
function uuid(): string {
    const bytes = randomBytes(16);
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const text = bytes.toString('hex');
    return `${text.slice(0, 8)}-${text.slice(8, 12)}-${text.slice(12, 16)}-${text.slice(16, 20)}-${text.slice(20)}`;
}
/** Register the profile used by this isolated playback session, retaining its original cdid. */
async function registerDevice(): Promise<Record<string, string>> {
    const params: Record<string, string> = { ...PROFILE, cdid: uuid() }, stamp = Date.now();
    const header = { display_name: '红果免费短剧', aid: 8662, app_version: '7.4.3.32', version_code: 74332,
        manifest_version_code: 74332, update_version_code: 74332, channel: params.channel, package: 'com.phoenix.read',
        app_language: 'zh', os: 'Android', os_version: params.os_version, os_api: 36, device_model: params.device_type,
        device_brand: params.device_brand, device_manufacturer: 'Xiaomi', cpu_abi: 'arm64-v8a', density_dpi: 520,
        resolution: '2772x1280', language: 'zh', timezone: 8, access: 'wifi', openudid: randomBytes(8).toString('hex'),
        clientudid: uuid(), cdid: params.cdid, region: 'CN', tz_name: 'Asia/Shanghai', tz_offset: 28800, sim_region: 'cn',
        device_platform: 'android', not_request_sender: 0, is_system_app: 0, sdk_flavor: 'china', rom: 'OS2.0', rom_version: params.rom_version };
    const response = await fetch('https://log.snssdk.com/service/2/device_register/?' + queryString(Object.entries(params)), {
        method: 'POST', body: JSON.stringify({ magic_tag: 'ss_app_log', header, _gen_time: stamp }), timeout: 12,
        headers: { 'User-Agent': AGENT, 'Content-Type': 'application/json; charset=utf-8', Accept: 'application/json' },
    });
    if (!response.ok)
        throw new HttpError(`播放设备注册失败（HTTP ${response.status}）`, response.status);
    // Quote numeric identities before JSON parsing so 64-bit identifiers retain all digits.
    const text = (await response.text()).replace(/"(device_id|install_id)"\s*:\s*(\d+)/g, '"$1":"$2"');
    const data = JSON.parse(text) as {
        device_id_str?: string;
        device_id?: string;
        install_id_str?: string;
        install_id?: string;
    };
    const did = data.device_id_str ?? data.device_id, iid = data.install_id_str ?? data.install_id;
    if (typeof did !== 'string' || !/^\d{5,30}$/.test(did) || typeof iid !== 'string' || !/^\d{5,30}$/.test(iid))
        throw new HttpError('播放设备注册未返回完整身份', 0);
    return { ...params, device_id: did, iid };
}
/** Send the exact signed binary body and reject transport failures before decoding. */
async function send(params: Record<string, string>, token: string, bootstrap: boolean, videoId?: string): Promise<Buffer> {
    commonKey ??= sdkExchangeKey();
    const stamp = Date.now();
    for (let attempt = 0; attempt < 256; attempt++) {
        const ticket = stamp + attempt, sec = Math.floor(ticket / 1000);
        let query: string, body: Buffer;
        if (bootstrap) {
            const fields: [
                string,
                string
            ][] = [['lc_id', '646637794'], ['platform', 'android'], ['device_platform', 'android'],
                ['sdk_ver', 'v04.10.03-ml-android'], ['sdk_ver_code', String(0x040a0300)], ['app_ver', params.version_name],
                ['version_code', params.version_code], ['aid', '8662'], ['sdkid', ''], ['subaid', ''], ['iid', params.iid],
                ['did', params.device_id], ['bd_did', ''], ['client_type', 'inhouse'], ['region_type', 'ml'], ['mode', '2'],
                ['full_update_version_code', params.update_version_code]];
            for (const name of 'os ssmix _rticket cdid channel app_name version_name manifest_version_code update_version_code resolution dpi device_type device_brand language os_api os_version ac host_abi dragon_device_type pv_player compliance_status need_personal_recommend player_so_load is_android_pad_screen rom_version device_id klink_egdi'.split(' ')) {
                // Empty SDK fields are explicit protocol fields; they do not borrow another device's values.
                fields.push([name, name === '_rticket' ? String(ticket) : name === 'need_personal_recommend' ? '1' : params[name] ?? '']);
            }
            query = queryString(fields);
            body = exchangeBody(devicePayload(params, token), ticket, commonKey);
        }
        else {
            if (!videoId)
                throw new HttpError('缺少视频 ID', 0);
            query = queryString(Object.entries({ ...params, _rticket: String(ticket) }));
            body = gzipSync(Buffer.from(JSON.stringify({ dr_scene: 'player', mixed_video_id_map: { '1004': [videoId] },
                biz_param: { detail_page_version: 0, device_level: 4, disable_digg_stat: false, need_all_video_definition: true,
                    need_mp4_align: false, use_os_player: false, use_server_dns: false, video_platform: 1024 } })) as unknown as Uint8Array);
        }
        const branch = signatureBranch(sm3(Buffer.from(query)), createHash('md5').update(Uint8Array.from(body)).digest(), sec);
        // The bundled VM has verified support for these branches; no network call is made while selecting one.
        if (branch < 2 || branch > 14 || branch % 3 !== 2)
            continue;
        const signed = signSession(params, query, body, ticket, token, bootstrap);
        if (!signed)
            continue;
        const endpoint = bootstrap ? 'https://mssdk.zijieapi.com/sdi/get_token' : 'https://api5-normal-sinfonlineb.fqnovel.com/novel/player/multi_video_model/player/v1';
        let response: Awaited<ReturnType<typeof fetch>>;
        try {
            response = await fetch(endpoint + '?' + query, { method: 'POST', body: Uint8Array.from(body).buffer, timeout: 15,
                headers: { ...signed, 'User-Agent': AGENT, Accept: bootstrap ? '*/*' : 'application/json',
                    'Content-Type': bootstrap ? 'application/octet-stream' : 'application/json; charset=utf-8',
                    'X-SS-DP': '8662', Cookie: `install_id=${params.iid}; store-region-src=did`,
                    ...(!bootstrap ? { 'Content-Encoding': 'gzip', 'X-Reading-Request': `${ticket}-${100000000 + randomBytes(4).readUInt32LE(0) % 900000000}` } : {}),
                } });
        }
        catch {
            throw new HttpError(bootstrap ? '播放验证连接失败，请检查 mssdk.zijieapi.com 是否被代理或去广告规则拦截' : '视频接口连接失败，请检查网络后重试', 0);
        }
        if (!response.ok)
            throw new HttpError(`播放${bootstrap ? '验证' : '接口'}失败（HTTP ${response.status}）`, response.status);
        const result = Buffer.from(await response.arrayBuffer());
        if (!result.length && bootstrap)
            throw new HttpError('播放验证返回空响应', 0);
        if (result.length > (bootstrap ? 131072 : 2097152))
            throw new HttpError('播放接口响应过大', 0);
        return result;
    }
    throw new HttpError('播放签名生成失败', 0);
}
/** Obtain a ready token with at most two SDI requests; tokens remain in runtime memory only. */
async function createSession(): Promise<Session> {
    const params = await registerDevice();
    let token = '';
    for (let attempt = 0; attempt < 2; attempt++) {
        const response = await send(params, token, true);
        const result = exchangeResult(response, commonKey!);
        token = result.token;
        if (result.status === 200)
            return { params, token };
    }
    throw new HttpError('播放设备验证未完成，请稍后重试', 0);
}
/** Share the same initialization across concurrent episode and cache requests. */
async function getSession(): Promise<Session> {
    if (session)
        return session;
    if (!pendingSession)
        pendingSession = createSession();
    try {
        session = await pendingSession;
        return session;
    }
    finally {
        pendingSession = undefined;
    }
}
/** Fetch an episode model using the verified anonymous SDI session and exact transmitted gzip bytes. */
export async function fetchSessionVideoModel(videoId: string): Promise<string> {
    if (!/^[1-9]\d{7,23}$/.test(videoId))
        throw new HttpError('视频 ID 不合法', 0);
    let current = await getSession();
    let response = await send(current.params, current.token, false, videoId);
    if (!response.length) {
        // Renew once only after an empty playback response; parallel callers share the new initialization.
        if (session === current) session = undefined;
        current = await getSession();
        response = await send(current.params, current.token, false, videoId);
        if (!response.length) throw new HttpError('视频接口返回空响应', 0);
    }
    let value: {
        code?: number;
        data?: Record<string, {
            video_model?: string;
        }>;
    };
    try {
        value = JSON.parse(response.toString('utf8'));
    }
    catch {
        throw new HttpError('视频接口返回非 JSON 内容', 0);
    }
    if (value?.code !== 0)
        throw new HttpError(`视频接口错误（code ${value?.code}）`, 0);
    const model = value.data?.[videoId]?.video_model;
    if (typeof model !== 'string' || !model.trim())
        throw new HttpError('该集未返回有效的视频模型', 0);
    return model;
}
