#include <avr/io.h>
#define F_CPU 16000000
#define BAUD 9600
#define TIMER1_DURATION 1000
#define TIMER2_DURATION 1500
#define TICK_TOP (F_CPU / 8000 - 1)
#define UBRR_VALUE ((F_CPU + 4 * BAUD) / (8 * BAUD) - 1)

.section .vectors,"ax",@progbits
.global __vectors
__vectors:
    rjmp reset
    .org TIMER1_COMPA_vect_num * 2
    rjmp update_timers
.section .text

reset:
    cli
    ldi r16, hi8(RAMEND)
    out _SFR_IO_ADDR(SPH), r16
    ldi r16, lo8(RAMEND)
    out _SFR_IO_ADDR(SPL), r16

    ldi r24, lo8(TIMER1_DURATION)
    ldi r25, hi8(TIMER1_DURATION)
    ldi r26, lo8(TIMER2_DURATION)
    ldi r27, hi8(TIMER2_DURATION)
    clr r20
    clr r21

    ldi r16, hi8(UBRR_VALUE)
    sts UBRRH, r16
    ldi r16, lo8(UBRR_VALUE)
    sts UBRRL, r16
    ldi r16, (1 << U2X)
    sts UCSRA, r16
    ldi r16, (1 << TXEN)
    sts UCSRB, r16
    ldi r16, (1 << URSEL) | (1 << UCSZ1) | (1 << UCSZ0)
    sts UCSRC, r16

    ldi r16, hi8(TICK_TOP)
    sts OCR1AH, r16
    ldi r16, lo8(TICK_TOP)
    sts OCR1AL, r16
    ldi r16, (1 << OCIE1A)
    sts TIMSK, r16
    ldi r16, (1 << WGM12) | (1 << CS11)
    sts TCCR1B, r16
    sei

main:
    cli
    mov r18, r20
    mov r19, r21
    sei
    tst r18
    breq check_second_timer
    dec r20
    ldi r30, lo8(TIMER1)
    ldi r31, hi8(TIMER1)
    rcall usart_puts
check_second_timer:
    tst r19
    breq main
    dec r21
    ldi r30, lo8(TIMER2)
    ldi r31, hi8(TIMER2)
    rcall usart_puts
    rjmp main

usart_puts:
    lpm r16, Z+
    tst r16
    breq string_done
usart_wait:
    sbis _SFR_IO_ADDR(UCSRA), UDRE
    rjmp usart_wait
    sts UDR, r16
    rjmp usart_puts
string_done:
    ret

update_timers:
    in r0, _SFR_IO_ADDR(SREG)
    sbiw r24, 1
    brne update_second_timer
    ldi r24, lo8(TIMER1_DURATION)
    ldi r25, hi8(TIMER1_DURATION)
    cpi r20, 255
    breq update_second_timer
    inc r20
update_second_timer:
    sbiw r26, 1
    brne timers_done
    ldi r26, lo8(TIMER2_DURATION)
    ldi r27, hi8(TIMER2_DURATION)
    cpi r21, 255
    breq timers_done
    inc r21
timers_done:
    out _SFR_IO_ADDR(SREG), r0
    reti

TIMER1: .asciz "ping\n\r"
TIMER2: .asciz "pong\n\r"
