import {bufferCall, bufferEntries, type BufferHeap} from './portable_buffer'
import type {VmMemory} from './portable_vm_memory'

/** Clone a verified SDK buffer and XOR the clone with the explicit cached runtime byte. */
export function decodeSdkBuffer(source: bigint, cachedByte: number, memory: VmMemory, heap: BufferHeap): bigint {
  if (!Number.isInteger(cachedByte) || cachedByte < 0 || cachedByte > 255) throw new Error('SDK cached byte outside uint8')
  if (source === 0n) return 0n
  const data = memory.read(source, 8)
  if (data.length !== 8) throw new Error('SDK source pointer read truncated')
  if (data.every(value => value === 0)) return 0n
  const fields = memory.read(source + 8n, 8)
  if (fields.length !== 8) throw new Error('SDK buffer fields read truncated')
  const length = new DataView(fields.buffer, fields.byteOffset, 8).getInt32(0, true)
  const capacity = new DataView(fields.buffer, fields.byteOffset, 8).getInt32(4, true)
  if (length === 0 || length > capacity) return 0n
  if (length < 0 || capacity < 0) throw new Error('Unsupported invalid SDK buffer length')
  const method = memory.read(source + 0x48n, 8)
  if (method.length !== 8 || new DataView(method.buffer, method.byteOffset, 8).getBigUint64(0, true) !== bufferEntries.clone) {
    throw new Error('Unsupported SDK clone method')
  }
  const output = bufferCall(bufferEntries.clone, [source], memory, heap)
  if (!output) throw new Error('Native SDK clone failure has no successful continuation')
  const outputFields = memory.read(output, 12)
  if (outputFields.length !== 12) throw new Error('SDK clone header read truncated')
  const view = new DataView(outputFields.buffer, outputFields.byteOffset, 12)
  const outputData = view.getBigUint64(0, true)
  const outputLength = view.getInt32(8, true)
  if (outputLength < 0 || outputLength > 0x1000000) throw new Error('SDK clone length outside supported heap boundary')
  for (let index = 0; index < outputLength; index++) {
    const address = outputData + BigInt(index)
    const byte = memory.read(address, 1)
    if (byte.length !== 1) throw new Error('SDK clone byte read truncated')
    memory.write(address, Uint8Array.of(byte[0] ^ cachedByte))
  }
  return output
}
