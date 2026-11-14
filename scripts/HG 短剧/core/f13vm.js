"use strict";
// F13 VM port from desktop 1.2.27 (hg-go/pkg/crypto f13vm/f13mem).
// Transcribed from arm64 disassembly; see reverse-engineering/hongguo-v5-1.2.27.md.
Object.defineProperty(exports, "__esModule", { value: true });
exports.f13Digest = f13Digest;
exports.parseSymbolTable = parseSymbolTable;
const REGION_A_BASE = 0x3ec9f0;
const REGION_A_LEN = 0x7ab70;
const REGION_B_BASE = 0x700000;
const REGION_B_LEN = 0x200000;
const MAIN_SHIFT = 0x4000;
const CODE_BASE = 0xa6d20n;
const STACK_TOP = 0x870000;
const HEAP_START = 0x750000;
/** Limit a BigInt to an unsigned 64-bit word. */
const u64 = (n) => n & 0xffffffffffffffffn;
/** Convert a BigInt to an unsigned 32-bit number. */
const u32 = (n) => Number(n & 0xffffffffn) >>> 0;
/** Interpret a BigInt as a signed 32-bit number. */
const s32 = (n) => Number(BigInt.asIntN(32, n)) | 0;
/** Sign-extend an eight-bit value. */
const sx8 = (n) => BigInt.asIntN(8, n);
/** Sign-extend a 16-bit value. */
const sx16 = (n) => BigInt.asIntN(16, n);
/** Sign-extend a 32-bit value. */
const sx32 = (n) => BigInt.asIntN(32, n);
/** Rotate an unsigned 64-bit word right. */
const ror64 = (x, n) => {
    const s = u64(n) & 63n;
    return s === 0n ? u64(x) : u64((x >> s) | (x << (64n - s)));
};
/** Rotate an unsigned 32-bit word right. */
const ror32 = (x, n) => {
    n &= 31;
    return n === 0 ? x >>> 0 : ((x >>> n) | (x << (32 - n))) >>> 0;
};
/** Reverse the bytes of a 32-bit word. */
const bswap32 = (x) => (((x >>> 24) & 0xff) | ((x >>> 8) & 0xff00) | ((x << 8) & 0xff0000) | ((x << 24) & 0xff000000)) >>> 0;
/** Reverse two 16-bit halves in a 32-bit word. */
const rev16 = (x) => ror32(bswap32(x), 16);
/** Extract a bit range from a virtual instruction. */
const bx = (op, lo, n) => Number((op >> BigInt(lo)) & ((1n << BigInt(n)) - 1n));
class Mem {
    main;
    sym;
    regionA;
    regionB;
    heapTop = HEAP_START;
    /** Initialize the memory or virtual machine state. */
    constructor(image, sym) {
        this.main = image;
        this.sym = sym;
        this.regionA = new Uint8Array(REGION_A_LEN);
        this.regionA.set(image.subarray(0x3e49f0, 0x3e49f0 + REGION_A_LEN));
        this.regionB = new Uint8Array(REGION_B_LEN);
    }
    /** Read a little-endian value from the mapped F13 memory. */
    read(addr, count) {
        const a = u64(addr);
        const c = Number(count);
        if (c === 8 && this.sym.has(Number(a)))
            return this.sym.get(Number(a));
        const off = this.offset(a, c);
        if (off === null)
            return 0n;
        let value = 0n;
        for (let i = 0; i < c; i++)
            value |= BigInt(off.bytes[i]) << BigInt(i * 8);
        return value;
    }
    /** Read a byte range from mapped F13 memory. */
    readBytes(addr, count) {
        const off = this.offset(u64(addr), count);
        if (off === null)
            return new Uint8Array(count);
        return off.bytes;
    }
    /** Locate a byte range in the VM memory regions. */
    offset(addr, count) {
        const a = Number(addr);
        if (a >= REGION_A_BASE && a < REGION_A_BASE + REGION_A_LEN) {
            const off = a - REGION_A_BASE;
            if (off + count > REGION_A_LEN)
                return null;
            return { bytes: this.regionA.subarray(off, off + count) };
        }
        if (a >= REGION_B_BASE && a < REGION_B_BASE + REGION_B_LEN) {
            const off = a - REGION_B_BASE;
            if (off + count > REGION_B_LEN)
                return null;
            return { bytes: this.regionB.subarray(off, off + count) };
        }
        const mainOff = a < 0x3c4ef0 ? a : a - MAIN_SHIFT;
        if (mainOff >= 0 && mainOff + count <= this.main.length) {
            return { bytes: this.main.subarray(mainOff, mainOff + count) };
        }
        return null;
    }
    /** Write a little-endian value to mapped F13 memory. */
    write(addr, value, len) {
        const a = Number(u64(addr));
        if (a >= REGION_A_BASE && a < REGION_A_BASE + REGION_A_LEN) {
            const off = a - REGION_A_BASE;
            if (off + len > REGION_A_LEN)
                return false;
            for (let i = 0; i < len; i++)
                this.regionA[off + i] = Number((value >> BigInt(i * 8)) & 0xffn);
            return true;
        }
        if (a >= REGION_B_BASE && a < REGION_B_BASE + REGION_B_LEN) {
            const off = a - REGION_B_BASE;
            if (off + len > REGION_B_LEN)
                return false;
            for (let i = 0; i < len; i++)
                this.regionB[off + i] = Number((value >> BigInt(i * 8)) & 0xffn);
            return true;
        }
        return false;
    }
    /** Fill a mapped F13 byte range. */
    fill(addr, byte, count) {
        const off = this.offset(u64(addr), count);
        if (off === null)
            return false;
        off.bytes.fill(byte & 0xff);
        return true;
    }
    /** Copy bytes between mapped F13 memory regions. */
    copyMem(dst, src, count) {
        const buf = this.readBytes(src, count);
        const off = this.offset(u64(dst), count);
        if (off === null)
            return false;
        off.bytes.set(buf);
        return true;
    }
    /** Store a byte string in the VM heap. */
    str(addr, data, len, _cap) {
        const top = this.heapTop;
        const next = top + ((len + 64) & ~63);
        if (next >= STACK_TOP || next < top)
            return false;
        this.heapTop = next;
        if (!this.write(addr, 0x3c8288n, 8))
            return false;
        if (!this.write(addr + 8n, BigInt(len + 1), 4))
            return false;
        if (!this.write(addr + 12n, BigInt(len), 4))
            return false;
        if (!this.write(addr + 16n, BigInt(top), 8))
            return false;
        const off = this.offset(BigInt(top), len);
        if (off === null)
            return false;
        off.bytes.set(data.subarray(0, len));
        return true;
    }
    /** Decode a literal address used by the F13 program. */
    decodeLiteral(a, b, c) {
        for (let i = 0; i < 300; i++) {
            const x = Number(this.read(c + BigInt(i), 1n) & 0xffn);
            if (x === 0)
                break;
            const y = Number(this.read(a + BigInt(i), 1n) & 0xffn);
            if (!this.write(b + BigInt(i), BigInt(x ^ y), 1))
                return false;
        }
        return true;
    }
}
class VM {
    mem;
    regs = new Array(32).fill(0n);
    pc = 0n;
    hi = 0n;
    flag = 0;
    /** Initialize the memory or virtual machine state. */
    constructor(mem) {
        this.mem = mem;
        // newF13Vm initializes these registers via vm struct fields
        this.regs[4] = 0x710000n;
        this.regs[5] = 0x3d6830n;
        this.regs[6] = 0x3d6ac0n;
        this.regs[7] = 0x2abe04n;
        this.regs[29] = 0x720000n;
        this.regs[31] = 0x900000n;
    }
    /** Execute one F13 virtual machine instruction. */
    step() {
        const op = this.mem.read(this.pc, 4n);
        const cls = Number(op & 63n);
        switch (cls) {
            case 1:
            case 16:
            case 19:
            case 22:
            case 24:
            case 26:
            case 28:
            case 31:
            case 40:
            case 47:
            case 49:
            case 61:
            case 62:
            case 63:
                return this.transfer(op, cls);
            case 4:
                return this.opBits(op);
            case 6:
            case 15:
            case 33:
            case 48:
            case 52:
            case 53:
            case 55:
            case 59:
                return this.immediate(op, cls);
            case 13:
            case 20:
            case 29:
            case 43:
            case 45:
                return this.branch(op, cls);
            case 17:
                return this.alu(op);
            default:
                return { error: `class ${cls}` };
        }
    }
    /** Execute a bit operation instruction. */
    opBits(op) {
        const sub = bx(op, 6, 6);
        const a = bx(op, 12, 5), b = bx(op, 17, 5), c = bx(op, 22, 5), d = bx(op, 27, 5);
        const r = this.regs;
        switch (sub) {
            case 11:
                r[d] = u64((r[c] >> BigInt(a)) & ((1n << BigInt(b + 1)) - 1n));
                break;
            case 22:
                if (c === 31)
                    r[d] = u64(sx32(r[a]));
                else {
                    const mask = (1n << BigInt(c + 1)) - 1n;
                    r[d] = u64(sx32((u64(r[a]) >> BigInt(b)) & mask));
                }
                break;
            case 34:
                if (a === 2)
                    r[d] = u64(sx32(BigInt(rev16(u32(r[b])))));
                else if (a === 16)
                    r[d] = u64(sx8(r[c]));
                else if (a === 24)
                    r[d] = u64(BigInt.asIntN(16, r[d]));
                else
                    return { error: `opBits ${sub}` };
                break;
            default:
                return { error: `opBits ${sub}` };
        }
        this.pc += 4n;
        return { error: null };
    }
    /** Execute an arithmetic or logical instruction. */
    alu(op) {
        const sub = bx(op, 6, 6);
        const a = bx(op, 12, 5), b = bx(op, 17, 5), c = bx(op, 22, 5), d = bx(op, 27, 5);
        const bit12 = bx(op, 12, 1), bit17 = bx(op, 17, 1), bit22 = bx(op, 22, 1), bit27 = bx(op, 27, 1);
        const r = this.regs;
        switch (sub) {
            case 0:
                r[a] = u64(sx32(BigInt(s32(r[b])) >> BigInt(Number(u64(r[d]) & 63n))));
                break;
            case 3:
                r[b] = u64(sx32(u64(r[d]) << BigInt(c & 31)));
                break;
            case 7: {
                if (bit27) {
                    const t = (d & 30) | bit12;
                    r[t] = u64(sx32(BigInt(ror32(u32(r[b]), c))));
                } else {
                    const shift = (d & 30) | bit22;
                    r[b] = BigInt(u32(r[a]) >>> (shift & 31));
                }
                break;
            }
            case 10:
                r[a] = u64(r[c] & r[d]);
                break;
            case 12:
                r[c] = u64(r[d] << BigInt(a + 32));
                break;
            case 13: break; // NOP
            case 14:
                r[b] = u64(r[a] + r[c]);
                break;
            case 16:
                r[a] = u64(r[b] - r[d]);
                break;
            case 18: {
                if (bit12) {
                    const t = (a & 30) | bit17;
                    r[d] = u64(sx32(BigInt(ror32(u32(r[t]), u32(r[c])))));
                } else {
                    const t = (a & 30) | bit27;
                    r[c] = BigInt(u32(r[t]) >>> (u32(r[b]) & 31));
                }
                break;
            }
            case 23:
                r[a] = u64(r[b] << BigInt(c & 63));
                break;
            case 29:
                r[d] = u64(r[a] ^ r[b]);
                break;
            case 30:
            case 50: {
                if (sub === 50)
                    r[b] = u64(this.pc + 4n);
                if (r[c] === 0x2abe04n) {
                    const err = this.callback(r[5]);
                    if (err.error)
                        return err;
                    this.pc += 4n;
                    return { error: null };
                }
                if (r[c] === 0x900000n) {
                    this.flag = 1;
                    this.pc += 4n;
                    return { error: null };
                }
                this.pc = u64(r[c]); // jump-register
                return { error: null };
            }
            case 32:
                if (r[b] !== 0n)
                    r[d] = r[c];
                break;
            case 33:
                if (bit27)
                    r[a] = ror64(r[c], r[b]);
                else {
                    const t = (d & 30) | bit22;
                    r[a] = u64(r[t] >> (r[b] & 63n));
                }
                break;
            case 34:
                r[a] = u64(sx32(u64(r[d]) << BigInt(u32(r[c]) & 31)));
                break;
            case 38:
                if (bit27) {
                    const t = (d & 30) | bit17;
                    r[t] = ror64(r[c], BigInt((a + 32) & 63));
                }
                else
                    r[a] = u64(r[c] >> BigInt(b + 32));
                break;
            case 43:
                r[a] = s32(r[c]) < s32(r[d]) ? 1n : 0n;
                break;
            case 44:
                r[a] = u64(r[c] | r[d]);
                break;
            case 45:
                if (!bit12) {
                    const t = (a & 30) | bit17;
                    r[d] = u64(r[t] >> (r[c] & 63n));
                }
                break;
            case 46:
                r[c] = u64(sx32(r[b] - r[a]));
                break;
            case 48:
                r[c] = u64(~(r[a] | r[d]));
                break;
            case 51:
                r[a] = u64(sx32(r[c] + r[d]));
                break;
            case 52:
                r[b] = u64(this.hi);
                break;
            case 54:
                r[b] = u64(r[a]) < u64(r[d]) ? 1n : 0n;
                break;
            case 57:
                this.hi = u64(BigInt(s32(r[a]) * s32(r[c])) >> 32n);
                break;
            case 58:
                r[c] = u64(r[b] << (r[a] & 63n));
                break;
            default:
                return { error: `alu ${sub}` };
        }
        this.pc += 4n;
        return { error: null };
    }
    /** Execute a branch instruction. */
    branch(op, cls) {
        const r = this.regs;
        const tail = (cond, off) => {
            this.pc = cond ? u64(this.pc + 4n + (sx16(off) * 4n)) : u64(this.pc + 4n);
            return { error: null };
        };
        switch (cls) {
            case 13: { // pc-relative to code base, unsigned 26-bit offset
                const off = Number((op >> 11n) & 31n) | Number((op >> 1n) & 992n) | Number((op >> 6n) & 31744n) | Number((op >> 11n) & 32768n) | Number((op >> 11n) & 1015808n) | Number((op >> 1n) & 32505856n) | Number((op >> 6n) & 33554432n);
                this.pc = u64(CODE_BASE + BigInt(off) * 4n);
                return { error: null };
            }
            case 20: { // reg != reg
                const regA = (bx(op, 27, 5) & 16) | bx(op, 12, 4);
                const regB = bx(op, 7, 5);
                const off = BigInt(bx(op, 26, 5) | (bx(op, 16, 10) & 0x3e0) | ((Number(op >> 6n)) & 0x7c00) | (bit6(op) << 15));
                return tail(r[regA] !== r[regB], off);
            }
            case 29: { // reg <= 0
                const regA = (bx(op, 27, 5) & 16) | (bit7(op) << 2);
                const off = BigInt(bx(op, 11, 5) | (bx(op, 21, 10) & 0x3e0) | ((Number(op >> 11n)) & 0x7c00) | (bit1(op) << 15));
                return tail(s32(r[regA]) <= 0, off);
            }
            case 43: { // reg > 0
                const regA = (bx(op, 27, 5) & 16) | bx(op, 7, 4);
                const off = BigInt(bx(op, 11, 10) | ((Number(op >> 16n)) & 0x7c00) | (bit21(op) << 15));
                return tail(s32(r[regA]) > 0, off);
            }
            case 45: { // reg == reg
                const regA = (bx(op, 27, 5) & 16) | bx(op, 22, 4);
                const regB = (bx(op, 17, 5) & 16) | bx(op, 7, 4);
                const off = BigInt(bx(op, 16, 5) | (bx(op, 21, 10) & 0x3e0) | ((Number(op >> 1n)) & 0x7c00) | (bit6(op) << 15));
                return tail(r[regA] === r[regB], off);
            }
            default:
                return { error: `branch ${cls}` };
        }
    }
    /** Execute an immediate-value instruction. */
    immediate(op, cls) {
        const r = this.regs;
        switch (cls) {
            case 6: {
                const imm = BigInt(bx(op, 6, 5) | ((Number(op >> 16n)) & 0x7fe0) | (bit1(op) << 15));
                const regA = (bit7(op) << 4) | bx(op, 17, 4);
                const regB = (bx(op, 27, 5) & 16) | bx(op, 12, 4);
                r[regA] = u64(r[regB] ^ u64(imm));
                break;
            }
            case 15: {
                const imm = sx16(BigInt(bx(op, 6, 10) | ((Number(op >> 16n)) & 0x7c00) | (bit16(op) << 15)));
                const regA = bx(op, 17, 5);
                const regB = (bx(op, 27, 5) & 16) | bx(op, 22, 4);
                r[regA] = u64(r[regB] + u64(imm));
                break;
            }
            case 33: {
                const imm = sx16(BigInt(bx(op, 11, 5) | (bx(op, 1, 10) & 0x3e0) | ((Number(op >> 16n)) & 0x7c00) | (bit21(op) << 15)));
                const regA = (bx(op, 27, 5) & 16) | bx(op, 17, 4);
                const target = (bit16(op) << 4) | bx(op, 22, 4);
                r[target] = u64(r[regA]) < u64(imm) ? 1n : 0n;
                break;
            }
            case 48: {
                const imm = BigInt(bx(op, 16, 5) | ((Number(op >> 1n)) & 0x7fe0) | (bit21(op) << 15));
                r[bx(op, 22, 5)] = u64(r[bx(op, 27, 5)] | u64(imm));
                break;
            }
            case 52: {
                const imm = BigInt(bx(op, 16, 5) | (bx(op, 21, 10) & 0x3e0) | ((Number(op << 4n)) & 0x7c00) | (bit21(op) << 15));
                const regA = (bit11(op) << 4) | bx(op, 22, 4);
                r[regA] = u64(sx16(imm) << 16n);
                break;
            }
            case 53: {
                const imm = BigInt(bx(op, 16, 5) | (bx(op, 21, 10) & 0x3e0) | ((Number(op << 4n)) & 0x7c00) | (bit21(op) << 15));
                const regA = (bit7(op) << 4) | bx(op, 22, 4);
                const regB = (bx(op, 27, 5) & 16) | bx(op, 12, 4);
                r[regA] = u64(r[regB] & u64(imm));
                break;
            }
            case 55: {
                const imm = sx16(BigInt(((Number(op >> 6n)) & 0x7c1f) | (bx(op, 16, 16) & 0x3e0) | (bit26(op) << 15)));
                const regA = (bx(op, 27, 5) & 16) | bx(op, 12, 4);
                const target = (bit11(op) << 4) | bx(op, 27, 4);
                r[target] = s32(r[regA]) < Number(imm) ? 1n : 0n;
                break;
            }
            case 59: {
                const imm = sx16(BigInt(bx(op, 21, 5) | (bx(op, 6, 10) & 0x3e0) | ((Number(op >> 16n)) & 0x7c00) | (bit22(op) << 15)));
                const regA = (bit16(op) << 4) | bx(op, 7, 4);
                const regB = (bx(op, 27, 5) & 16) | bx(op, 17, 4);
                r[regA] = u64(sx32(r[regB]) + BigInt(Number(imm)));
                break;
            }
            default:
                return { error: `immediate ${cls}` };
        }
        this.pc += 4n;
        return { error: null };
    }
    /** Execute a transfer instruction. */
    transfer(op, cls) {
        const r = this.regs;
        const base = (bx(op, 22, 4) | (bx(op, 27, 5) & 16));
        const rt = (bx(op, 27, 4) | (bx(op, 17, 5) & 16));
        switch (cls) {
            case 16: { // STB
                const off = sx16(BigInt(bx(op, 16, 5) | ((Number(op >> 1n)) & 0x7fe0) | (bit26(op) << 15)));
                this.mem.write(r[base] + off, r[rt], 1);
                break;
            }
            case 1: { // LDW
                const off = sx16(BigInt(bx(op, 21, 5) | (bx(op, 1, 10) & 0x3e0) | ((Number(op >> 16n)) & 0x7c00) | (bit16(op) << 15)));
                const base2 = (bx(op, 27, 5) & 16) | bx(op, 12, 4);
                const rt2 = (bit11(op) << 4) | bx(op, 17, 4);
                r[rt2] = u64(sx32(this.mem.read(r[base2] + off, 4n)));
                break;
            }
            case 24: { // LDD
                const off = sx16(BigInt(bx(op, 6, 5) | (bx(op, 11, 10) & 0x3e0) | ((Number(op >> 1n)) & 0x7c00) | (bit26(op) << 15)));
                r[rt] = u64(this.mem.read(r[base] + off, 8n));
                break;
            }
            case 22: { // STW
                const off = sx16(BigInt(bx(op, 11, 5) | (bx(op, 16, 10) & 0x3e0) | ((Number(op << 4n)) & 0x7c00) | (bit26(op) << 15)));
                const rt2 = (bit16(op) << 4) | bx(op, 27, 4);
                const base2 = (bx(op, 27, 5) & 16) | bx(op, 17, 4);
                this.mem.write(r[base2] + off, r[rt2], 4);
                break;
            }
            case 31: { // LDH
                const off = sx16(BigInt(bx(op, 16, 15) | (bit11(op) << 15)));
                const base2 = (bx(op, 27, 5) & 16) | bx(op, 7, 4);
                const rt2 = (bit6(op) << 4) | bx(op, 12, 4);
                const a = r[base2] + off;
                const v = this.mem.read(a, 2n);
                if (globalThis.__ldhLog)
                    globalThis.__ldhLog.push(`ldh r${rt2} = mem[${Number(a).toString(16)}] = ${Number(v).toString(16)}`);
                r[rt2] = u64(v);
                break;
            }
            case 26: { // STD
                const off = sx16(BigInt(bx(op, 16, 5) | (bx(op, 6, 10) & 0x3e0) | ((Number(op << 4n)) & 0x7c00) | (bit26(op) << 15)));
                this.mem.write(r[base] + off, r[rt], 8);
                break;
            }
            case 61: { // LDB
                const off = sx16(BigInt(bx(op, 16, 5) | (bx(op, 6, 10) & 0x3e0) | ((Number(op << 4n)) & 0x7c00) | (bit26(op) << 15)));
                r[rt] = u64(sx8(this.mem.read(r[base] + off, 1n)));
                break;
            }
            case 40: { // LDBU
                const off = sx16(BigInt(bx(op, 16, 5) | (bx(op, 21, 10) & 0x3e0) | ((Number(op << 4n)) & 0xfc00)));
                const target = (bx(op, 17, 5) & 16) | bx(op, 12, 4);
                r[target] = u64(this.mem.read(r[base] + off, 1n));
                break;
            }
            default:
                return this.unaligned(op, cls);
        }
        this.pc += 4n;
        return { error: null };
    }
    /** Execute an unaligned memory instruction. */
    unaligned(op, cls) {
        const r = this.regs;
        if (cls === 47) { // 32-bit load-merge
            const off = sx16(BigInt(bx(op, 16, 5) | (bx(op, 1, 10) & 0x3e0) | ((Number(op >> 16n)) & 0x7c00) | (bit21(op) << 15)));
            const base = (bx(op, 27, 5) & 16) | bx(op, 12, 4);
            const rt = (bit11(op) << 4) | bx(op, 22, 4);
            const addr = r[base] + off;
            const aligned = addr & ~3n;
            const shift = Number((addr & 3n) * 8n);
            const v = (this.mem.read(aligned, 4n) << BigInt(shift)) | (u64(r[rt]) & (0xffffffn >> BigInt(shift)));
            r[rt] = u64(sx32(v));
        }
        else if (cls === 28) { // 64-bit load-merge
            const off = sx16(BigInt(bx(op, 26, 5) | (bx(op, 6, 10) & 0x3e0) | ((Number(op >> 11n)) & 0x7c00) | (bit6(op) << 15)));
            const base = (bx(op, 27, 5) & 16) | bx(op, 17, 4);
            const rt = (bit16(op) << 4) | bx(op, 7, 4);
            const addr = r[base] + off;
            const aligned = addr & ~7n;
            const lowShift = Number((addr & 7n) * 8n);
            const shift = 56 - lowShift;
            const v = (this.mem.read(aligned, 8n) << BigInt(shift)) | (u64(r[rt]) & (0x00ffffffffffffffn >> BigInt(lowShift)));
            r[rt] = u64(v);
        }
        else if (cls === 49) { // 64-bit load-merge
            const off = sx16(BigInt(bx(op, 16, 5) | (bx(op, 21, 11) & 992) | (Number(op << 4n) & 64512)));
            const base = (bx(op, 27, 5) & 16) | bx(op, 22, 4);
            const rt = (bx(op, 17, 15) & 16) | bx(op, 12, 4);
            const addr = r[base] + off;
            const shift = Number((addr & 7n) * 8n);
            const aligned = addr & ~7n;
            const mask = shift === 0 ? 0n : u64(-1n << BigInt(64 - shift));
            r[rt] = u64((this.mem.read(aligned, 8n) >> BigInt(shift)) | (r[rt] & mask));
        }
        else if (cls === 63) { // 32-bit load-merge
            const off = sx16(BigInt(bx(op, 6, 5) | (Number(op >> 11n) & 992) | (Number(op >> 1n) & 31744) | (Number(op >> 6n) & 32768)));
            const base = bx(op, 27, 5);
            const rt = bx(op, 22, 5);
            const addr = r[base] + off;
            const shift = Number((addr & 3n) * 8n);
            const aligned = addr & ~3n;
            const mask = shift === 0 ? 0 : (0xffffffff << (32 - shift)) >>> 0;
            const value = ((u32(this.mem.read(aligned, 4n)) >>> shift) | (u32(r[rt]) & mask)) >>> 0;
            r[rt] = u64(sx32(BigInt(value)));
        }
        else if (cls === 62) { // 64-bit store-merge
            const off = sx16(BigInt((Number(op << 4n) & 64512) | bx(op, 16, 10)));
            const base = bx(op, 27, 5);
            const src = (bx(op, 22, 10) & 16) | bx(op, 12, 4);
            const addr = r[base] + off;
            const lowShift = Number((addr & 7n) * 8n);
            const aligned = addr & ~7n;
            const mask = u64(-256n << BigInt(lowShift));
            const shift = 56 - lowShift;
            const value = u64((this.mem.read(aligned, 8n) & mask) | (r[src] >> BigInt(shift)));
            if (!this.mem.write(aligned, value, 8)) return { error: "unaligned write" };
        }
        else if (cls === 19) { // 64-bit store-merge
            const off = sx16(BigInt(bx(op, 16, 15) | (bit11(op) << 15)));
            const base = (bx(op, 27, 5) & 16) | bx(op, 7, 4);
            const rt = (bit6(op) << 4) | bx(op, 12, 4);
            const addr = r[base] + off;
            const aligned = addr & ~7n;
            const shift = Number((addr & 7n) * 8n);
            const mask = (1n << BigInt(shift)) - 1n;
            const v = (u64(r[rt]) << BigInt(shift)) | (this.mem.read(aligned, 8n) & mask);
            this.mem.write(aligned, v, 8);
        }
        else
            return { error: `unaligned ${cls}` };
        this.pc += 4n;
        return { error: null };
    }
    /** Handle a native callback requested by the F13 program. */
    callback(argAddr) {
        const m = this.mem;
        const fn = m.read(argAddr, 8n);
        const a1 = m.read(argAddr + 8n, 8n);
        const a2 = m.read(argAddr + 16n, 8n);
        const a3 = m.read(argAddr + 24n, 8n);
        const n = Number(fn);
        if (n > 0x2ab038) {
            if (n > 0x2ab958) {
                if (n === 0x3a0840) {
                    if (!m.copyMem(a1, a2, Number(a3)))
                        return { error: "copyMem" };
                }
                else if (n === 0x80000b00) {
                    if (!m.fill(a1, u32(a2), Number(a3)))
                        return { error: "fill" };
                }
                else if (n === 0x80000e00 || n === 0x80001600) {
                    if (!m.copyMem(a1, a2, Number(a3)))
                        return { error: "copyMem" };
                    if (!m.write(argAddr + 32n, a1, 8))
                        return { error: "write" };
                }
                else if (n === 0x80007000) {
                    const a4 = m.read(argAddr + 32n, 8n);
                    if (u64(a3) < u64(a4))
                        return { error: "syscall range" };
                    if (!m.fill(a1, u32(a2), Number(a3)))
                        return { error: "fill" };
                    if (!m.write(argAddr + 40n, a1, 8))
                        return { error: "write" };
                }
                else
                    return { error: `syscall ${n.toString(16)}` };
            }
            else {
                if (n > 0x2ab4c8) {
                    if (n === 0x2ab710 || n === 0x2ab958)
                        this.makeTables(n);
                    else
                        return { error: `syscall ${n.toString(16)}` };
                }
                else if (n === 0x2ab280 || n === 0x2ab4c8)
                    this.makeTables(n);
                else
                    return { error: `syscall ${n.toString(16)}` };
            }
        }
        else if (n > 0x22441c) {
            if (n === 0x298054) {
                if (!m.write(a1, 0n, 8))
                    return { error: "write" };
                if (!m.write(a1 + 8n, 0n, 8))
                    return { error: "write" };
            }
            else if (n === 0x26f2e8) {
                const count = Number(m.read(argAddr + 20n, 4n));
                if (count > 256)
                    return { error: "syscall count" };
                const buf = new Uint8Array(count).fill(u32(a2) & 0xff);
                if (!m.str(a1, buf, count, count))
                    return { error: "str" };
            }
            else if (n === 0x26f52c) { /* no-op success */ }
            else
                return { error: `syscall ${n.toString(16)}` };
        }
        else if (n > 0x223fdc) {
            if (n === 0x22438c || n === 0x22441c) {
                if (!m.write(argAddr + 8n, 0n, 4))
                    return { error: "write" };
            }
            else
                return { error: `syscall ${n.toString(16)}` };
        }
        else if (n === 0x17d5a4) {
            if (!m.decodeLiteral(a1, a2, a3))
                return { error: "decodeLiteral" };
        }
        else if (n === 0x223fdc) {
            if (!m.write(argAddr + 8n, 0n, 4))
                return { error: "write" };
        }
        else
            return { error: `syscall ${n.toString(16)}` };
        return { error: null };
    }
    /** Build an F13 runtime lookup table. */
    makeTables(id) {
        const P = {
            0x2ab038: [0x4628b8, 0xedda0, 0x3d6c40, 0xee450],
            0x2ab280: [0x462900, 0xee840, 0x3d6c70, 0xeeef0],
            0x2ab4c8: [0x462948, 0xf2de0, 0x3d6ca0, 0xf9870],
            0x2ab710: [0x462990, 0xfd800, 0x3d6cd0, 0xf0400],
            0x2ab958: [0x4629d8, 0xf07f0, 0x3d6d00, 0xf0e90],
        };
        const p = P[id];
        if (!p)
            return;
        const [p0, , p2, p3] = p;
        const seed = this.mem.read(BigInt(p0), 8n);
        if (seed === 0n)
            return;
        const top = (this.mem.heapTop + 0x4000 + 63) & ~63;
        if (top + 0x4000 >= STACK_TOP)
            return;
        this.mem.heapTop = top + 0x4000;
        for (let i = 0; i < 8; i++) {
            this.mem.write(BigInt(p0 + i * 8), BigInt(top + i * 0x800), 8);
        }
        // runTable(vm, p2, top, 0) then 7 subprograms per asm
        this.runTable(BigInt(p3), BigInt(top), 0n);
        for (let i = 0; i < 7; i++) {
            this.runTable(BigInt(p3), BigInt(top + i * 0x800 + 0x800), 0n);
        }
        void p2;
    }
    // nested subprogram run (f13vm.runTable): exit when flag set via 0x900000-store
    /** Execute a table lookup call. */
    runTable(entry, r2, r3) {
        const savedHi = this.hi;
        const savedFlag = this.flag;
        const frame = (this.mem.heapTop + 64 + 63) & ~63;
        if (frame + 64 >= STACK_TOP)
            return { error: "runTable heap" };
        this.mem.heapTop = frame;
        this.mem.write(BigInt(frame), 0x2abe04n, 8);
        this.mem.write(BigInt(frame + 8), r3, 8);
        this.mem.write(BigInt(frame + 16), 0x2abe04n, 8);
        this.regs[4] = BigInt(frame);
        this.regs[5] = r3;
        this.regs[6] = r3 + 32n;
        this.regs[7] = 0x2abe04n;
        this.regs[29] = 0x880000n;
        this.regs[31] = 0x900000n;
        this.pc = entry;
        this.hi = 0n;
        this.flag = 0;
        for (let steps = 0; steps < 0x16e360; steps++) {
            if (this.flag)
                break;
            const bounds = this.pc - CODE_BASE;
            if (bounds >= 0x4a570n)
                return { error: "runTable pc range" };
            const err = this.step();
            if (err.error)
                return err;
        }
        this.hi = savedHi;
        this.flag = savedFlag;
        void r2;
        return { error: null };
    }
    /** Execute the F13 program until its exit address. */
    run(stopAddr, limit) {
        for (let steps = 0; steps < limit; steps++) {
            if (this.pc === stopAddr)
                return { error: null };
            if (stopAddr === 0x900000n && this.flag)
                return { error: null };
            const bounds = this.pc - CODE_BASE;
            if (bounds >= 0x4a570n)
                return { error: "pc range" };
            const err = this.step();
            if (err.error)
                return err;
        }
        return { error: null };
    }
}
// Field13Image.Digest: 52-byte branch mix + VM run + checksum tail.
function f13Digest(image, sym, sm3, md5, ts) {
    const buf = new Uint8Array(52);
    buf.set(sm3.subarray(0, 32), 0);
    buf.set(md5.subarray(0, 16), 32);
    buf[48] = ts & 0xff;
    buf[49] = (ts >>> 8) & 0xff;
    buf[50] = (ts >>> 16) & 0xff;
    buf[51] = (ts >>> 24) & 0xff;
    let state = 0x20230928 >>> 0;
    for (let i = 0; i < 52; i++) {
        if (i & 1)
            state = (~((state >>> 7) ^ state ^ (buf[i] | (state << 12)))) >>> 0;
        else
            state = ((state >>> 4) ^ state ^ (state << 6) ^ buf[i]) >>> 0;
    }
    const branch = state & 15;
    const mem = new Mem(image, sym);
    mem.write(0x710000n, 0x730000n, 8);
    mem.write(0x710008n, 0x740000n, 8);
    mem.write(0x710010n, BigInt(branch), 8);
    mem.write(0x710018n, BigInt(ts >>> 0), 8);
    mem.write(0x710020n, 0x2abe04n, 8);
    mem.str(0x740000n, buf, 52, 52);
    mem.write(0x730018n, BigInt(branch), 8);
    mem.write(0x730020n, BigInt(ts >>> 0), 8);
    const vm = new VM(mem);
    vm.pc = CODE_BASE;
    const err = vm.run(0xecc40n, 0x30d40);
    if (err.error)
        return null;
    const outPtr = mem.read(0x730010n, 8n);
    const out = mem.readBytes(outPtr, 16);
    let sum = 0x20220420 >>> 0;
    for (let i = 0; i < 12; i++) {
        const mixed = (sum ^ (sum >>> (i & 1 ? 5 : 3))) >>> 0;
        const value = i & 1 ? (out[i] | (sum << 11)) : (out[i] ^ (sum << 7));
        sum = (mixed ^ (i & 1 ? ~value : value)) >>> 0;
    }
    const result = new Uint8Array(20);
    result.set(out, 0);
    const tail = (((sum | 4) ^ 0x1000000) | 0x20) >>> 0;
    result[16] = tail & 0xff;
    result[17] = (tail >>> 8) & 0xff;
    result[18] = (tail >>> 16) & 0xff;
    result[19] = (tail >>> 24) & 0xff;
    return result;
}
// NewField13Image symbol table parse (best-effort transcription; verified against native dump).
function parseSymbolTable(image) {
    const sym = new Map();
    let pos = 0x1d60;
    const dv = new DataView(image.buffer, image.byteOffset, image.byteLength);
    while (pos + 24 <= 0x65708) {
        const w1 = dv.getBigUint64(pos + 8, true);
        pos += 24;
        const key = dv.getBigUint64(pos - 24, true);
        const value = w1 === 1027n ? dv.getBigUint64(pos - 8, true) : ((w1 >> 32n) << 8n) + 0x80000000n;
        sym.set(Number(key), value);
    }
    return sym;
}
/** Read instruction bit 1. */
const bit1 = (op) => Number((op >> 1n) & 1n);
/** Read instruction bit 6. */
const bit6 = (op) => Number((op >> 6n) & 1n);
/** Read instruction bit 7. */
const bit7 = (op) => Number((op >> 7n) & 1n);
/** Read instruction bit 11. */
const bit11 = (op) => Number((op >> 11n) & 1n);
/** Read instruction bit 12. */
const bit12 = (op) => Number((op >> 12n) & 1n);
/** Read instruction bit 16. */
const bit16 = (op) => Number((op >> 16n) & 1n);
/** Read instruction bit 21. */
const bit21 = (op) => Number((op >> 21n) & 1n);
/** Read instruction bit 22. */
const bit22 = (op) => Number((op >> 22n) & 1n);
/** Read instruction bit 26. */
const bit26 = (op) => Number((op >> 26n) & 1n);
