#include <avr/io.h>

#define IO(reg) _SFR_IO_ADDR(reg)
#define F_CPU 16000000
#define BAUD 9600
#define UBRR_VALUE ((F_CPU + 4 * BAUD) / (8 * BAUD) - 1)
#define SLOT_CYCLES (10 * 8 * (UBRR_VALUE + 1))

#ifndef TIMER1_INTERVAL
#define TIMER1_INTERVAL 960
#endif
#ifndef TIMER2_INTERVAL
#define TIMER2_INTERVAL 1440
#endif
#define TIMER1_STR "ping\n\r"
#define TIMER2_STR "pong\n\r"
#define DEFAULT_LENGTH 6
#define TEXT_LIMIT 16
#define WIRE_LIMIT (TEXT_LIMIT + 2)
#define PERIOD1 0
#define PERIOD2 2
#define LENGTH1 4
#define LENGTH2 5
#define TEXT1 6
#define TEXT2 (TEXT1 + WIRE_LIMIT)
#define CONFIG_SIZE (TEXT2 + WIRE_LIMIT)

#if COMMANDS
#define REPLY_SLOTS 5
#else
#define REPLY_SLOTS 0
#endif

#if TIMER1_INTERVAL < 1 || TIMER1_INTERVAL > 65535 || TIMER2_INTERVAL < 1 || TIMER2_INTERVAL > 65535
#error "Timer intervals must be in 1..65535 character slots"
#endif
.set gcd_a, TIMER1_INTERVAL
.set gcd_b, TIMER2_INTERVAL
.rept 24
    .if gcd_b
        .set gcd_remainder, gcd_a % gcd_b
        .set gcd_a, gcd_b
        .set gcd_b, gcd_remainder
    .endif
.endr
.if gcd_a < (2 * DEFAULT_LENGTH + REPLY_SLOTS)
    .error "Default intervals do not leave enough slots between messages"
.endif

#define tx_byte r2
#define tx_ready r3
#define count1_l r4
#define count1_h r5
#define count2_l r6
#define count2_h r7
#define stream_l r8
#define active_l r10
#define active_h r11
#define pending r12
#define delay2 r13
#define reply r14
#define remaining r15

.section .bss
cfg_a: .skip CONFIG_SIZE
#if COMMANDS
ok_sram: .skip 4
error_sram: .skip REPLY_SLOTS
cfg_b: .skip CONFIG_SIZE
#endif

.section .vectors,"ax",@progbits
.global __vectors
__vectors:
    rjmp reset
    .org TIMER1_COMPA_vect_num * 2
    rjmp timer_tick

.section .text
reset:
    cli
    ldi r16, hi8(RAMEND)
    out IO(SPH), r16
    ldi r16, lo8(RAMEND)
    out IO(SPL), r16
    clr r1
    clr tx_ready
    clr remaining
    clr pending
    clr reply

    ldi r26, lo8(cfg_a)
    ldi r27, hi8(cfg_a)
    movw active_l, r26
    ldi r30, lo8(default_config)
    ldi r31, hi8(default_config)
    ldi r16, defaults_end - default_config
copy_defaults:
    lpm r17, Z+
    st X+, r17
    dec r16
    brne copy_defaults

    ldi r16, hi8(UBRR_VALUE)
    out IO(UBRRH), r16
    ldi r16, lo8(UBRR_VALUE)
    out IO(UBRRL), r16
    ldi r16, (1 << U2X)
    out IO(UCSRA), r16
    ldi r16, (1 << URSEL) | (1 << UCSZ1) | (1 << UCSZ0)
    out IO(UCSRC), r16
#if COMMANDS
    ldi r16, (1 << TXEN) | (1 << RXEN)
#else
    ldi r16, (1 << TXEN)
#endif
    out IO(UCSRB), r16

    rcall restart_schedule
    rcall plan_tick
    ldi r16, hi8(SLOT_CYCLES - 1)
    out IO(OCR1AH), r16
    ldi r16, lo8(SLOT_CYCLES - 1)
    out IO(OCR1AL), r16
    ldi r16, (1 << OCF1A)
    out IO(TIFR), r16
    ldi r16, (1 << OCIE1A)
    out IO(TIMSK), r16
    ldi r16, (1 << WGM12) | (1 << CS10)
    out IO(TCCR1B), r16
    sei
#if !COMMANDS
foreground:
#endif
    rjmp foreground

timer_tick:
    in r0, IO(SREG)
    push r16
    push r30
    push r31

    in r16, IO(TCNT1L)
    ldi r30, lo8(pm(tx_alignment))
    ldi r31, hi8(pm(tx_alignment))
    add r30, r16
    adc r31, r1
    ijmp
tx_alignment:
    .rept 32
        nop
    .endr
    sbrc tx_ready, 0
    out IO(UDR), tx_byte

#if COMMANDS

    tst pending
    breq tick_plan
    tst remaining
    brne tick_plan
    rcall other_config
    movw active_l, r30
    rcall restart_schedule
    clr pending
tick_plan:
#endif
    rcall plan_tick
    pop r31
    pop r30
    pop r16
    out IO(SREG), r0
    reti

restart_schedule:
    movw r30, active_l
    ldd count1_l, Z+PERIOD1
    ldd count1_h, Z+PERIOD1+1
    ldd count2_l, Z+PERIOD2
    ldd count2_h, Z+PERIOD2+1
    ldd delay2, Z+LENGTH1
    ret

plan_tick:
    clr tx_ready
    ldi r16, 1
    movw r30, active_l
    sub count1_l, r16
    sbc count1_h, r1
    brne advance_timer2
    ldd count1_l, Z+PERIOD1
    ldd count1_h, Z+PERIOD1+1
    ldd remaining, Z+LENGTH1
    adiw r30, TEXT1
    movw stream_l, r30
    sbiw r30, TEXT1
advance_timer2:
    tst delay2
    breq decrement_timer2
    dec delay2
    rjmp choose_byte
decrement_timer2:
    sub count2_l, r16
    sbc count2_h, r1
    brne choose_byte
    ldd count2_l, Z+PERIOD2
    ldd count2_h, Z+PERIOD2+1
    ldd remaining, Z+LENGTH2
    adiw r30, TEXT2
    movw stream_l, r30
choose_byte:
    tst remaining
    brne stage_byte
#if COMMANDS
    tst reply
    breq no_byte

    ldi r16, REPLY_SLOTS
    cp count1_l, r16
    cpc count1_h, r1
    brlo no_byte
    cp count2_l, r16
    cpc count2_h, r1
    brlo no_byte
    ldi r30, lo8(error_sram)
    ldi r31, hi8(error_sram)
    mov remaining, r16
    ldi r16, 1
    cp reply, r16
    brne start_reply
    ldi r30, lo8(ok_sram)
    ldi r31, hi8(ok_sram)
    dec remaining
start_reply:
    movw stream_l, r30
    clr reply
    rjmp stage_byte
#endif
no_byte:
    ret
stage_byte:
    movw r30, stream_l
    ld tx_byte, Z+
    movw stream_l, r30
    dec remaining
    inc tx_ready
    ret

#if COMMANDS
other_config:
    ldi r30, lo8(cfg_a)
    ldi r31, hi8(cfg_a)
    cp active_l, r30
    brne other_config_done
    ldi r30, lo8(cfg_b)
    ldi r31, hi8(cfg_b)
other_config_done:
    ret

#endif
default_config:
    .word TIMER1_INTERVAL, TIMER2_INTERVAL
    .byte DEFAULT_LENGTH, DEFAULT_LENGTH
default_text1:
    .ascii TIMER1_STR
    .zero WIRE_LIMIT - (. - default_text1)
default_text2:
    .ascii TIMER2_STR
    .zero WIRE_LIMIT - (. - default_text2)
#if COMMANDS
    .ascii "OK\n\rERR\n\r"
#endif
defaults_end:
    .balign 2
