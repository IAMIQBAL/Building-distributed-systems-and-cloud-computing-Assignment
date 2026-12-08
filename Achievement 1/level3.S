#define COMMANDS 1
#include "shared/timer-core.inc"

#define LINE_LIMIT (3 + TEXT_LIMIT)

.section .bss
input_line: .skip LINE_LIMIT

.section .text
foreground:
    clr r20
    clr r21
receive:
    sbis IO(UCSRA), RXC
    rjmp receive
    in r16, IO(UCSRA)
    in r17, IO(UDR)
    andi r16, (1 << FE) | (1 << DOR) | (1 << PE)
    brne mark_bad
    cpi r17, 13
    breq receive
    cpi r17, 10
    breq end_line
    cpi r20, LINE_LIMIT
    brsh mark_bad
    cpi r17, 32
    brlo mark_bad
    cpi r17, 127
    brsh mark_bad
    ldi r28, lo8(input_line)
    ldi r29, hi8(input_line)
    add r28, r20
    adc r29, r1
    st Y, r17
    inc r20
    rjmp receive
mark_bad:
    ldi r21, 1
    rjmp receive
end_line:
    rcall handle_line
    rjmp foreground

handle_line:

    tst pending
    brne ignore_line
    tst reply
    brne ignore_line
    tst r21
    brne malformed_line
    tst r20
    brne copy_candidate
ignore_line:
    ret
malformed_line:
    rjmp reject

copy_candidate:
    rcall other_config
    movw r26, r30
    movw r30, active_l
    ldi r16, CONFIG_SIZE
copy_config_byte:
    ld r17, Z+
    st X+, r17
    dec r16
    brne copy_config_byte
    movw r30, r26
    sbiw r30, CONFIG_SIZE

    ldi r28, lo8(input_line)
    ldi r29, hi8(input_line)
    ld r17, Y+
    cpi r17, 'R'
    brne parse_setter
    cpi r20, 1
    brne malformed_line
    rjmp accept
parse_setter:
    cpi r20, 4
    brlo malformed_line
    ld r19, Y+
    subi r19, '1'
    cpi r19, 2
    brsh malformed_line
    ld r16, Y+
    cpi r16, ' '
    brne malformed_line
    subi r20, 3
    cpi r17, 'S'
    breq set_text
    cpi r17, 'I'
    brne malformed_line

    clr r24
    clr r25
read_digit:
    ld r22, Y+
    subi r22, '0'
    cpi r22, 10
    brsh malformed_line

    ldi r16, lo8(6553)
    ldi r17, hi8(6553)
    cp r24, r16
    cpc r25, r17
    brlo accumulate_digit
    brne malformed_line
    cpi r22, 6
    brsh malformed_line
accumulate_digit:
    lsl r24
    rol r25
    movw r16, r24
    lsl r24
    rol r25
    lsl r24
    rol r25
    add r24, r16
    adc r25, r17
    add r24, r22
    adc r25, r1
    dec r20
    brne read_digit
    sbiw r24, 0
    breq malformed_line
    lsl r19
    movw r26, r30
    add r26, r19
    adc r27, r1
    st X+, r24
    st X, r25
    rjmp validate

set_text:
    mov r18, r20
    subi r18, -2
    movw r26, r30
    tst r19
    brne second_text
    std Z+LENGTH1, r18
    adiw r26, TEXT1
    rjmp copy_text
second_text:
    std Z+LENGTH2, r18
    adiw r26, TEXT2
copy_text:
    ld r17, Y+
    st X+, r17
    dec r20
    brne copy_text
    ldi r17, 10
    st X+, r17
    ldi r17, 13
    st X, r17

validate:
    ldd r24, Z+PERIOD1
    ldd r25, Z+PERIOD1+1
    ldd r22, Z+PERIOD2
    ldd r23, Z+PERIOD2+1
gcd_step:
    mov r16, r22
    or r16, r23
    breq gcd_done

    clr r17
    clr r18
    ldi r19, 16
gcd_bit:
    lsl r24
    rol r25
    rol r17
    rol r18
    cp r17, r22
    cpc r18, r23
    brlo gcd_next_bit
    sub r17, r22
    sbc r18, r23
gcd_next_bit:
    dec r19
    brne gcd_bit
    movw r24, r22
    mov r22, r17
    mov r23, r18
    rjmp gcd_step
gcd_done:
    ldd r16, Z+LENGTH1
    ldd r17, Z+LENGTH2
    add r16, r17
    subi r16, -REPLY_SLOTS
    cp r24, r16
    cpc r25, r1
    brlo reject
accept:
    inc pending
    ldi r16, 1
    mov reply, r16
    ret
reject:
    ldi r16, 2
    mov reply, r16
    ret
