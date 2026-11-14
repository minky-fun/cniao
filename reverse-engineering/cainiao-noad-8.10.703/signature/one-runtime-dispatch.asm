; Fixed Mach-O SHA-256: d305a955a56094e30bc693249e455fdae9fd8ba04cc2ec66e573ca02bb0e5b61
; Selected instructions only. Addresses are unslid VM addresses.
0x102b9ac48 bl #0x104431844              ; [One respondsToSelector:]
0x102b9ac60 bl #0x104431844              ; [One methodForSelector:]
0x102b9ac74 blr x8                        ; +play: IMP 0x102b8632c
0x102b863c4 adrp x8, #0x1066a3000
0x102b863c8 ldr x8, [x8, #0x300]         ; initialized image pointer 0x102b878e4
0x102b863d8 blr x8
0x102b879a0 ldr x8, [x24, #0xff0]        ; 0x1068fdff0, installed by 0x102b87b04
0x102b879a4 cbz x8, #0x102b87a64
0x102b879c0 mov w1, #0x17
0x102b879c4 mov w2, #0x12
0x102b879d0 blr x8                        ; (2,23,18,0)
0x102b879d4 cbz x0, #0x102b87a6c
0x102ba9ba4 mov w1, #0x17
0x102ba9ba8 mov w2, #0x18
0x102ba9bb0 blr x8                        ; registers (2,23,24,0)
0x102ba9bc0 bl #0x102b87aac              ; installs 0x1068fdff0
0x102ba96b0 adrp x8, #0x1069c1000       ; handler for (2,23,18,0)
0x102ba96b4 ldrb w0, [x8, #0x5b8]
0x102ba96b8 ret
0x102ba932c ldr x19, [x0]               ; handler input first 8-byte field
0x102ba9330 cmp w19, #3
0x102ba9348 ldr w8, [x0, #8]             ; handler input second field
0x102ba934c cbz w8, #0x102ba93b8      ; synthetic zero follows this branch
0x102ba93b8 ldr w1, [x0, #0x10]        ; handler input third field
0x102ba93bc mov x0, x19
0x102ba93c0 bl #0x102b9ba44            ; secondary callback path
0x102ba9900 mov w23, #1                   ; same initialization function
0x102ba9de4 adrp x8, #0x1069c1000
0x102ba9de8 strb w23, [x8, #0x5b8]      ; later initialization step, not executed in slice
0x102b9bb68 ldr x8, [x8, #0x200]         ; 0x1068fe200 is zero in current slice
0x102b9bb6c ldr x8, [x8, #8]            ; fault address 0x8
0x102b9bb70 add x3, sp, #0x10       ; fourth argument is a local payload pointer
0x102b9bb74 mov w0, #1
0x102b9bb78 mov w1, #8
0x102b9bb7c mov w2, #2
0x102b9bb80 mov x4, #0               ; fifth argument is zero
0x102b9bb84 blr x8                   ; secondary callback receives ids (1,8,2), payload, zero
0x102aa98d4 sub sp, sp, #0x30        ; real core table second callback
0x102aa98e0 mov x5, x4               ; fifth argument becomes error pointer
0x102aa98e4 mov x4, x3               ; fourth argument becomes handler payload
0x102aa992c mov w3, #0               ; lookup uses flag zero
0x102aa993c b #0x102aa973c          ; shared dispatch implementation
0x102aa9890 mov x0, x20              ; payload passed to registered handler
0x102aa9894 mov x1, x19              ; error pointer passed to handler
0x102aa9898 blr x8
0x102a88f9c stp x29, x30, [sp, #-0x10]! ; registered (1,8,2,0) handler
0x102a88fac ldr x0, [x9, #0x6b8]    ; missing sync object in isolated probe
0x102a88e08 blr x8                   ; native register (1,8,1,0)
0x102a88e64 blr x8                   ; native register (1,8,2,0)
0x102a88e94 bl #0x102a71ee0         ; constructs sync object before global write
0x102a88e98 str x0, [x21, #0x6b8]   ; global sync object write after constructor returns
0x102a71ef8 mov w0, #0x90           ; sync object allocation size
0x102a71f3c add x0, x19, #0x40     ; condition variable embedded in object
0x102a71f44 bl #0x104431bec        ; first pthread_cond_init boundary
0x102a71f94 bl #0x104431c40        ; later pthread_create call
